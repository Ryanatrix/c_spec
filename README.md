# C-Spec — Adaptive Scheduling for Heterogeneous LLM Workers

## Project summary

C-Spec is a cloud-computing research prototype that routes large language model (LLM) requests across heterogeneous inference workers and studies the trade-off between response latency and redundant computation. It combines per-worker latency prediction, an online upper-latency estimate, and speculative hedging: when the primary worker appears likely to miss a time-to-first-token target, the coordinator may start the same request on a backup worker and return output from the attempt that produces a token first.

The current implementation consists of an AWS EC2 coordinator and Streamlit dashboard, plus two laptop-based Ollama workers connected through private Tailscale Serve HTTPS endpoints. The laptops host the models; EC2 hosts the API, UI, and SQLite request history. Kubernetes, Kaggle workers, automated parameter search, and cost/energy metering are proposed extensions, not current features.

> **Research honesty:** The project implements an experimental scheduling policy inspired by tail-latency hedging and adaptive conformal inference. Its online upper estimates and observed coverage are not currently a formal guarantee. The novelty claim must be supported by comparative experiments; hedging, conformal prediction, and LLM scheduling are established topics individually.

## Project aim

The aim is to design and experimentally evaluate a scheduler for LLM requests served by a small heterogeneous cluster where workers differ in hardware and may experience changing load or temporary unavailability. The scheduler should use recent observations and request/worker context to make an informed routing decision, while limiting how often it replicates requests.

### Research question

> Under heterogeneous worker speeds and varying prompt sizes/load, can a per-worker online TTFT predictor with an adaptive upper-latency estimate make speculative replication more selective than a fixed-delay hedge, improving tail response latency while respecting an explicit duplicate-launch budget?

### Research objectives

1. Build a real coordinator-to-worker prototype with streamed LLM output and persistent request/attempt telemetry.
2. Compare simple routing baselines (round robin and least outstanding) with fixed-delay and adaptive hedging.
3. Predict time to first token (TTFT) from recent worker observations, prompt size, active requests, and measured network round-trip time (RTT).
4. Estimate a one-sided upper TTFT value from prior prediction residuals and display empirical coverage.
5. Make the adaptive hedge decision depend on a TTFT target and rolling hedge budget.
6. Evaluate latency and the cost proxy of speculative work under controlled workload and worker-availability conditions.

## Problem formulation

For request `r`, let `x_r` contain request features (currently prompt character count) and the latest worker state. Let `T_{r,i}` be the TTFT if worker `i` serves the request, and let `W_r` denote redundant work caused by a duplicate attempt. The system wants low response time while avoiding unlimited replication.

A useful research-level formulation is:

```text
minimize over scheduling policy π:  E[TTFT(π)] + λ E[W_duplicate(π)]
subject to:                         P(TTFT(π) ≤ τ) ≥ 1 - δ
                                    rolling hedge launches ≤ B
```

Here `λ` expresses the trade-off between latency and redundant work, `B` is a hedge budget, `τ` is a target, and `δ` is a tolerable target-miss probability. This equation is the **research objective**, not an optimization problem currently solved exactly by the code. In the prototype, the adaptive policy compares a worker's estimated upper TTFT with `τ` and applies a rolling limit on hedge launches; it does not enforce the chance constraint as a formal guarantee. Its budget counts launches in recent adaptive requests; it does not measure GPU-seconds, joules, tokens, or dollars.

The first-token race can be described as `T_finish = min(T_primary, d + T_backup)` when a backup starts after delay `d`, provided both attempts succeed. This expression explains the latency mechanism. It does not imply independent worker latencies: shared network conditions, thermal throttling, model loading, and correlated contention can make the attempts dependent.

## Theory and concepts

### TTFT and tail latency

**Time to first token (TTFT)** is elapsed time from the request being accepted by the serving path to the first generated output token becoming available to the client. It is different from total completion latency, which ends when generation finishes. TTFT is useful for interactive responsiveness; completion time and inter-token latency matter for other user experiences and should also be recorded when possible.

The latency distribution often has a long right tail. Even if typical requests are fast, rare slow requests can dominate P95/P99 and become more likely as systems combine many components. Dean and Barroso's *The Tail at Scale* describes this problem and discusses hedged requests as a technique: issue a request to one replica, then issue another after a delay if the first is unusually slow; use the first successful response and cancel outstanding copies where possible.

### Speculative hedging

