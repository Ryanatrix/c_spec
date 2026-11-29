# C-Spec Laptop Worker

This folder contains the laptop-side inference worker for C-Spec. The worker API provides health/status information and streams generation from Ollama. The coordinator reaches this API over the worker laptop's private Tailscale Serve HTTPS address.

For the project aim, research question, theory, evaluation plan, and system-wide architecture, see the [project README](../README.md).

## Role in the system

The worker is the **data plane**: it runs the model and generates text. The coordinator is the **control plane**: it selects workers, optionally launches a backup, races first-token times, and records results. The laptop worker does not choose scheduling policies and does not poll the coordinator for jobs.

## Files

```text
c-spec-worker1/
├── README.md
├── compose.yaml
└── worker/
    ├── app.py             # FastAPI worker endpoints and Ollama streaming proxy
    ├── Dockerfile
    └── requirements.txt
```

## Components and behavior

- **Ollama container** runs the local model and keeps model data in the persistent `ollama-data` Docker volume.
- **Worker API container** uses FastAPI and HTTPX. It forwards generation requests to Ollama's `/api/generate` endpoint and relays each Ollama JSON line as an SSE `data:` event.
- `WORKER_ID` identifies this process in health/status responses. `MODEL_NAME` chooses the Ollama model; current Compose default is `qwen2.5:1.5b`.
- The worker maintains a simple in-memory count of active streaming generation requests for `/status`. This count is not persistent across restarts.

## Endpoints

| Method | Route | Behavior |
|---|---|---|
| GET | `/health` | Checks whether Ollama responds to `/api/tags`; includes worker ID and model |
| GET | `/status` | Returns worker ID, model, and current active request count |
| POST | `/generate` | Accepts `prompt` and `max_tokens`; streams Ollama output as SSE |

Example generation JSON:

```json
{"prompt":"Say hello briefly.","max_tokens":32}
```

Generation uses Ollama's `/api/generate`, `stream: true`, `num_predict` from `max_tokens`, and temperature `0.2`. The worker forwards Ollama response objects directly, including generated response fragments, token counts when present, completion state, and errors.

## Configure this copy's identity

The supplied `compose.yaml` currently sets `WORKER_ID: laptop-worker` and `MODEL_NAME: qwen2.5:1.5b`. Before running each machine, edit its Compose environment so the identity is unique and useful in experiment records. For example:

```yaml
WORKER_ID: worker-1650ti
```

On your teammate's copy, use a distinct value such as `worker-4060`. The directory name does not automatically determine `WORKER_ID`. Configure matching worker IDs and Tailscale URLs in the coordinator's private `.env` file.

## Start the worker on Windows

Open PowerShell or Windows Terminal in this directory. Ensure Docker Desktop is running, GPU container support is configured, and Tailscale is connected.

```powershell
docker compose up --build -d
docker compose ps
docker compose logs --tail 100
```

Download the model into the Ollama volume if it is not present yet:

```powershell
docker compose exec ollama ollama pull qwen2.5:1.5b
```

Check the worker locally:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/status
```

Serve port 8000 privately to your tailnet:

```powershell
tailscale serve 8000
tailscale serve status
```

Use the HTTPS URL shown by Tailscale Serve as this worker's coordinator URL. Do not enable Tailscale Funnel. From a second tailnet-connected device, test:

```powershell
$workerUrl = "https://YOUR-WORKER-TAILSCALE-HOSTNAME"
Invoke-RestMethod "$workerUrl/health"
Invoke-RestMethod "$workerUrl/status"
```

The remote health response should report `ok: true`, the expected worker ID, and the model name.

## GPU and resource checks

The Compose file requests all NVIDIA GPUs for the Ollama container. Confirm that Docker sees the GPU and that Ollama uses it for the loaded model:

```powershell
docker compose exec ollama ollama ps
```

That command reports the model and processor placement. A GPU can still run out of memory or fall back partly to CPU depending on the model, context, other applications, and Docker Desktop configuration. Record the actual placement during experiments.

## Stop the worker

```powershell
docker compose down
```

This stops the services but preserves model files in the named `ollama-data` volume. `docker compose down -v` deletes that volume and downloads will be needed again.

## Limitations and cautions

- The worker is designed for a trusted private tailnet. The API does not implement authentication.
- The worker has no cancellation-specific endpoint. If the coordinator cancels its HTTP stream, whether Ollama halts immediately is not confirmed by this implementation.
- `/status` exposes an in-memory active-request count; it is a basic load signal, not a queue-depth or GPU-utilization measurement.
- Generation output chunks do not directly quantify GPU work or energy.
- Worker logs and generation errors may contain request data; avoid publishing sensitive prompts or logs.
- This worker uses a single Ollama model and does not expose phase-specific prefill/decode timings.

