import asyncio
import json
import math
import os
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from adaptive import point_prediction, upper_prediction
import hmac
from fastapi import FastAPI, Header, HTTPException
WORKER_TOKEN = os.getenv("WORKER_TOKEN", "")
API_TOKEN = os.getenv("API_TOKEN", "")
queue_round_robin_index = 0
queue_least_outstanding_index = 0
def require_worker_token(authorization: str | None) -> None:
    if not WORKER_TOKEN:
        raise HTTPException(status_code=503, detail="Worker token is not configured")

    expected = f"Bearer {WORKER_TOKEN}"
    if not authorization or not hmac.compare_digest(authorization, expected):
        raise HTTPException(status_code=401, detail="Invalid worker token")

def require_api_token(authorization: str | None) -> None:
    if not API_TOKEN:
        raise HTTPException(status_code=503, detail="API token is not configured")

    expected = f"Bearer {API_TOKEN}"
    if not authorization or not hmac.compare_digest(authorization, expected):
        raise HTTPException(status_code=401, detail="Invalid API token")
    
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field


def load_workers() -> list[dict[str, str]]:
    configured: list[dict[str, str]] = []
    for number in (1, 2):
        url = os.getenv(f"WORKER_{number}_URL", "").strip().rstrip("/")
        if url and "REPLACE-WITH-" not in url:
            configured.append(
                {
                    "worker_id": os.getenv(f"WORKER_{number}_ID", f"worker-{number}"),
                    "url": url,
                }
            )
    return configured


WORKERS = load_workers()
DEFAULT_HEDGE_DELAY_MS = int(os.getenv("DEFAULT_HEDGE_DELAY_MS", "1500"))
DEFAULT_TTFT_TARGET_MS = int(os.getenv("DEFAULT_TTFT_TARGET_MS", "1000"))
FIRST_TOKEN_TIMEOUT_MS = int(os.getenv("FIRST_TOKEN_TIMEOUT_MS", "120000"))
STREAM_IDLE_TIMEOUT_MS = int(os.getenv("STREAM_IDLE_TIMEOUT_MS", "60000"))
DB_PATH = os.getenv("REQUEST_DB_PATH", "/data/requests.sqlite3")
ACI_TARGET_ALPHA = 0.10
ACI_STEP_SIZE = 0.05
ADAPTIVE_BUDGET_WINDOW = 20
active_attempts: dict[str, int] = {}
adaptive_budget_lock = asyncio.Lock()
adaptive_budget_reservations = 0
round_robin_index = 0
app = FastAPI(title="C-Spec Coordinator", version="0.2.0")
@app.middleware("http")
async def protect_coordinator_api(request, call_next):
    path = request.url.path

    # Kubernetes uses this route to check whether the coordinator is alive.
    if path == "/health":
        return await call_next(request)

    # The worker routes already check the separate WORKER_TOKEN.
    if path.startswith("/worker-jobs") or path == "/worker/heartbeat":
        return await call_next(request)

    if not API_TOKEN:
        return JSONResponse(
            status_code=503,
            content={"detail": "API token is not configured"},
        )

    supplied_token = request.headers.get("authorization", "")
    expected_token = f"Bearer {API_TOKEN}"

    if not hmac.compare_digest(supplied_token, expected_token):
        return JSONResponse(
            status_code=401,
            content={"detail": "Invalid API token"},
        )

    return await call_next(request)


REQUEST_COLUMNS: dict[str, str] = {
    "prompt_chars": "INTEGER NOT NULL DEFAULT 0",
    "prompt_tokens_est": "INTEGER NOT NULL DEFAULT 0",
    "primary_worker": "TEXT",
    "backup_worker": "TEXT",
    "backup_launched": "INTEGER NOT NULL DEFAULT 0",
    "backup_launch_reason": "TEXT",
    "winner_attempt": "TEXT",
    "loser_worker": "TEXT",
    "loser_output_chunks": "INTEGER NOT NULL DEFAULT 0",
    "primary_ttft_ms": "REAL",
    "backup_ttft_ms": "REAL",
    "predicted_primary_ms": "REAL",
    "upper_primary_ms": "REAL",
    "primary_calibration_n": "INTEGER NOT NULL DEFAULT 0",
    "predicted_backup_ms": "REAL",
    "upper_backup_ms": "REAL",
    "backup_calibration_n": "INTEGER NOT NULL DEFAULT 0",
    "ttft_target_ms": "INTEGER",
    "adaptive_hedge_delay_ms": "INTEGER",
    "duplicate_budget_limit": "INTEGER",
    "duplicate_budget_used_before": "INTEGER",
    "attempts_json": "TEXT NOT NULL DEFAULT '[]'",
}