Hedging trades extra resource use for a chance to reduce waiting on a slow primary. A short delay can make more requests duplicate; a long delay saves work but helps fewer tail requests. The backup should be sent to a distinct available worker where possible. If both attempts use the same bottleneck or cancellation is slow, the hedge can add load and worsen latency for other requests.

The C-Spec UI exposes two hedge policies:

- **Fixed-delay hedge:** launch the second attempt after the user-configured delay if no first token has arrived.
- **Adaptive conformal:** predict worker TTFTs; select the primary with the lowest upper estimate; if that upper estimate exceeds the target and the budget permits, launch a backup after a target-derived delay.

The coordinator streams output from the first token-producing attempt and requests cancellation of the other attempt. Cancellation is not confirmed by the coordinator. It records cancellation as requested and counts output chunks observed from the losing attempt as a limited duplicate-work proxy.

### Online TTFT point prediction

For worker `i` and request `r`, the current code predicts TTFT with a small feature model:

```text
ŷ(r,i) = β₀ + β₁(prompt_chars / 256)
                 + β₂(active_requests)
                 + β₃(network_RTT_ms / 100)
```

After six usable samples, coefficients are fit by ridge-regularized least squares over up to 200 recent observations. The intercept is not penalized; other coefficients receive ridge value `0.05`. Before six observations, a feature-scaled worker median is used; before any observations, the configured default hedge delay supplies a cold-start estimate. Floors and heuristic scaling in these fallbacks are engineering safeguards, not a validated physical model of GPU performance.

### One-sided residual upper estimate

For each completed attempt with a prior prediction, the nonnegative residual is:

```text
e_t = max(0, TTFT_t - ŷ_t)
U_t = ŷ_t + empirical_quantile_(1 - α_t)(recent residuals)
```

`U_t` is a predicted upper value used by the adaptive policy, not a guaranteed maximum. At cold start, the code adds a bootstrap margin `max(250 ms, 0.5 × ŷ)` when there are no residuals. Otherwise it uses an order statistic from up to 200 recent residuals.

### Conformal prediction and adaptive calibration

Conformal prediction calibrates a predictive set or bound using prediction errors (nonconformity scores). Under exchangeability, standard conformal methods can provide finite-sample marginal coverage. Online adaptive conformal inference (ACI) studies sequential settings and updates a calibration level in response to previous misses, aiming for long-run coverage frequency under its stated procedure and assumptions.

C-Spec initializes each worker's `α` to `0.10`. After an attempt, it updates:

```text
α_next = clip(α_current + γ(α_target - miss), 0.01, 0.5)
γ = 0.05; miss = 1 if observed_TTFT > prior_upper, otherwise 0
```

A miss decreases `α`, making a higher residual quantile more conservative; a covered observation increases `α` toward a less conservative bound. This is an ACI-inspired update. The exact implementation includes practical choices such as a clipped alpha range, a finite recent residual window, a learned point model, and a bootstrap cold-start rule. The current dashboard's coverage is an empirical statistic; **do not state that this implementation inherits a theorem or guarantees 90% future coverage** without a separate proof that covers these design choices and the deployment data process.

### Heterogeneous LLM serving: prefill and decode

Autoregressive LLM generation has two computational phases. **Prefill** processes the prompt and constructs the attention key/value (KV) cache; its latency is influenced by prompt length and compute. **Decode** generates tokens one at a time while updating/reading the KV cache; its throughput is often sensitive to memory bandwidth and concurrent sequences. Research such as DistServe studies separating prefill and decode across resources to meet service objectives.

C-Spec currently treats each worker's request as one end-to-end stream. Prompt character count is only a coarse input feature. It does **not** separately measure prefill time, time per output token, decode throughput, or KV-cache transfer, and it does not perform prefill/decode disaggregation. These can be future measurement directions, but must not be presented as implemented behavior.

## Architecture

```text
Browser on tailnet
    │ private HTTPS (Tailscale Serve)
    ▼
EC2 coordinator host
    ├── Streamlit UI container :8501
    ├── FastAPI coordinator :8000
    └── SQLite request/calibration database (Docker named volume)
             │ GET /health, GET /status, POST /generate (SSE)
             │ private HTTPS to laptop Tailscale Serve URLs
       ┌─────┴────────┐
       ▼              ▼
 Laptop worker 1   Laptop worker 2
 FastAPI worker    FastAPI worker
 Ollama/model      Ollama/model
 NVIDIA GPU        NVIDIA GPU
```

