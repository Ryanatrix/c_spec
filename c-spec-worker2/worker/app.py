import asyncio
import json
import os
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://ollama:11434")
MODEL_NAME = os.getenv("MODEL_NAME", "qwen2.5:1.5b")
WORKER_ID = os.getenv("WORKER_ID", "worker")
COORDINATOR_URL = os.getenv("COORDINATOR_URL", "").rstrip("/")
COORDINATOR_MODEL_ID = os.getenv(
    "COORDINATOR_MODEL_ID", "Qwen/Qwen2.5-1.5B-Instruct"
)
WORKER_TOKEN = os.getenv("WORKER_TOKEN", "")
POLL_INTERVAL_SECONDS = float(os.getenv("POLL_INTERVAL_SECONDS", "2"))
HEARTBEAT_INTERVAL_SECONDS = float(os.getenv("HEARTBEAT_INTERVAL_SECONDS", "20"))
active_requests = 0
worker_status = "idle"


def coordinator_headers():
    return {"Authorization": f"Bearer {WORKER_TOKEN}"}


async def heartbeat_loop():
    while True:
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(
                    f"{COORDINATOR_URL}/worker/heartbeat",
                    headers=coordinator_headers(),
                    json={
                        "worker_id": WORKER_ID,
                        "model_id": COORDINATOR_MODEL_ID,
                        "status": worker_status,
                    },
                )
                response.raise_for_status()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print(f"Coordinator heartbeat failed: {type(exc).__name__}: {exc}")
        await asyncio.sleep(HEARTBEAT_INTERVAL_SECONDS)


async def run_claimed_job(job, coordinator_client):
    global active_requests, worker_status

    worker_status = "busy"
    active_requests += 1
    started = time.perf_counter()
    first_token_ms = None
    text_parts = []
    ollama_payload = {
        "model": MODEL_NAME,
        "prompt": job["prompt"],
        "stream": True,
        "keep_alive": "10m",
        "options": {
            "num_predict": int(job.get("max_tokens", 128)),
            "temperature": 0.2,
        },
    }

    try:
        timeout = httpx.Timeout(connect=10.0, read=None, write=10.0, pool=10.0)
        async with httpx.AsyncClient(timeout=timeout) as ollama_client:
            async with ollama_client.stream(
                "POST", f"{OLLAMA_URL}/api/generate", json=ollama_payload
            ) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    event = json.loads(line)
                    if event.get("error"):
                        raise RuntimeError(str(event["error"]))
                    chunk = event.get("response", "")
                    if chunk:
                        if first_token_ms is None:
                            first_token_ms = (time.perf_counter() - started) * 1000
                        text_parts.append(chunk)
                    if event.get("done"):
                        break

        completion_ms = (time.perf_counter() - started) * 1000
        result = await coordinator_client.post(
            f"{COORDINATOR_URL}/worker-jobs/{job['job_id']}/result",
            headers=coordinator_headers(),
            json={
                "worker_id": WORKER_ID,
                "attempt_id": job["attempt_id"],
                "text": "".join(text_parts),
                "first_token_ms": first_token_ms,
                "completion_ms": completion_ms,
            },
        )
        result.raise_for_status()
        print(f"Completed job {job['job_id']}: {result.json().get('status')}")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        print(f"Job {job.get('job_id')} failed: {type(exc).__name__}: {exc}")
    finally:
        active_requests = max(0, active_requests - 1)
        worker_status = "idle"


async def coordinator_worker_loop():
    timeout = httpx.Timeout(30.0, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        while True:
            try:
                response = await client.post(
                    f"{COORDINATOR_URL}/worker-jobs/claim",
                    headers=coordinator_headers(),
                    json={"worker_id": WORKER_ID},
                )
                response.raise_for_status()
                job = response.json().get("job")
                if job:
                    print(f"Claimed job {job['job_id']} ({job['attempt_role']})")
                    await run_claimed_job(job, client)
                else:
                    await asyncio.sleep(POLL_INTERVAL_SECONDS)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"Coordinator polling failed: {type(exc).__name__}: {exc}")
                await asyncio.sleep(5)


@asynccontextmanager
async def lifespan(app):
    tasks = []
    if COORDINATOR_URL and WORKER_TOKEN:
        tasks = [
            asyncio.create_task(heartbeat_loop()),
            asyncio.create_task(coordinator_worker_loop()),
        ]
        print(f"Queue worker {WORKER_ID} connecting to {COORDINATOR_URL}")
    else:
        print("Queue polling disabled: set COORDINATOR_URL and WORKER_TOKEN")
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="C-Spec Worker", lifespan=lifespan)


class GenerateRequest(BaseModel):
    prompt: str
    max_tokens: int = Field(default=128, ge=1, le=512)


@app.get("/health")
async def health():
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            response = await client.get(f"{OLLAMA_URL}/api/tags")
            response.raise_for_status()
        return {"ok": True, "worker_id": WORKER_ID, "model": MODEL_NAME}
    except Exception as exc:
        return {
            "ok": False,
            "worker_id": WORKER_ID,
            "error": str(exc),
        }


@app.get("/status")
async def status():
    return {
        "worker_id": WORKER_ID,
        "model": MODEL_NAME,
        "active_requests": active_requests,
        "status": worker_status,
    }


@app.post("/generate")
async def generate(request: GenerateRequest):
    async def stream():
        global active_requests
        active_requests += 1

        try:
            payload = {
                "model": MODEL_NAME,
                "prompt": request.prompt,
                "stream": True,
                "keep_alive": "10m",
                "options": {
                    "num_predict": request.max_tokens,
                    "temperature": 0.2,
                },
            }

            async with httpx.AsyncClient(timeout=None) as client:
                async with client.stream(
                    "POST",
                    f"{OLLAMA_URL}/api/generate",
                    json=payload,
                ) as response:
                    response.raise_for_status()

                    async for line in response.aiter_lines():
                        if line:
                            yield f"data: {line}\n\n"

        except Exception as exc:
            message = json.dumps({"error": str(exc)})
            yield f"data: {message}\n\n"

        finally:
            active_requests -= 1

    return StreamingResponse(stream(), media_type="text/event-stream")
