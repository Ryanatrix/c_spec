import asyncio
import json
import os
import time

import httpx


COORDINATOR_URL = os.environ["COORDINATOR_URL"].rstrip("/")
WORKER_TOKEN = os.environ["WORKER_TOKEN"]
COORDINATOR_MODEL_ID = os.getenv(
    "COORDINATOR_MODEL_ID", "Qwen/Qwen2.5-1.5B-Instruct"
)
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://ollama:11434").rstrip("/")
MODEL_NAME = os.getenv("MODEL_NAME", "qwen2.5:1.5b")
WORKER_ID = os.getenv("WORKER_ID", "hp-worker-3")
POLL_INTERVAL_SECONDS = float(os.getenv("POLL_INTERVAL_SECONDS", "2"))
HEARTBEAT_INTERVAL_SECONDS = float(os.getenv("HEARTBEAT_INTERVAL_SECONDS", "20"))
worker_status = "idle"


def auth_headers():
    return {"Authorization": f"Bearer {WORKER_TOKEN}"}


async def wait_for_model():
    async with httpx.AsyncClient(timeout=10) as client:
        while True:
            try:
                response = await client.get(f"{OLLAMA_URL}/api/tags")
                response.raise_for_status()
                models = response.json().get("models", [])
                names = {model.get("name", "") for model in models}
                if MODEL_NAME in names:
                    print(f"Ollama model {MODEL_NAME} is ready")
                    return
                print(f"Waiting for Ollama model {MODEL_NAME} to be installed")
            except Exception as exc:
                print(f"Waiting for Ollama: {type(exc).__name__}: {exc}")
            await asyncio.sleep(10)


async def heartbeat_loop():
    async with httpx.AsyncClient(timeout=15) as client:
        while True:
            try:
                response = await client.post(
                    f"{COORDINATOR_URL}/worker/heartbeat",
                    headers=auth_headers(),
                    json={
                        "worker_id": WORKER_ID,
                        "model_id": COORDINATOR_MODEL_ID,
                        "status": worker_status,
                    },
                )
                response.raise_for_status()
                print(f"Heartbeat accepted for {WORKER_ID}: {worker_status}")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"Coordinator heartbeat failed: {type(exc).__name__}: {exc}")
            await asyncio.sleep(HEARTBEAT_INTERVAL_SECONDS)


async def run_job(job, coordinator_client):
    global worker_status

    worker_status = "busy"
    started = time.perf_counter()
    first_token_ms = None
    text_parts = []
    payload = {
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
                "POST", f"{OLLAMA_URL}/api/generate", json=payload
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

        result = await coordinator_client.post(
            f"{COORDINATOR_URL}/worker-jobs/{job['job_id']}/result",
            headers=auth_headers(),
            json={
                "worker_id": WORKER_ID,
                "attempt_id": job["attempt_id"],
                "text": "".join(text_parts),
                "first_token_ms": first_token_ms,
                "completion_ms": (time.perf_counter() - started) * 1000,
            },
        )
        result.raise_for_status()
        print(f"Job {job['job_id']} completed: {result.json().get('status')}")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        print(f"Job {job.get('job_id')} failed: {type(exc).__name__}: {exc}")
    finally:
        worker_status = "idle"


async def claim_loop():
    timeout = httpx.Timeout(30.0, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        while True:
            try:
                response = await client.post(
                    f"{COORDINATOR_URL}/worker-jobs/claim",
                    headers=auth_headers(),
                    json={"worker_id": WORKER_ID},
                )
                response.raise_for_status()
                job = response.json().get("job")
                if job:
                    print(f"Claimed job {job['job_id']} ({job['attempt_role']})")
                    await run_job(job, client)
                else:
                    await asyncio.sleep(POLL_INTERVAL_SECONDS)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"Coordinator polling failed: {type(exc).__name__}: {exc}")
                await asyncio.sleep(5)


async def main():
    print(f"Starting CPU worker {WORKER_ID} for {COORDINATOR_URL}")
    await wait_for_model()
    await asyncio.gather(heartbeat_loop(), claim_loop())


if __name__ == "__main__":
    asyncio.run(main())
