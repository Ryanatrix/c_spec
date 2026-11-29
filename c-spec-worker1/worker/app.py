import json
import os

import httpx
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

app = FastAPI(title="C-Spec Worker")

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://ollama:11434")
MODEL_NAME = os.getenv("MODEL_NAME", "qwen2.5:1.5b")
WORKER_ID = os.getenv("WORKER_ID", "worker")
active_requests = 0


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