The coordinator is configured with two static `WORKER_n_ID` and `WORKER_n_URL` pairs in its private `.env` file. It probes `/health` and `/status`, estimates network RTT, and makes a request to `/generate`. Worker model execution is handled by Ollama on the laptop. Tailscale Serve supplies private HTTPS routing; it does not itself schedule or coordinate inference.

The coordinator/UI are built and run with Docker Compose on EC2. Each laptop has its own worker/Ollama Compose project. The coordinator and UI ports bind to EC2 loopback; Tailscale Serve exposes the UI to tailnet devices. The worker's port similarly binds locally and is served over its private Tailscale hostname.

## Implementation status

### Implemented in the checked-in prototype

- Two statically configured workers with health/status probing and reachability handling.
- Ollama-backed worker API with model and worker ID settings, active-request count, and Server-Sent Event generation stream.
- Round-robin and least-outstanding single-attempt routing.
- Fixed-delay and adaptive hedging with a first-token race and cancellation request to the losing attempt.
- Per-worker TTFT prediction, residual upper estimates, adaptive alpha state, TTFT target, and a rolling hedge-launch budget.
- Streamlit interface showing worker health, request submission, per-attempt output, and history/metrics.
- SQLite request records, attempt data, online calibration state, and schema migration by adding missing columns.
- Docker Compose deployment for coordinator/UI and separate Docker Compose deployment for each worker.
- AWS EC2 coordinator access and private Tailscale connectivity used in the prototype workflow.

### Not implemented yet

- Kaggle notebook workers or any dynamic cluster discovery; current coordinator statically calls two worker URLs.
- Kubernetes manifests, Helm charts, or a Kubernetes-vs-Compose experiment.
- Automated workload generation, full experiment orchestration, reproducible seeds/config bundles, or automatic hyperparameter search.
- Accurate loser GPU-work measurement, energy measurement, cost accounting, or business-cost model.
- Confirmed remote cancellation; current status only indicates cancellation was requested.
- Prefill/decode phase timing or phase-aware scheduling.
- A proof or formal calibration guarantee for the exact deployed predictor/update.
- Production authentication, multi-user authorization, durable queue semantics, or an SLA.

## Repository layout

```text
Cspec/
├── README.md                    # Project aim, theory, methodology, evaluation, limits
├── c-spec-coordinator/
│   ├── README.md                # Coordinator/UI build, config, run, API
│   ├── compose.yaml
│   ├── .env.example
│   ├── coordinator/
│   │   ├── app.py
│   │   └── adaptive.py
│   └── ui/
│       └── app.py
└── c-spec-worker1/
    ├── README.md                # Worker setup, endpoints, GPU/model, Tailscale
    ├── compose.yaml
    └── worker/
        └── app.py
```

The teammate can use the same worker source under `c-spec-worker2` but must give it a distinct `WORKER_ID` and configure its corresponding URL/ID in their coordinator `.env`. Do not rely on renaming a directory to change the runtime worker ID: the current ID is set in the worker Compose environment.

## Aim of the evaluation

The experiment should test whether adaptive hedging helps in the conditions it is designed for, and what extra work it causes. Compare:

1. Round robin (routing baseline).
2. Least outstanding (queue/load-aware baseline).
3. Fixed-delay hedge (replication baseline).
4. Adaptive conformal (proposed combination).

Keep model, prompt set, output-token cap, and machine configuration fixed across comparable policy trials. Vary prompt length, worker load, and worker availability intentionally. Repeat runs, separate warm-up from measurement, record a configuration manifest, and retain request-level observations. Report sample counts and uncertainty, not only a single dashboard screenshot.

### Outcomes to report

- P50/P95 (and preferably P99 if enough data) TTFT and completion latency.
- Deadline/TTFT-target miss rate.
- Hedge launch rate and which attempt won (primary versus backup).
- Prediction error (e.g. MAE) and empirical upper-bound coverage by worker/prompt/load condition.
- Losing-attempt output chunks or generated tokens if available, clearly labeled as a proxy for duplicate work.
- Worker failures/unavailability and requests that failed.
- Estimated monetary cost only if rates and assumptions are documented; energy only if measured with a declared method.

Avoid comparing unlike conditions (e.g. different prompt lengths or model warm/cold state) without stratifying or controlling them. Early alpha/coverage values from very few observations are unstable.