def db_connect() -> sqlite3.Connection:
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database() -> None:
    with db_connect() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS request_log (
                request_id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                policy TEXT NOT NULL,
                winner_worker TEXT,
                hedge_launched INTEGER NOT NULL DEFAULT 0,
                loser_cancel_requested INTEGER NOT NULL DEFAULT 0,
                ttft_ms REAL,
                completion_ms REAL,
                output_chunks INTEGER NOT NULL DEFAULT 0,
                outcome TEXT NOT NULL,
                error TEXT
            )
            """
        )
        present = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(request_log)").fetchall()
        }
        for column, definition in REQUEST_COLUMNS.items():
            if column not in present:
                connection.execute(
                    f"ALTER TABLE request_log ADD COLUMN {column} {definition}"
                )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS calibration_state (
                worker_id TEXT PRIMARY KEY,
                alpha REAL NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS worker_jobs (
                job_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                worker_id TEXT,
                lease_until REAL,
                result_json TEXT,
                created_at REAL NOT NULL
            )
            """
        )
        job_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(worker_jobs)").fetchall()
        }
        if "target_worker_id" not in job_columns:
            connection.execute(
                "ALTER TABLE worker_jobs ADD COLUMN target_worker_id TEXT"
            )

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS worker_attempts (
                attempt_id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL,
                attempt_role TEXT NOT NULL,
                status TEXT NOT NULL,
                target_worker_id TEXT NOT NULL,
                worker_id TEXT,
                lease_until REAL,
                result_json TEXT,
                prediction_json TEXT,
                created_at REAL NOT NULL,
                started_at REAL,
                completed_at REAL,
                cancel_requested INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (job_id) REFERENCES worker_jobs(job_id)
            )
            """
        )

        attempt_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(worker_attempts)").fetchall()
        }
        if "started_at" not in attempt_columns:
            connection.execute("ALTER TABLE worker_attempts ADD COLUMN started_at REAL")
        if "prediction_json" not in attempt_columns:
            connection.execute(
                "ALTER TABLE worker_attempts ADD COLUMN prediction_json TEXT"
            )

        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_worker_attempts_claim
            ON worker_attempts (status, target_worker_id, created_at)
            """
        )

        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_worker_attempts_job
            ON worker_attempts (job_id)
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS worker_registry (
                worker_id TEXT PRIMARY KEY,
                model_id TEXT NOT NULL,
                status TEXT NOT NULL,
                last_seen REAL NOT NULL
            )
            """
        )


initialize_database()


class ChatRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=20000)
    max_tokens: int = Field(default=128, ge=1, le=512)
    policy: str = Field(default="round_robin")
    hedge_delay_ms: int = Field(default=DEFAULT_HEDGE_DELAY_MS, ge=100, le=10000)
    ttft_target_ms: int = Field(default=DEFAULT_TTFT_TARGET_MS, ge=100, le=30000)
    duplicate_work_budget: int = Field(default=4, ge=0, le=20)

class WorkerJobCreate(BaseModel):
    prompt: str = Field(min_length=1, max_length=20000)
    model_id: str = Field(default="Qwen/Qwen2.5-1.5B-Instruct")
    max_tokens: int = Field(default=128, ge=1, le=512)
    experiment_id: str = Field(default="manual")
    policy: str = Field(default="round_robin")
    hedge_delay_ms: int = Field(
        default=DEFAULT_HEDGE_DELAY_MS,
        ge=100,
        le=10000,
    )
    duplicate_work_budget: int = Field(
        default=1,
        ge=0,
        le=20,
    )
    ttft_target_ms: int = Field(
        default=DEFAULT_TTFT_TARGET_MS,
        ge=100,
        le=30000,
    )

class WorkerClaim(BaseModel):
    worker_id: str = Field(min_length=1, max_length=100)

class WorkerHeartbeat(BaseModel):
    worker_id: str = Field(min_length=1, max_length=100)
    model_id: str = Field(min_length=1, max_length=200)
    status: str = Field(default="idle", max_length=20)


class WorkerJobResult(BaseModel):
    worker_id: str = Field(min_length=1, max_length=100)
    attempt_id: str = Field(min_length=1, max_length=100)
    text: str
    first_token_ms: float | None = None
    completion_ms: float | None = None


def save_request(record: dict[str, Any]) -> None:
    columns = [
        "request_id",
        "created_at",
        "policy",
        "winner_worker",
        "hedge_launched",
        "loser_cancel_requested",
        "ttft_ms",
        "completion_ms",
        "output_chunks",
        "outcome",
        "error",
        *REQUEST_COLUMNS.keys(),
    ]
    values = [
        record.get(column)
        for column in columns
    ]
    values[4] = int(bool(record.get("hedge_launched")))
    values[5] = int(bool(record.get("loser_cancel_requested")))
    values[8] = int(record.get("output_chunks") or 0)
    values[columns.index("backup_launched")] = int(bool(record.get("backup_launched")))
    values[columns.index("attempts_json")] = json.dumps(
        record.get("attempts", []), separators=(",", ":")
    )
    placeholders = ",".join("?" for _ in columns)
    column_sql = ",".join(columns)
    with db_connect() as connection:
        connection.execute(
            f"INSERT OR REPLACE INTO request_log ({column_sql}) VALUES ({placeholders})",
            values,
        )
        for attempt in record.get("attempts", []):
            observed = attempt.get("first_token_ms")
            predicted = attempt.get("predicted_ttft_ms")
            upper = attempt.get("upper_ttft_ms")
            worker_id = attempt.get("worker_id")
            if observed is None or predicted is None or upper is None or not worker_id:
                continue
            current = connection.execute(
                "SELECT alpha FROM calibration_state WHERE worker_id = ?",
                (worker_id,),
            ).fetchone()
            alpha = float(current["alpha"]) if current else ACI_TARGET_ALPHA
            miss = 1.0 if float(observed) > float(upper) else 0.0
            updated_alpha = min(
                0.5,
                max(0.01, alpha + ACI_STEP_SIZE * (ACI_TARGET_ALPHA - miss)),
            )
            connection.execute(
                """
                INSERT INTO calibration_state (worker_id, alpha) VALUES (?, ?)
                ON CONFLICT(worker_id) DO UPDATE SET alpha = excluded.alpha
                """,
                (worker_id, updated_alpha),
            )


def get_alpha(worker_id: str) -> float:
    with db_connect() as connection:
        row = connection.execute(
            "SELECT alpha FROM calibration_state WHERE worker_id = ?", (worker_id,)
        ).fetchone()
    return float(row["alpha"]) if row else ACI_TARGET_ALPHA


def get_history_samples(worker_id: str, limit: int = 200) -> list[dict[str, Any]]:
    with db_connect() as connection:
        rows = connection.execute(
            "SELECT attempts_json FROM request_log ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    samples: list[dict[str, Any]] = []
    for row in rows:
        try:
            attempts = json.loads(row["attempts_json"] or "[]")
        except json.JSONDecodeError:
            continue
        for attempt in attempts:
            if (
                attempt.get("worker_id") == worker_id
                and attempt.get("first_token_ms") is not None
                and attempt.get("predicted_ttft_ms") is not None
            ):
                samples.append(attempt)
    return samples[-limit:]


def forecast_worker(
    worker_id: str,
    prompt_chars: int,
    active_requests: int,
    network_rtt_ms: float,
) -> dict[str, Any]:
    samples = get_history_samples(worker_id)
    alpha = get_alpha(worker_id)
    point_ms, predictor = point_prediction(
        samples,
        prompt_chars=prompt_chars,
        active_requests=active_requests,
        network_rtt_ms=network_rtt_ms,
        default_ms=float(DEFAULT_HEDGE_DELAY_MS),
    )
    residuals = [
        max(
            0.0,
            float(sample["first_token_ms"]) - float(sample["predicted_ttft_ms"]),
        )
        for sample in samples
    ]
    upper_ms, calibration_n = upper_prediction(point_ms, residuals, alpha)
    return {
        "worker_id": worker_id,
        "predicted_ttft_ms": round(point_ms, 3),
        "upper_ttft_ms": round(upper_ms, 3),
        "alpha": round(alpha, 4),
        "calibration_n": calibration_n,
        "predictor": predictor,
        "calibrated": calibration_n >= 5,
    }


def recent_adaptive_budget_usage(
    connection: sqlite3.Connection | None = None,
) -> int:
    if connection is None:
        with db_connect() as owned_connection:
            rows = owned_connection.execute(
                """
                SELECT hedge_launched FROM request_log
                WHERE policy = 'adaptive_conformal'
                ORDER BY created_at DESC LIMIT ?
                """,
                (ADAPTIVE_BUDGET_WINDOW,),
            ).fetchall()
    else:
        rows = connection.execute(
            """
            SELECT hedge_launched FROM request_log
            WHERE policy = 'adaptive_conformal'
            ORDER BY created_at DESC LIMIT ?
            """,
            (ADAPTIVE_BUDGET_WINDOW,),
        ).fetchall()
    return sum(int(row["hedge_launched"]) for row in rows)


def serialize_request(row: sqlite3.Row) -> dict[str, Any]:
    result = dict(row)
    result["hedge_launched"] = bool(result["hedge_launched"])
    result["backup_launched"] = bool(result["backup_launched"])
    result["loser_cancel_requested"] = bool(result["loser_cancel_requested"])
    try:
        result["attempts"] = json.loads(result.pop("attempts_json") or "[]")
    except json.JSONDecodeError:
        result["attempts"] = []
    return result


def sse(event_name: str, data: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


async def probe_worker(worker: dict[str, str]) -> dict[str, Any]:
    result: dict[str, Any] = {
        "worker_id": worker["worker_id"],
        "url": worker["url"],
        "reachable": False,
        "model": None,
        "active_requests": None,
        "network_rtt_ms": None,
        "error": None,
    }
    started = time.perf_counter()
    try:
        timeout = httpx.Timeout(4.0, connect=3.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            health_response = await client.get(f"{worker['url']}/health")

            health_response.raise_for_status()
            health = health_response.json()
            status_response = await client.get(f"{worker['url']}/status")
            status_response.raise_for_status()
            status = status_response.json()
        result["reachable"] = bool(health.get("ok"))
        result["model"] = health.get("model") or status.get("model")
        result["active_requests"] = int(status.get("active_requests", 0))
        result["network_rtt_ms"] = (time.perf_counter() - started) * 1000.0
        if not health.get("ok"):
            result["error"] = health.get("error", "Worker reports unhealthy")
    except Exception as exc:
        result["network_rtt_ms"] = (time.perf_counter() - started) * 1000.0
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def choose_round_robin(workers: list[dict[str, str]]) -> dict[str, str]:
    global round_robin_index
    if not workers:
        raise HTTPException(status_code=503, detail="No reachable workers are configured")
    chosen = workers[round_robin_index % len(workers)]
    round_robin_index += 1
    return chosen


async def pump_worker(
    worker: dict[str, str],
    payload: dict[str, Any],
    queue: asyncio.Queue[Any],
    state: dict[str, Any],
    started_at: float,
) -> None:
    worker_id = worker["worker_id"]
    active_attempts[worker_id] = active_attempts.get(worker_id, 0) + 1
    state["status"] = "running"
    try:
        timeout = httpx.Timeout(connect=10.0, read=None, write=10.0, pool=10.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream(
                "POST", f"{worker['url']}/generate", json=payload
            ) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw or raw == "[DONE]":
                        continue
                    try:
                        event = json.loads(raw)
                    except json.JSONDecodeError:
                        event = {"error": f"Worker returned invalid event data: {raw[:200]}"}
                    if event.get("response"):
                        if state["first_token_ms"] is None:
                            state["first_token_ms"] = (time.perf_counter() - started_at) * 1000.0
                        state["output_chunks"] += 1
                    if event.get("eval_count") is not None:
                        state["generated_tokens"] = int(event["eval_count"])
                    if event.get("error"):
                        state["status"] = "failed"
                        state["error"] = str(event["error"])
                    if event.get("done"):
                        state["status"] = "completed"
                    await queue.put(event)
    except asyncio.CancelledError:
        if state.get("cancel_requested"):
            state["status"] = "cancellation_requested"
        else:
            state["status"] = "cancelled"
        raise
    except Exception as exc:
        state["status"] = "failed"
        state["error"] = f"{type(exc).__name__}: {exc}"
        await queue.put({"error": state["error"], "worker_id": worker_id})
    finally:
        if state["status"] == "running":
            state["status"] = "stream_ended_without_done"
        active_attempts[worker_id] = max(0, active_attempts.get(worker_id, 1) - 1)
        try:
            queue.put_nowait(None)
        except asyncio.QueueFull:
            pass


async def next_significant_event(queue: asyncio.Queue[Any]) -> dict[str, Any] | None:
    while True:
        item = await queue.get()
        if item is None:
            return None
        if item.get("response") or item.get("error") or item.get("done"):
            return item


async def wait_for_first(queue: asyncio.Queue[Any]) -> dict[str, Any] | None:
    return await asyncio.wait_for(
        next_significant_event(queue), timeout=FIRST_TOKEN_TIMEOUT_MS / 1000.0
    )


async def race_first_token(
    queues: dict[str, asyncio.Queue[Any]], worker_ids: list[str]
) -> tuple[str | None, dict[str, Any] | None]:
    waiters: dict[asyncio.Task[Any], str] = {
        asyncio.create_task(next_significant_event(queues[worker_id])): worker_id
        for worker_id in worker_ids
    }
    empty_completions: dict[str, dict[str, Any]] = {}
    try:
        while waiters:
            done, _ = await asyncio.wait(
                waiters.keys(), return_when=asyncio.FIRST_COMPLETED
            )
            for task in done:
                worker_id = waiters.pop(task)
                try:
                    event = task.result()
                except Exception:
                    event = None
                if event and event.get("response"):
                    return worker_id, event
                if event and event.get("done"):
                    empty_completions[worker_id] = event
                # Failed/closed attempts are removed. Other live attempts continue.
            if not waiters and empty_completions:
                worker_id = next(iter(empty_completions))
                return worker_id, empty_completions[worker_id]
        return None, None
    finally:
        for task in waiters:
            if not task.done():
                task.cancel()
        if waiters:
            await asyncio.gather(*waiters, return_exceptions=True)


def attempt_public(state: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in state.items()
        if key not in {"queue", "task", "worker_url"}
    }


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "service": "c-spec-coordinator",
        "workers_configured": len(WORKERS),
    }

@app.post("/worker-jobs")
async def create_worker_job(
    request: WorkerJobCreate,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    global queue_round_robin_index, queue_least_outstanding_index

    require_api_token(authorization)

    allowed_policies = {
        "round_robin",
        "least_outstanding",
        "fixed_delay_hedge",
        "adaptive_conformal",
    }
    if request.policy not in allowed_policies:
        raise HTTPException(
            status_code=400,
            detail=f"Queued jobs support: {sorted(allowed_policies)}",
        )

    now = time.time()

    with db_connect() as connection:
        live_workers = connection.execute(
            """
            SELECT worker_id
            FROM worker_registry
            WHERE model_id = ? AND last_seen >= ?
            ORDER BY worker_id
            """,
            (request.model_id, now - 120),
        ).fetchall()

        if not live_workers:
            raise HTTPException(
                status_code=503,
                detail="No recently active Kaggle worker supports this model",
            )

        outstanding_rows = connection.execute(
            """
            SELECT target_worker_id, COUNT(*) AS job_count
            FROM worker_attempts
            WHERE target_worker_id IS NOT NULL
              AND (
                  status = 'queued'
                  OR (status = 'leased' AND lease_until >= ?)
              )
            GROUP BY target_worker_id
            """,
            (now,),
        ).fetchall()
        outstanding = {
            row["target_worker_id"]: row["job_count"]
            for row in outstanding_rows
        }
        prompt_chars = len(request.prompt)
        forecasts = {
            worker["worker_id"]: forecast_worker(
                worker["worker_id"],
                prompt_chars,
                int(outstanding.get(worker["worker_id"], 0)),
                0.0,
            )
            for worker in live_workers
        }

        if request.policy == "round_robin":
            selected_worker = live_workers[
                queue_round_robin_index % len(live_workers)
            ]["worker_id"]
            queue_round_robin_index += 1
        elif request.policy == "adaptive_conformal":
            selected_worker = min(
                live_workers,
                key=lambda worker: forecasts[worker["worker_id"]]["upper_ttft_ms"],
            )["worker_id"]
        else:
            minimum_outstanding = min(
                int(outstanding.get(worker["worker_id"], 0))
                for worker in live_workers
            )
            least_loaded_workers = [
                worker
                for worker in live_workers
                if int(outstanding.get(worker["worker_id"], 0))
                == minimum_outstanding
            ]
            selected_worker = least_loaded_workers[
                queue_least_outstanding_index % len(least_loaded_workers)
            ]["worker_id"]
            queue_least_outstanding_index += 1

        adaptive_budget_used = 0
        adaptive_hedge = False
        effective_hedge_delay_ms = request.hedge_delay_ms
        backup_candidates = [
            worker for worker in live_workers
            if worker["worker_id"] != selected_worker
        ]
        if request.policy == "adaptive_conformal":
            completed_budget = recent_adaptive_budget_usage(connection)
            pending_rows = connection.execute(
                "SELECT payload_json FROM worker_jobs WHERE status IN ('queued', 'leased')"
            ).fetchall()
            pending_budget = 0
            for pending_row in pending_rows:
                pending_payload = json.loads(pending_row["payload_json"])
                if (
                    pending_payload.get("policy") == "adaptive_conformal"
                    and pending_payload.get("adaptive_hedge")
                ):
                    pending_budget += 1
            adaptive_budget_used = completed_budget + pending_budget

            primary_forecast = forecasts[selected_worker]
            if (
                primary_forecast["upper_ttft_ms"] > request.ttft_target_ms
                and backup_candidates
                and request.duplicate_work_budget > 0
                and adaptive_budget_used < request.duplicate_work_budget
            ):
                adaptive_hedge = True
                adaptive_delay = request.ttft_target_ms - primary_forecast[
                    "predicted_ttft_ms"
                ]
                effective_hedge_delay_ms = int(
                    max(100, min(5000, adaptive_delay))
                )

        payload = request.dict()
        payload["adaptive_hedge"] = adaptive_hedge
        payload["adaptive_budget_used_before"] = adaptive_budget_used
        payload["hedge_delay_ms"] = effective_hedge_delay_ms

        primary_prediction = {
            **forecasts[selected_worker],
            "prompt_chars": prompt_chars,
            "active_requests_at_launch": int(outstanding.get(selected_worker, 0)),
            "network_rtt_ms": 0.0,
        }

        job_id = str(uuid.uuid4())
        connection.execute(
            """
            INSERT INTO worker_jobs (
                job_id, status, payload_json, target_worker_id, created_at
            ) VALUES (?, 'queued', ?, ?, ?)
            """,
            (
                job_id,
                json.dumps(payload),
                selected_worker,
                now,
            ),
        )
        primary_attempt_id = str(uuid.uuid4())

        connection.execute(
            """
            INSERT INTO worker_attempts (
                attempt_id,
                job_id,
                attempt_role,
                status,
                target_worker_id,
                worker_id,
                lease_until,
                result_json,
                prediction_json,
                created_at,
                completed_at,
                cancel_requested
            ) VALUES (?, ?, 'primary', 'queued', ?, NULL, NULL, NULL, ?, ?, NULL, 0)
            """,
            (
                primary_attempt_id,
                job_id,
                selected_worker,
                json.dumps(primary_prediction),
                now,
            ),
        )

    return {
        "job_id": job_id,
        "status": "queued",
        "target_worker_id": selected_worker,
        "policy": request.policy,
        "primary_attempt_id": primary_attempt_id,
        "adaptive_hedge": adaptive_hedge,
        "hedge_delay_ms": effective_hedge_delay_ms,
    }

@app.get("/worker-jobs/{job_id}")
async def get_worker_job(
    job_id: str,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    require_api_token(authorization)

    with db_connect() as connection:
        row = connection.execute(
            """
            SELECT job_id, status, result_json
            FROM worker_jobs
            WHERE job_id = ?
            """,
            (job_id,),
        ).fetchone()

    if row is None:
        raise HTTPException(status_code=404, detail="Job not found")

    return {
        "job_id": row["job_id"],
        "status": row["status"],
        "result": json.loads(row["result_json"]) if row["result_json"] else None,
    }

@app.post("/worker/heartbeat")
async def worker_heartbeat(
    request: WorkerHeartbeat,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    require_worker_token(authorization)

    if request.status not in {"idle", "busy"}:
        raise HTTPException(status_code=400, detail="Status must be idle or busy")

    last_seen = time.time()

    with db_connect() as connection:
        connection.execute(
            """
            INSERT INTO worker_registry (worker_id, model_id, status, last_seen)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(worker_id) DO UPDATE SET
                model_id = excluded.model_id,
                status = excluded.status,
                last_seen = excluded.last_seen
            """,
            (request.worker_id, request.model_id, request.status, last_seen),
        )

    return {
        "ok": True,
        "worker_id": request.worker_id,
        "status": request.status,
        "last_seen": last_seen,
    }

def launch_due_fixed_delay_backups(
    connection: sqlite3.Connection,
    now: float,
) -> int:
    primary_attempts = connection.execute(
        """
        SELECT
            primary_attempt.attempt_id,
            primary_attempt.job_id,
            primary_attempt.target_worker_id AS primary_worker_id,
            primary_attempt.started_at,
            job.payload_json
        FROM worker_attempts AS primary_attempt
        JOIN worker_jobs AS job ON job.job_id = primary_attempt.job_id
        WHERE primary_attempt.attempt_role = 'primary'
          AND primary_attempt.status = 'leased'
          AND primary_attempt.started_at IS NOT NULL
          AND job.status != 'done'
          AND NOT EXISTS (
              SELECT 1
              FROM worker_attempts AS existing_backup
              WHERE existing_backup.job_id = primary_attempt.job_id
                AND existing_backup.attempt_role = 'backup'
          )
        ORDER BY primary_attempt.started_at ASC
        """
    ).fetchall()

    launched = 0
    for primary in primary_attempts:
        payload = json.loads(primary["payload_json"])
        policy = payload.get("policy")
        if policy not in {"fixed_delay_hedge", "adaptive_conformal"}:
            continue
        if policy == "adaptive_conformal" and not payload.get("adaptive_hedge"):
            continue
        if int(payload.get("duplicate_work_budget", 0)) < 1:
            continue

        hedge_delay_seconds = int(
            payload.get("hedge_delay_ms", DEFAULT_HEDGE_DELAY_MS)
        ) / 1000.0
        if now < float(primary["started_at"]) + hedge_delay_seconds:
            continue

        live_workers = connection.execute(
            """
            SELECT worker_id
            FROM worker_registry
            WHERE model_id = ?
              AND last_seen >= ?
              AND worker_id != ?
            ORDER BY worker_id
            """,
            (
                payload.get("model_id", "Qwen/Qwen2.5-1.5B-Instruct"),
                now - 120,
                primary["primary_worker_id"],
            ),
        ).fetchall()
        if not live_workers:
            continue

        outstanding_rows = connection.execute(
            """
            SELECT target_worker_id, COUNT(*) AS job_count
            FROM worker_attempts
            WHERE target_worker_id IS NOT NULL
              AND (
                  status = 'queued'
                  OR (status = 'leased' AND lease_until >= ?)
              )
            GROUP BY target_worker_id
            """,
            (now,),
        ).fetchall()
        outstanding = {
            row["target_worker_id"]: row["job_count"]
            for row in outstanding_rows
        }
        backup_forecasts = {
            worker["worker_id"]: forecast_worker(
                worker["worker_id"],
                len(payload["prompt"]),
                int(outstanding.get(worker["worker_id"], 0)),
                0.0,
            )
            for worker in live_workers
        }
        if policy == "adaptive_conformal":
            backup_worker_id = min(
                live_workers,
                key=lambda worker: (
                    backup_forecasts[worker["worker_id"]]["upper_ttft_ms"],
                    outstanding.get(worker["worker_id"], 0),
                    worker["worker_id"],
                ),
            )["worker_id"]
        else:
            backup_worker_id = min(
                live_workers,
                key=lambda worker: (
                    outstanding.get(worker["worker_id"], 0),
                    worker["worker_id"],
                ),
            )["worker_id"]

        backup_prediction = {
            **backup_forecasts[backup_worker_id],
            "prompt_chars": len(payload["prompt"]),
            "active_requests_at_launch": int(outstanding.get(backup_worker_id, 0)),
            "network_rtt_ms": 0.0,
        }

        connection.execute(
            """
            INSERT INTO worker_attempts (
                attempt_id, job_id, attempt_role, status, target_worker_id,
                worker_id, lease_until, result_json, prediction_json, created_at,
                started_at, completed_at, cancel_requested
            ) VALUES (?, ?, 'backup', 'queued', ?, NULL, NULL, NULL, ?, ?, NULL, NULL, 0)
            """,
            (
                str(uuid.uuid4()),
                primary["job_id"],
                backup_worker_id,
                json.dumps(backup_prediction),
                now,
            ),
        )
        launched += 1

    return launched


@app.post("/worker-jobs/claim")
async def claim_worker_job(
    request: WorkerClaim,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    require_worker_token(authorization)

    now = time.time()
    lease_until = now + 900

    with db_connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        launch_due_fixed_delay_backups(connection, now)

        row = connection.execute(
            """
            SELECT
                attempts.attempt_id,
                attempts.job_id,
                attempts.attempt_role,
                jobs.payload_json
            FROM worker_attempts AS attempts
            JOIN worker_jobs AS jobs ON jobs.job_id = attempts.job_id
            WHERE attempts.target_worker_id = ?
              AND attempts.cancel_requested = 0
              AND jobs.status != 'done'
              AND (
                  attempts.status = 'queued'
                  OR (
                      attempts.status = 'leased'
                      AND attempts.lease_until < ?
                  )
              )
            ORDER BY attempts.created_at ASC
            LIMIT 1
            """,
            (request.worker_id, now),
        ).fetchone()

        if row is None:
            return {"job": None}

        updated = connection.execute(
            """
            UPDATE worker_attempts
            SET status = 'leased', worker_id = ?, lease_until = ?,
                started_at = COALESCE(started_at, ?)
            WHERE attempt_id = ?
              AND target_worker_id = ?
              AND cancel_requested = 0
              AND (
                  status = 'queued'
                  OR (status = 'leased' AND lease_until < ?)
              )
            """,
            (
                request.worker_id,
                lease_until,
                now,
                row["attempt_id"],
                request.worker_id,
                now,
            ),
        ).rowcount

        if updated != 1:
            return {"job": None}

        connection.execute(
            """
            UPDATE worker_jobs
            SET status = 'leased',
                worker_id = COALESCE(worker_id, ?),
                lease_until = MAX(COALESCE(lease_until, 0), ?)
            WHERE job_id = ? AND status != 'done'
            """,
            (request.worker_id, lease_until, row["job_id"]),
        )

        job = json.loads(row["payload_json"])
        return {
            "job": {
                "job_id": row["job_id"],
                "attempt_id": row["attempt_id"],
                "attempt_role": row["attempt_role"],
                **job,
                "lease_until": lease_until,
            }
        }

@app.post("/worker-jobs/{job_id}/result")
async def submit_worker_result(
    job_id: str,
    request: WorkerJobResult,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    require_worker_token(authorization)

    now = time.time()
    result_json = json.dumps(request.dict())

    with db_connect() as connection:
        connection.execute("BEGIN IMMEDIATE")

        row = connection.execute(
            """
            SELECT
                attempts.attempt_role,
                attempts.status AS attempt_status,
                attempts.worker_id,
                attempts.prediction_json,
                jobs.status AS job_status,
                jobs.payload_json,
                jobs.created_at,
                jobs.result_json
            FROM worker_attempts AS attempts
            JOIN worker_jobs AS jobs ON jobs.job_id = attempts.job_id
            WHERE attempts.attempt_id = ? AND attempts.job_id = ?
            """,
            (request.attempt_id, job_id),
        ).fetchone()

        if row is None:
            raise HTTPException(status_code=404, detail="Attempt not found")

        if row["worker_id"] != request.worker_id:
            raise HTTPException(
                status_code=409,
                detail="This attempt is not leased to this worker",
            )

        # A retry after a successful result upload is safe.
        if row["job_status"] == "done":
            saved_result = json.loads(row["result_json"] or "{}")
            if saved_result.get("attempt_id") == request.attempt_id:
                return {"job_id": job_id, "status": "done"}

            connection.execute(
                """
                UPDATE worker_attempts
                SET status = 'lost', result_json = ?, completed_at = ?,
                    lease_until = NULL
                WHERE attempt_id = ?
                """,
                (result_json, now, request.attempt_id),
            )
            return {"job_id": job_id, "status": "lost"}

        if row["attempt_status"] != "leased":
            raise HTTPException(
                status_code=409,
                detail="Attempt is not currently leased",
            )

        connection.execute(
            """
            UPDATE worker_attempts
            SET status = 'done', result_json = ?, completed_at = ?,
                lease_until = NULL
            WHERE attempt_id = ?
            """,
            (result_json, now, request.attempt_id),
        )

        job_updated = connection.execute(
            """
            UPDATE worker_jobs
            SET status = 'done', result_json = ?, worker_id = ?,
                lease_until = NULL
            WHERE job_id = ? AND status != 'done'
            """,
            (result_json, request.worker_id, job_id),
        ).rowcount

        if job_updated != 1:
            raise HTTPException(
                status_code=409,
                detail="Another attempt already completed this job",
            )

        # Mark other attempts for cancellation. Queued attempts can be
        # cancelled immediately; a running worker will report back later.
        connection.execute(
            """
            UPDATE worker_attempts
            SET cancel_requested = 1,
                status = CASE WHEN status = 'queued' THEN 'cancelled' ELSE status END
            WHERE job_id = ?
              AND attempt_id != ?
              AND status IN ('queued', 'leased')
            """,
            (job_id, request.attempt_id),
        )

        attempt_rows = connection.execute(
            """
            SELECT attempt_id, attempt_role, status, target_worker_id,
                   worker_id, cancel_requested, result_json, prediction_json
            FROM worker_attempts
            WHERE job_id = ?
            ORDER BY created_at
            """,
            (job_id,),
        ).fetchall()

    job_payload = json.loads(row["payload_json"])
    prompt_chars = len(job_payload["prompt"])

    primary = next(
        (item for item in attempt_rows if item["attempt_role"] == "primary"),
        None,
    )
    backup = next(
        (item for item in attempt_rows if item["attempt_role"] == "backup"),
        None,
    )
    primary_prediction = (
        json.loads(primary["prediction_json"] or "{}") if primary else {}
    )
    backup_prediction = (
        json.loads(backup["prediction_json"] or "{}") if backup else {}
    )

    logged_attempts = []
    for item in attempt_rows:
        attempt_result = json.loads(item["result_json"] or "{}")
        prediction = json.loads(item["prediction_json"] or "{}")
        logged_attempts.append(
            {
                "worker_id": item["worker_id"] or item["target_worker_id"],
                "attempt_role": item["attempt_role"],
                "status": item["status"],
                "first_token_ms": attempt_result.get("first_token_ms"),
                "predicted_ttft_ms": prediction.get("predicted_ttft_ms"),
                "upper_ttft_ms": prediction.get("upper_ttft_ms"),
                "prompt_chars": prediction.get("prompt_chars", prompt_chars),
                "active_requests_at_launch": prediction.get(
                    "active_requests_at_launch", 0
                ),
                "network_rtt_ms": prediction.get("network_rtt_ms", 0.0),
                "predictor": prediction.get("predictor"),
                "calibration_n": prediction.get("calibration_n", 0),
                "output_chunks": 0,
                "cancel_requested": bool(item["cancel_requested"]),
                "error": None,
            }
        )

    save_request(
        {
            "request_id": job_id,
            "created_at": datetime.fromtimestamp(
                row["created_at"], timezone.utc
            ).isoformat(),
            "policy": job_payload.get("policy", "round_robin"),
            "winner_worker": request.worker_id,
            "hedge_launched": backup is not None,
            "loser_cancel_requested": any(
                item["attempt_id"] != request.attempt_id
                and item["cancel_requested"]
                for item in attempt_rows
            ),
            "ttft_ms": request.first_token_ms,
            "completion_ms": request.completion_ms,
            "output_chunks": 0,
            "outcome": "success",
            "error": None,
            "prompt_chars": prompt_chars,
            "prompt_tokens_est": max(1, round(prompt_chars / 4)),
            "primary_worker": (
                primary["worker_id"] or primary["target_worker_id"]
                if primary else None
            ),
            "backup_worker": (
                backup["worker_id"] or backup["target_worker_id"]
                if backup else None
            ),
            "backup_launched": backup is not None,
            "winner_attempt": row["attempt_role"],
            "loser_worker": None,
            "loser_output_chunks": 0,
            "predicted_primary_ms": primary_prediction.get("predicted_ttft_ms"),
            "upper_primary_ms": primary_prediction.get("upper_ttft_ms"),
            "predicted_backup_ms": backup_prediction.get("predicted_ttft_ms"),
            "upper_backup_ms": backup_prediction.get("upper_ttft_ms"),
            "ttft_target_ms": job_payload.get("ttft_target_ms"),
            "adaptive_hedge_delay_ms": (
                job_payload.get("hedge_delay_ms")
                if job_payload.get("adaptive_hedge") else None
            ),
            "duplicate_budget_limit": job_payload.get("duplicate_work_budget"),
            "duplicate_budget_used_before": job_payload.get(
                "adaptive_budget_used_before", 0
            ),
            "primary_ttft_ms": (
                request.first_token_ms
                if row["attempt_role"] == "primary" else None
            ),
            "backup_ttft_ms": (
                request.first_token_ms
                if row["attempt_role"] == "backup" else None
            ),
            "primary_calibration_n": primary_prediction.get("calibration_n", 0),
            "backup_calibration_n": backup_prediction.get("calibration_n", 0),
            "attempts": logged_attempts,
        }
    )

    return {"job_id": job_id, "status": "done"}


@app.get("/workers")
async def workers() -> list[dict[str, Any]]:
    # Keep listing any workers configured with fixed URLs.
    statuses = await asyncio.gather(*(probe_worker(worker) for worker in WORKERS))
    known_worker_ids = {status["worker_id"] for status in statuses}

    for status in statuses:
        status["coordinator_active_attempts"] = active_attempts.get(
            status["worker_id"], 0
        )

    # Add Kaggle workers that have sent a heartbeat in the last two minutes.
    now = time.time()
    with db_connect() as connection:
        kaggle_workers = connection.execute(
            """
            SELECT worker_id, model_id, status, last_seen
            FROM worker_registry
            WHERE last_seen >= ?
            ORDER BY last_seen DESC
            """,
            (now - 120,),
        ).fetchall()

    for worker in kaggle_workers:
        if worker["worker_id"] in known_worker_ids:
            continue

        statuses.append(
            {
                "worker_id": worker["worker_id"],
                "reachable": True,
                "model": worker["model_id"],
                "active_requests": 1 if worker["status"] == "busy" else 0,
                "network_rtt_ms": None,
                "error": None,
                "coordinator_active_attempts": active_attempts.get(
                    worker["worker_id"], 0
                ),
            }
        )

    return statuses 


@app.get("/requests")
async def requests(limit: int = 100) -> list[dict[str, Any]]:
    limit = min(max(limit, 1), 500)
    with db_connect() as connection:
        rows = connection.execute(
            "SELECT * FROM request_log ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
    return [serialize_request(row) for row in rows]


@app.get("/metrics")
async def metrics() -> dict[str, Any]:
    with db_connect() as connection:
        rows = connection.execute("SELECT * FROM request_log").fetchall()
    records = [serialize_request(row) for row in rows]
    ttfts = sorted(float(row["ttft_ms"]) for row in records if row["ttft_ms"] is not None)
    completions = sorted(
        float(row["completion_ms"])
        for row in records
        if row["completion_ms"] is not None
    )

    def percentile(values: list[float], p: float) -> float | None:
        if not values:
            return None
        return values[max(0, math.ceil(p * len(values)) - 1)]

    all_attempts = [
        attempt
        for record in records
        for attempt in record["attempts"]
        if attempt.get("first_token_ms") is not None
        and attempt.get("upper_ttft_ms") is not None
    ]
    adaptive_attempts = [
        attempt
        for record in records
        if record["policy"] == "adaptive_conformal"
        for attempt in record["attempts"]
        if attempt.get("first_token_ms") is not None
        and attempt.get("upper_ttft_ms") is not None
    ]

    def coverage(attempts: list[dict[str, Any]]) -> float | None:
        if not attempts:
            return None
        covered = sum(
            float(item["first_token_ms"]) <= float(item["upper_ttft_ms"])
            for item in attempts
        )
        return covered / len(attempts)

    total = len(records)
    hedged = sum(1 for row in records if row["hedge_launched"])
    return {
        "total_requests": total,
        "hedged_requests": hedged,
        "hedge_rate": hedged / total if total else 0.0,
        "p50_ttft_ms": percentile(ttfts, 0.50),
        "p95_ttft_ms": percentile(ttfts, 0.95),
        "p50_completion_ms": percentile(completions, 0.50),
        "p95_completion_ms": percentile(completions, 0.95),
        "prediction_attempts": len(all_attempts),
        "observed_upper_coverage": coverage(all_attempts),
        "adaptive_prediction_attempts": len(adaptive_attempts),
        "adaptive_observed_upper_coverage": coverage(adaptive_attempts),
    }


@app.post("/chat")
async def chat(request: ChatRequest) -> StreamingResponse:
    allowed = {
        "round_robin",
        "least_outstanding",
        "fixed_delay_hedge",
        "adaptive_conformal",
    }
    if request.policy not in allowed:
        raise HTTPException(status_code=400, detail=f"policy must be one of {sorted(allowed)}")
    if not WORKERS:
        raise HTTPException(
            status_code=503,
            detail="Configure WORKER_1_URL and WORKER_2_URL in the coordinator .env file",
        )

    request_id = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc).isoformat()
    request_started = time.perf_counter()
    prompt_chars = len(request.prompt)
    prompt_tokens_est = max(1, round(prompt_chars / 4))
    statuses = await asyncio.gather(*(probe_worker(worker) for worker in WORKERS))
    status_by_id = {status["worker_id"]: status for status in statuses}
    reachable = [worker for worker in WORKERS if status_by_id[worker["worker_id"]]["reachable"]]
    if not reachable:
        details = "; ".join(
            f"{status['worker_id']}: {status['error'] or 'unreachable'}"
            for status in statuses
        )
        raise HTTPException(status_code=503, detail=f"No workers are reachable. {details}")

    forecasts = {
        worker["worker_id"]: forecast_worker(
            worker["worker_id"],
            prompt_chars,
            int(status_by_id[worker["worker_id"]]["active_requests"] or 0),
            float(status_by_id[worker["worker_id"]]["network_rtt_ms"] or 0.0),
        )
        for worker in reachable
    }

    if request.policy == "adaptive_conformal":
        primary = min(
            reachable,
            key=lambda worker: forecasts[worker["worker_id"]]["upper_ttft_ms"],
        )
    elif request.policy == "least_outstanding":
        primary = min(
            reachable,
            key=lambda worker: int(status_by_id[worker["worker_id"]]["active_requests"] or 0),
        )
    else:
        primary = choose_round_robin(reachable)

    backup_candidates = [worker for worker in reachable if worker["worker_id"] != primary["worker_id"]]
    if request.policy == "adaptive_conformal":
        backup_candidates.sort(
            key=lambda worker: forecasts[worker["worker_id"]]["upper_ttft_ms"]
        )
    backup_candidate = backup_candidates[0] if backup_candidates else None

    budget_used = recent_adaptive_budget_usage() if request.policy == "adaptive_conformal" else 0
    budget_available = (
        request.policy == "adaptive_conformal"
        and request.duplicate_work_budget > 0
        and budget_used < request.duplicate_work_budget
    )
    hedge_delay: int | None = None
    hedge_reason = "policy_single_attempt"
    if request.policy == "fixed_delay_hedge" and backup_candidate:
        hedge_delay = request.hedge_delay_ms
        hedge_reason = "fixed_delay_elapsed"
    elif request.policy == "adaptive_conformal":
        primary_forecast = forecasts[primary["worker_id"]]
        if primary_forecast["upper_ttft_ms"] > request.ttft_target_ms:
            if not backup_candidate:
                hedge_reason = "no_reachable_backup"
            elif not budget_available:
                hedge_reason = "duplicate_work_budget_exhausted"
            else:
                backup_forecast = forecasts[backup_candidate["worker_id"]]
                raw_delay = request.ttft_target_ms - primary_forecast["predicted_ttft_ms"]
                hedge_delay = int(max(100, min(5000, raw_delay)))
                hedge_reason = "upper_prediction_exceeds_target"
        else:
            hedge_reason = "upper_prediction_within_target"

    reserved_adaptive_budget = False
    if request.policy == "adaptive_conformal" and hedge_delay is not None:
        global adaptive_budget_reservations
        async with adaptive_budget_lock:
            budget_used = recent_adaptive_budget_usage() + adaptive_budget_reservations
            if budget_used >= request.duplicate_work_budget:
                hedge_delay = None
                hedge_reason = "duplicate_work_budget_exhausted"
            else:
                adaptive_budget_reservations += 1
                reserved_adaptive_budget = True

    async def event_stream():
        global adaptive_budget_reservations
        record: dict[str, Any] = {
            "request_id": request_id,
            "created_at": created_at,
            "policy": request.policy,
            "winner_worker": None,
            "hedge_launched": False,
            "backup_launched": False,
            "loser_cancel_requested": False,
            "ttft_ms": None,
            "completion_ms": None,
            "output_chunks": 0,
            "outcome": "error",
            "error": None,
            "prompt_chars": prompt_chars,
            "prompt_tokens_est": prompt_tokens_est,
            "primary_worker": primary["worker_id"],
            "backup_worker": None,
            "backup_launch_reason": None,
            "winner_attempt": None,
            "loser_worker": None,
            "loser_output_chunks": 0,
            "primary_ttft_ms": None,
            "backup_ttft_ms": None,
            "predicted_primary_ms": forecasts[primary["worker_id"]]["predicted_ttft_ms"],
            "upper_primary_ms": forecasts[primary["worker_id"]]["upper_ttft_ms"],
            "primary_calibration_n": forecasts[primary["worker_id"]]["calibration_n"],
            "predicted_backup_ms": (
                forecasts[backup_candidate["worker_id"]]["predicted_ttft_ms"]
                if backup_candidate
                else None
            ),
            "upper_backup_ms": (
                forecasts[backup_candidate["worker_id"]]["upper_ttft_ms"]
                if backup_candidate
                else None
            ),
            "backup_calibration_n": (
                forecasts[backup_candidate["worker_id"]]["calibration_n"]
                if backup_candidate
                else 0
            ),
            "ttft_target_ms": request.ttft_target_ms,
            "adaptive_hedge_delay_ms": hedge_delay,
            "duplicate_budget_limit": request.duplicate_work_budget,
            "duplicate_budget_used_before": budget_used,
            "attempts": [],
        }
        queues: dict[str, asyncio.Queue[Any]] = {}
        tasks: dict[str, asyncio.Task[None]] = {}
        states: dict[str, dict[str, Any]] = {}
        winner_id: str | None = None
        first_event: dict[str, Any] | None = None

        def start_attempt(
            worker: dict[str, str], role: str, launch_reason: str
        ) -> asyncio.Queue[Any]:
            worker_id = worker["worker_id"]
            status = status_by_id[worker_id]
            forecast = forecasts[worker_id]
            state: dict[str, Any] = {
                "attempt_id": str(uuid.uuid4()),
                "policy": request.policy,
                "attempt_role": role,
                "launch_reason": launch_reason,
                "worker_id": worker_id,
                "active_requests_at_launch": int(status["active_requests"] or 0),
                "network_rtt_ms": round(float(status["network_rtt_ms"] or 0.0), 3),
                "prompt_chars": prompt_chars,
                "prompt_tokens_est": prompt_tokens_est,
                "predicted_ttft_ms": forecast["predicted_ttft_ms"],
                "upper_ttft_ms": forecast["upper_ttft_ms"],
                "alpha_at_prediction": forecast["alpha"],
                "calibration_n": forecast["calibration_n"],
                "predictor": forecast["predictor"],
                "calibrated": forecast["calibrated"],
                "first_token_ms": None,
                "output_chunks": 0,
                "generated_tokens": None,
                "status": "queued",
                "cancel_requested": False,
                "error": None,
            }
            queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=128)
            states[worker_id] = state
            queues[worker_id] = queue
            tasks[worker_id] = asyncio.create_task(
                pump_worker(
                    worker,
                    {"prompt": request.prompt, "max_tokens": request.max_tokens},
                    queue,
                    state,
                    time.perf_counter(),
                )
            )
            return queue

        def mark_cancel(worker_id: str) -> None:
            state = states.get(worker_id)
            task = tasks.get(worker_id)
            if state and task and not task.done():
                state["cancel_requested"] = True
                state["status"] = "cancellation_requested"
                record["loser_cancel_requested"] = True
                task.cancel()

        async def try_fallback() -> tuple[str | None, dict[str, Any] | None]:
            if not backup_candidate:
                return None, None
            record["backup_worker"] = backup_candidate["worker_id"]
            record["backup_launched"] = True
            record["backup_launch_reason"] = "primary_failed_before_first_token"
            queue = start_attempt(backup_candidate, "backup", "failure_fallback")
            try:
                event = await wait_for_first(queue)
            except asyncio.TimeoutError:
                event = {"error": f"Backup exceeded {FIRST_TOKEN_TIMEOUT_MS} ms first-token timeout"}
            if event and (event.get("response") or event.get("done")):
                return backup_candidate["worker_id"], event
            if event and event.get("error"):
                states[backup_candidate["worker_id"]]["error"] = str(event["error"])
            return None, event

        try:
            primary_queue = start_attempt(primary, "primary", "initial_dispatch")
            if hedge_delay is not None and backup_candidate:
                try:
                    event = await asyncio.wait_for(
                        next_significant_event(primary_queue), timeout=hedge_delay / 1000.0
                    )
                    if event and (event.get("response") or event.get("done")):
                        winner_id, first_event = primary["worker_id"], event
                    else:
                        winner_id, first_event = await try_fallback()
                except asyncio.TimeoutError:
                    record["backup_worker"] = backup_candidate["worker_id"]
                    record["backup_launched"] = True
                    record["backup_launch_reason"] = hedge_reason
                    record["hedge_launched"] = True
                    backup_queue = start_attempt(backup_candidate, "backup", hedge_reason)
                    winner_id, first_event = await asyncio.wait_for(
                        race_first_token(
                            queues, [primary["worker_id"], backup_candidate["worker_id"]]
                        ),
                        timeout=FIRST_TOKEN_TIMEOUT_MS / 1000.0,
                    )
                    if winner_id is None and first_event is None:
                        raise RuntimeError("Both attempts ended before producing a token")
            else:
                try:
                    event = await wait_for_first(primary_queue)
                except asyncio.TimeoutError:
                    event = {"error": f"Primary exceeded {FIRST_TOKEN_TIMEOUT_MS} ms first-token timeout"}
                if event and (event.get("response") or event.get("done")):
                    winner_id, first_event = primary["worker_id"], event
                else:
                    winner_id, first_event = await try_fallback()

            if winner_id is None or first_event is None:
                details = "; ".join(
                    f"{state['worker_id']}: {state.get('error') or state['status']}"
                    for state in states.values()
                )
                raise RuntimeError(details or "No worker produced a response")
            if first_event.get("error"):
                raise RuntimeError(str(first_event["error"]))

            record["winner_worker"] = winner_id
            record["winner_attempt"] = states[winner_id]["attempt_role"]
            record["ttft_ms"] = (time.perf_counter() - request_started) * 1000.0
            record["primary_ttft_ms"] = states.get(primary["worker_id"], {}).get("first_token_ms")
            if record["backup_worker"]:
                record["backup_ttft_ms"] = states.get(record["backup_worker"], {}).get("first_token_ms")

            loser_id = next((worker_id for worker_id in states if worker_id != winner_id), None)
            if loser_id:
                record["loser_worker"] = loser_id
                mark_cancel(loser_id)

            yield sse(
                "meta",
                {
                    "request_id": request_id,
                    "policy": request.policy,
                    "prompt_chars": prompt_chars,
                    "prompt_tokens_est": prompt_tokens_est,
                    "primary_worker": primary["worker_id"],
                    "backup_worker": record["backup_worker"],
                    "backup_launch_reason": record["backup_launch_reason"],
                    "winner_worker": winner_id,
                    "winner_attempt": record["winner_attempt"],
                    "hedge_launched": record["hedge_launched"],
                    "ttft_target_ms": request.ttft_target_ms,
                    "adaptive_hedge_delay_ms": hedge_delay,
                    "hedge_reason": hedge_reason,
                    "predictions": forecasts,
                    "duplicate_budget_limit": request.duplicate_work_budget,
                    "duplicate_budget_used_before": budget_used,
                },
            )

            if first_event.get("response"):
                record["output_chunks"] += 1
                yield sse("token", {"text": first_event["response"]})
            if first_event.get("done"):
                record["outcome"] = "success"
            else:
                winner_queue = queues[winner_id]
                while True:
                    try:
                        event = await asyncio.wait_for(
                            winner_queue.get(), timeout=STREAM_IDLE_TIMEOUT_MS / 1000.0
                        )
                    except asyncio.TimeoutError:
                        raise RuntimeError(
                            f"Winning stream idle timeout after {STREAM_IDLE_TIMEOUT_MS} ms"
                        )
                    if event is None:
                        break
                    if event.get("error"):
                        raise RuntimeError(str(event["error"]))
                    if event.get("response"):
                        record["output_chunks"] += 1
                        yield sse("token", {"text": event["response"]})
                    if event.get("eval_count") is not None:
                        states[winner_id]["generated_tokens"] = int(event["eval_count"])
                    if event.get("done"):
                        break
                record["outcome"] = "success"

            for worker_id, task in tasks.items():
                if worker_id != winner_id:
                    mark_cancel(worker_id)
            yield sse(
                "done",
                {
                    "request_id": request_id,
                    "winner_worker": winner_id,
                    "winner_attempt": record["winner_attempt"],
                    "primary_worker": record["primary_worker"],
                    "backup_worker": record["backup_worker"],
                    "backup_launched": record["backup_launched"],
                    "hedge_launched": record["hedge_launched"],
                    "loser_worker": record["loser_worker"],
                    "loser_cancel_requested": record["loser_cancel_requested"],
                    "loser_output_chunks": (
                        states.get(record["loser_worker"], {}).get("output_chunks", 0)
                        if record["loser_worker"]
                        else 0
                    ),
                    "primary_ttft_ms": record["primary_ttft_ms"],
                    "backup_ttft_ms": record["backup_ttft_ms"],
                    "ttft_ms": record["ttft_ms"],
                    "completion_ms": (time.perf_counter() - request_started) * 1000.0,
                    "output_chunks": record["output_chunks"],
                    "attempts": [attempt_public(state) for state in states.values()],
                },
            )
        except asyncio.CancelledError:
            record["outcome"] = "client_disconnected"
            for worker_id in tasks:
                mark_cancel(worker_id)
            raise
        except Exception as exc:
            record["outcome"] = "error"
            record["error"] = f"{type(exc).__name__}: {exc}"
            yield sse(
                "error",
                {
                    "request_id": request_id,
                    "error": record["error"],
                    "attempts": [attempt_public(state) for state in states.values()],
                },
            )
        finally:
            for worker_id, task in tasks.items():
                if not task.done():
                    mark_cancel(worker_id)
            if tasks:
                await asyncio.gather(*tasks.values(), return_exceptions=True)
            record["completion_ms"] = (time.perf_counter() - request_started) * 1000.0
            record["primary_ttft_ms"] = states.get(primary["worker_id"], {}).get("first_token_ms")
            record["backup_ttft_ms"] = (
                states.get(record["backup_worker"], {}).get("first_token_ms")
                if record["backup_worker"]
                else None
            )
            if record["loser_worker"]:
                record["loser_output_chunks"] = states.get(
                    record["loser_worker"], {}
                ).get("output_chunks", 0)
            record["attempts"] = [attempt_public(state) for state in states.values()]
            save_request(record)
            if reserved_adaptive_budget:
                async with adaptive_budget_lock:
                    adaptive_budget_reservations = max(0, adaptive_budget_reservations - 1)

    return StreamingResponse(event_stream(), media_type="text/event-stream")
