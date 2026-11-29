# C-Spec Coordinator and Dashboard

This component is the control plane for the C-Spec prototype. The coordinator probes configured workers, applies a scheduling policy, streams an LLM result to the dashboard, records request/attempt observations in SQLite, and exposes metrics. The Streamlit dashboard is the user-facing client.

For the project aim, research question, mathematical framing, theory, evaluation plan, and complete limitations, see the [project README](../README.md).

## What this component implements

- Four scheduling policies: `round_robin`, `least_outstanding`, `fixed_delay_hedge`, and `adaptive_conformal`.
- Worker probes through `GET /health` and `GET /status`; stream generation through `POST /generate`.
- TTFT point prediction from prompt character count, active request count, and network RTT.
- A one-sided residual-based upper estimate with per-worker online alpha update.
- Target-triggered adaptive hedge decision and rolling hedge-launch budget.
- Streaming text and `meta`, `done`, and `error` events using Server-Sent Events.
- SQLite request/attempt/calibration history and aggregate metrics.
- Dashboard controls, live worker state, per-attempt results, and historical metric table.

## Files

```text
c-spec-coordinator/
├── README.md
├── .env.example
├── compose.yaml
├── coordinator/
│   ├── app.py          # FastAPI routes, policy selection, race/cancel flow, SQLite
│   ├── adaptive.py     # Point-prediction fallbacks and residual quantile estimate
│   ├── Dockerfile
│   └── requirements.txt
└── ui/
    ├── app.py          # Streamlit dashboard
    ├── Dockerfile
    └── requirements.txt
```

## Configuration

Copy the template and set the exact private HTTPS URLs from Tailscale Serve on both worker laptops:

```bash
cp .env.example .env
nano .env
```

Required values:

```dotenv
WORKER_1_ID=worker-1650ti
WORKER_1_URL=https://WORKER-1-TAILSCALE-HOSTNAME
WORKER_2_ID=worker-4060
WORKER_2_URL=https://WORKER-2-TAILSCALE-HOSTNAME
```

Do not include a trailing slash. Keep `.env` private; do not commit it. The template's default fixed hedge delay is 1500 ms. Source defaults include a 1000 ms TTFT target, 120000 ms first-token timeout, and 60000 ms stream-idle timeout.

## Run on EC2

From this directory on the EC2 host:

```bash
sudo docker compose up --build -d
sudo docker compose ps
sudo docker compose logs --tail 100
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/workers
```

The API and UI ports are bound to loopback by Compose. After Tailscale is installed and logged in on EC2, serve the UI privately:

```bash
sudo tailscale serve 8501
sudo tailscale serve status
```

Open the HTTPS URL from a device on the same tailnet. Keep Funnel disabled. To stop containers without deleting database records:

```bash
sudo docker compose down
```

Avoid `docker compose down -v` unless intentionally deleting the SQLite volume and experimental history.

## API endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | Coordinator status and worker count configured |
| GET | `/workers` | Current worker health, active requests, model, RTT, and errors |
| GET | `/metrics` | Request totals, hedge rate, percentiles, and observed coverage |
| GET | `/requests?limit=100` | Request-level records; limit is capped at 500 |
| POST | `/chat` | Submit a prompt and receive an SSE response |

Example request body:

```json
{
  "prompt": "Explain cloud computing in two sentences.",
  "max_tokens": 128,
  "policy": "adaptive_conformal",
  "hedge_delay_ms": 1500,
  "ttft_target_ms": 1000,
  "duplicate_work_budget": 4
}
```

`POST /chat` streams SSE events. The dashboard handles these events; for manual API tests, use an HTTP client configured to preserve the response stream.

## Data and metric semantics

The database is `/data/requests.sqlite3` inside the coordinator container and is mounted on a named Compose volume. New columns are added on startup, so schema changes should not require deleting the table. The request log stores prompts' **character counts**, not prompt text. `prompt_tokens_est` is a rough `characters / 4` estimate.

`ttft_ms` is the observed first-token time of the winning attempt. `primary_ttft_ms` and `backup_ttft_ms` are the observed first-token times for each attempt when observed. A cancellation field means cancellation was requested; the coordinator cannot confirm remote model execution stopped. `loser_output_chunks` is an observable proxy for duplicate work, not GPU time/energy/cost. Coverage is retrospective empirical coverage over stored eligible adaptive attempts; it is not a guarantee.

## Current implementation limits

- Workers are statically configured as two environment variable pairs; dynamic registration and Kaggle worker integration are not implemented.
- Adaptive inference uses lightweight features and a small ridge fit/fallback; defaults have not been tuned from a large experiment.
- A hedge budget counts launches among recent adaptive requests, not actual compute.
- No authentication is configured. Do not expose API/UI ports to the public internet.
- No Kubernetes manifests, cost accounting, energy metering, or prefill/decode measurements are present.