## Defensible novelty framing

Do not claim that hedging, conformal prediction, adaptive prediction, or heterogeneous inference scheduling was invented here. A defensible project contribution can be the **design and empirical study of a specific integration**: per-worker prequential TTFT estimation, residual-based adaptive upper estimates, target-triggered hedge timing, and a duplicate-launch budget evaluated on a heterogeneous small LLM cluster, including changing worker availability.

The contribution becomes stronger only if experiments show a reproducible improvement against fixed-delay hedging and simple routing, while quantifying duplicate-work and calibration trade-offs. Until that evidence exists, describe it as the proposed contribution/hypothesis rather than established novelty.

## Limitations and threats to validity

- The adaptive predictor learns from a small and potentially biased sequence of completed attempts. Cold start and fallback behavior may dominate early results.
- Completion samples depend on the policy: hedged requests may only expose one winner's outcome, while the losing attempt may be cancelled or partially observed.
- Worker/network measurements can change with Wi-Fi, Tailscale route, thermal state, model load, Ollama version, and GPU memory pressure.
- Two laptop nodes provide a small cluster; results do not directly establish data-center-scale performance.
- A request duplicated across workers may not have independent latency, especially under common congestion or shared household/college network conditions.
- Output chunks from a loser are not equal to GPU-seconds, energy, or cost.
- The online coverage metric is retrospective and is not a formal reliability guarantee.

## Initial values and hyperparameters

The current values are starting settings chosen to make the prototype usable, not optimized results:

| Parameter | Current value | Purpose |
|---|---:|---|
| Default fixed hedge delay | 1500 ms | Baseline delay before fixed hedge |
| Default TTFT target | 1000 ms | Adaptive policy target |
| Initial alpha | 0.10 | Nominal miscoverage input to residual quantile |
| ACI update step | 0.05 | Alpha adjustment per observed attempt |
| Ridge regularization | 0.05 | Stabilize linear feature fit |
| Minimum observations for ridge | 6 | Use simple fallback before the fit is supported |
| Prediction history | Up to 200 attempts | Fit and residual window |
| Median fallback history | Up to 50 attempts | Sparse-data fallback |
| Adaptive budget window | 20 adaptive requests | Rolling count of hedges |
| Default hedge budget | 4 hedges per window | Limit replication frequency |

These should be tuned through a predefined experiment (e.g. time-ordered validation or walk-forward replay) with latency, coverage, and duplicate-work metrics. Do not tune and report performance on the same small set without explaining the resulting bias.

## Primary references

1. Jeffrey Dean and Luiz André Barroso, “The Tail at Scale,” *Communications of the ACM*, 56(2), 2013. Background for tail latency and hedged requests. [Paper PDF](https://barroso.org/publications/TheTailAtScale.pdf) · [Google Research record](https://research.google/pubs/the-tail-at-scale/)
2. Isaac Gibbs and Emmanuel J. Candès, “Adaptive Conformal Inference Under Distribution Shift,” *NeurIPS*, 2021. Background for online adaptive calibration under changing data. [Paper PDF](https://proceedings.neurips.cc/paper_files/paper/2021/file/0d441de75945e5acbc865406fc9a2559-Paper.pdf) · [arXiv](https://arxiv.org/abs/2106.00170)
3. Yaniv Romano, Evan Patterson, and Emmanuel J. Candès, “Conformalized Quantile Regression,” *NeurIPS*, 2019. Background for conformal calibration of regression intervals; this particular method is not what the prototype implements. [Paper](https://proceedings.neurips.cc/paper/2019/file/5103c3584b063c431bd1268e9b5e76fb-Paper.pdf)
4. Yinmin Zhong et al., “DistServe: Disaggregating Prefill and Decoding for Goodput-optimized Large Language Model Serving,” *OSDI*, 2024. Background for LLM prefill/decode phase separation; C-Spec does not implement phase disaggregation. [Paper](https://www.usenix.org/conference/osdi24/presentation/zhong-yinmin)

## Security

- Keep real coordinator `.env` files, Tailscale URLs, AWS private keys, and cloud credentials out of Git.
- The coordinator has no user authentication in this prototype; keep it private to the tailnet.
- Restrict EC2 SSH ingress to your current trusted IP where practical; avoid exposing service ports publicly.
- Keep Tailscale Funnel disabled for coordinator and worker services.
- Do not commit database files unless a deliberately sanitized research data export is intended.

