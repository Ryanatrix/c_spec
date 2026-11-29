# C-Spec coordinator and UI

This folder contains the AWS-hosted coordinator API and Streamlit dashboard. The LLMs remain on the two laptop workers. The coordinator calls each worker's `/health`, `/status`, and streaming `/generate` endpoints over Tailscale Serve.

## Configure worker addresses

Copy `.env.example` to `.env` and replace both URL values with the exact HTTPS Tailscale Serve URLs printed on the two worker laptops. Do not include a trailing slash. Keep `.env` private; it is ignored by Git.

```bash
cp .env.example .env
nano .env
```

## Run locally or on EC2

From this directory:

```bash
sudo docker compose up --build -d
sudo docker compose ps
sudo docker compose logs --tail 100
```

The UI is bound to `127.0.0.1:8501` and the API to `127.0.0.1:8000`, not to public interfaces. On EC2, make the UI privately available to your tailnet with:

```bash
sudo tailscale serve 8501
sudo tailscale serve status
```

Open the Tailscale HTTPS URL from a device on the same tailnet.

## Policies included

- `round_robin`: sends one attempt to the next worker.
- `least_outstanding`: probes worker status and sends one attempt to the reachable worker with the fewest active requests.
- `fixed_delay_hedge`: starts a second attempt after the configured delay if the first attempt has not produced a token; streams the first token-producing attempt and requests cancellation of the other.
- `adaptive_conformal`: predicts each reachable worker's TTFT from recent per-worker results, prompt length, active requests, and measured network RTT. It estimates a one-sided upper latency bound from prior prediction residuals and launches a backup when the primary bound exceeds the configured TTFT target, subject to the rolling duplicate-work budget.

The dashboard records primary and backup worker, each attempt's first-token time, winning attempt, prompt length, attempt status, cancellation request, and output chunks observed from a losing attempt. Output chunks are only an observable proxy for duplicate work; the coordinator cannot confirm GPU work stopped after cancellation. TTFT and completion measurements are prototype measurements, not SLA guarantees.

The adaptive model uses a ridge linear predictor after enough samples, a worker-median feature-scaled fallback before that, and a cold-start fallback before any result exists. The online conformal residual calibration updates its miscoverage level after each completed attempt. Reported upper-bound coverage is empirical on the recorded adaptive attempts; it is not a finite-sample guarantee under changing workloads or non-exchangeable latency data. Treat early coverage values cautiously.

## API routes

- `GET /health`
- `GET /workers`
- `GET /metrics`
- `GET /requests?limit=100`
- `POST /chat` with `prompt`, `max_tokens`, `policy`, `hedge_delay_ms`, `ttft_target_ms`, and `duplicate_work_budget`
