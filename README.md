# C-Spec: Distributed LLM Scheduler

C-Spec is an experimental system for sending language-model requests to a pool of independent worker machines. A coordinator accepts prompts, selects a worker, and records the result and timing data. The project lets you compare scheduling policies and see how worker availability and latency affect responses.

This README describes the deployment currently used for the demo: **the coordinator runs on your AWS EC2 instance in K3s; the dashboard runs on your Windows computer in Minikube; Kaggle notebooks and Docker Compose workers provide model inference.** The dashboard sends requests to EC2. The models run on the workers, not on the coordinator.

## 1. How the parts fit together

```text
Browser
  └── Streamlit dashboard on your Windows PC (Minikube)
        └── HTTPS through Tailscale Funnel
              └── Coordinator API on EC2 (K3s)
                    ├── SQLite request and metrics database on an EC2 volume
                    └── queued jobs claimed by workers
                          ├── Kaggle notebook worker(s), configured for CPU
                          └── Ollama workers on laptop(s), using their local model
```

- **Coordinator (`c-spec-coordinator/coordinator`)**: FastAPI service. It stores jobs and measurements, tracks worker heartbeats, chooses workers, and exposes authenticated API routes.
- **Dashboard (`c-spec-coordinator/ui`)**: Streamlit interface. It shows workers and recorded metrics, accepts a manual prompt, and can submit a batch from 100 preset demo prompts.
- **Kaggle workers**: notebook sessions that load the model and repeatedly heartbeat to EC2, claim queued jobs, run inference, and submit results. They need to remain running to accept work. Kaggle sessions are temporary and may stop.
- **Laptop workers (`c-spec-worker1`, `c-spec-worker2`, `c-spec-worker3`)**: Docker Compose projects. Each runs Ollama and a worker process that polls EC2. The Compose files assign IDs such as `laptop-rtx4060`, `laptop-gtx1650ti`, and `hp-worker-3`.
- **Kubernetes**: K3s runs the EC2 coordinator. Minikube runs the local dashboard deployment used in the demo. The repository's `k8s/app.yaml` also contains a local coordinator deployment for development; the production/demo coordinator is the one on EC2.
- **Tailscale Funnel**: provides the HTTPS address Kaggle, laptops, and the dashboard use to reach the EC2 coordinator. The coordinator still checks API and worker bearer tokens.

## 2. Scheduling policies

Choose a policy in the dashboard before submitting a prompt:

- **Round robin**: sends each new request to the next available worker in rotation.
- **Least outstanding**: chooses an available worker with fewer queued or leased jobs.
- **Fixed-delay hedge**: may send a backup attempt after a configured wait, if another worker is available and the backup budget allows it.
- **Adaptive conformal**: predicts attempt time from prior observations and prompt size, estimates an upper latency bound, then may launch a backup if that bound exceeds the target and the duplicate-work budget allows it.

The adaptive estimate has cold-start and low-history fallbacks, then fits a small per-worker ridge model after enough observations. In the current queue path, network RTT is not actively measured for the forecast and is supplied as zero. Queue workers return completed generations, so the dashboard's worker-side first-token time is not the same as end-to-end time until text first appears in a user's browser. A cancellation request is not proof that the worker stopped generating. These are experimental measurements, not service-level guarantees.

## 3. Before starting

You need:

- The AWS EC2 instance running, with K3s, the coordinator deployment, its persistent volume, and the API/worker Kubernetes secrets already configured.
- Tailscale connected on EC2 and the Funnel route enabled for the coordinator's NodePort (currently port `30080`, exposed on HTTPS port `8443`).
- Docker Desktop running on each laptop that will run a Compose worker. For NVIDIA GPU workers, Docker Desktop must have working GPU support; the HP worker can run using its configured Ollama setup.
- Minikube running on the Windows computer that hosts the dashboard.
- A Kaggle notebook with Internet enabled and the project worker cell available. Set the Kaggle accelerator to **None** for the CPU-only Kaggle setup.
- The current `API_TOKEN` and `WORKER_TOKEN`. They are secrets: do not put them in this README, source files, screenshots, or a public repository. The dashboard's API token must match the EC2 coordinator's API token; all workers' worker token must match the EC2 worker token.

The EC2 deployment manifest used during initial setup is stored on the instance as `~/cspec-coordinator/coordinator-ec2.yaml`; it is not the same as the local development manifest `k8s/app.yaml` in this repository. Keep the EC2 manifest and its secrets backed up securely.

## 4. Start the EC2 coordinator

1. Start the EC2 instance in AWS and connect to it using your configured SSH method.
2. Check that K3s and the coordinator are ready:

   ```bash
   sudo k3s kubectl get nodes
   sudo k3s kubectl -n c-spec get pods -o wide
   sudo k3s kubectl -n c-spec rollout status deployment/coordinator
   ```

3. Check the coordinator locally on EC2:

   ```bash
   curl -i http://127.0.0.1:30080/health
   ```

   A healthy response contains `"ok": true`. The health route is for connectivity checks; dashboard and worker routes also require their bearer token.

4. Confirm the Funnel points at the coordinator NodePort:

   ```bash
   sudo tailscale funnel status
   ```

   It should show the HTTPS Funnel URL forwarding to `http://127.0.0.1:30080`. Use the exact current HTTPS URL from this output as `COORDINATOR_URL` below. If the Funnel is not configured, the setup used:

   ```bash
   sudo tailscale funnel --bg --https=8443 http://127.0.0.1:30080
   ```

5. From the Windows computer, confirm the public coordinator health endpoint responds. Replace the example URL with the current EC2 Tailscale Funnel address:

   ```powershell
   Invoke-RestMethod -Uri "https://<EC2-TAILSCALE-NAME>.tail5be266.ts.net:8443/health"
   ```

If this fails, do not start workers yet. Check that EC2 is running, the pod is Ready, Funnel is forwarding to port `30080`, and the URL is correct.

## 5. Start the dashboard on Windows

Open PowerShell at the project root (`C:\Users\sreeh\c_spec\c_spec`). Start Minikube if needed, then rebuild the UI image and restart only the UI deployment:

```powershell
minikube start
minikube image build -t cspec-ui:auto-traffic-v1 .\c-spec-coordinator\ui
minikube kubectl -- -n c-spec rollout restart deployment/ui
minikube kubectl -- -n c-spec rollout status deployment/ui
```

The UI deployment must already exist in the `c-spec` namespace and have `COORDINATOR_URL` set to the EC2 Funnel URL. Its `API_TOKEN` must match the token configured on EC2. The current UI manifest is `k8s/app.yaml`; review its URL and secret reference before applying it. Avoid applying the local coordinator portion of that manifest as a replacement for the EC2 deployment.

Open the dashboard:

```powershell
minikube service ui -n c-spec
```

The command prints or opens the dashboard address. On the dashboard, the Workers section should show workers after they have started and sent heartbeats.

## 6. Start laptop workers

Repeat these steps on every laptop that should receive jobs. Use that laptop's matching folder and keep the PowerShell window available until the worker is running.

1. Start Docker Desktop and open PowerShell in the worker folder. For example:

   ```powershell
   cd C:\Users\<USERNAME>\Downloads\c-spec-worker1
   ```

   Use the actual location of the folder. Worker folders are independent; copy the complete folder, not just its `compose.yaml`.

2. Set the coordinator URL and worker token in the same PowerShell session. The secure prompt below hides token input:

   ```powershell
   $env:COORDINATOR_URL = "https://<EC2-TAILSCALE-NAME>.tail5be266.ts.net:8443"
   $secureToken = Read-Host "Paste the current WORKER_TOKEN" -AsSecureString
   $tokenPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureToken)
   try {
       $env:WORKER_TOKEN = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($tokenPointer)
   }
   finally {
       [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($tokenPointer)
   }
   ```

   Do not paste the conversion lines twice. They are a single block. Keep the token private.

3. Start Ollama, download the model once, then build and start the worker:

   ```powershell
   docker compose up -d ollama
   docker compose exec ollama ollama pull qwen2.5:1.5b
   docker compose up -d --build worker
   docker compose ps
   docker compose logs --tail 50 worker
   ```

   The first model download can take time. The worker log should show the service started; the dashboard should list its configured worker ID after its heartbeat arrives.

4. Clear the token from the current PowerShell session after startup:

   ```powershell
   $env:WORKER_TOKEN = $null
   ```

   The running container retains the environment it needs. Repeat the setup after a new PowerShell session before running Compose commands that need `WORKER_TOKEN`.

To stop a laptop worker without deleting its downloaded model:

```powershell
docker compose down
```

## 7. Start Kaggle CPU workers

For each Kaggle notebook worker:

1. Open the notebook containing the C-Spec worker code and enable Internet access.
2. In Kaggle Secrets, set `CSPEC_COORDINATOR_URL` to the EC2 Funnel URL and `CSPEC_WORKER_TOKEN` to the current worker token.
3. Set the notebook accelerator to **None** so the worker uses CPU.
4. Run the notebook cells in order. The model must load before the worker begins polling; the first model download may take several minutes.
5. Leave the polling cell running. Confirm that its heartbeat is successful and that its worker ID appears in the dashboard.

Start separate notebook sessions with distinct worker IDs if you want multiple Kaggle workers. Kaggle sessions are temporary; when a session stops or disconnects, that worker will stop claiming jobs.

## 8. Send prompts and see metrics

- For a one-off request, select **Manual prompt**, enter text, and select **Send request**.
- For automated traffic, select **Automated demo traffic**, choose a batch size from 1 to 100, optionally set a delay between submissions, then select **Run automated demo**. The default batch size is 10 to avoid accidentally submitting 100 jobs at once.
- The dashboard displays job status, responding worker, worker-side TTFT, completion time, and returned answer. Requests are saved in the coordinator's SQLite database on its persistent volume.
- Use the Recorded metrics section to review scheduler results. Compare policies over multiple runs; a single prompt or a small sample is not a reliable performance comparison.

The worker and dashboard APIs are authenticated. Useful coordinator routes include `GET /health`, `GET /workers`, `GET /metrics`, `GET /requests`, `POST /worker-jobs`, `GET /worker-jobs/{job_id}`, `POST /worker-jobs/claim`, and `POST /worker-jobs/{job_id}/result`.

## 9. Troubleshooting

| Symptom | First checks |
| --- | --- |
| Dashboard says it cannot reach the coordinator | Check EC2 pod readiness, the Funnel destination/URL, and Windows access to `/health`. |
| Dashboard reports `Invalid API token` or `401` | The dashboard `API_TOKEN` does not match the EC2 coordinator's `API_TOKEN`. Update the Kubernetes secret consumed by the UI and restart the UI deployment. |
| Worker gets `502 Bad Gateway` | Check the EC2 coordinator pod, Funnel status and destination, then test the HTTPS `/health` URL from the worker's network. |
| Worker does not appear | Check the worker token, exact coordinator URL, running notebook/container, heartbeat logs, and whether the worker's model ID matches jobs. |
| Compose reports a missing `COORDINATOR_URL` or `WORKER_TOKEN` | Set both variables in the same PowerShell session before running `docker compose`. |
| `docker compose exec ollama` says Ollama is not running | First run `docker compose up -d ollama`, then pull or list the model. |
| Worker is idle | Idle means it is connected and waiting. Submit a prompt and check whether its job becomes leased and then done. |
| A request stays queued | Confirm at least one worker is online, its heartbeat is recent, and it supports the requested model. |

## 10. Project folders

```text
c-spec-coordinator/
  coordinator/     FastAPI coordinator and adaptive prediction code
  ui/              Streamlit dashboard
  compose.yaml     Local Compose development setup
c-spec-worker1/    RTX 4060 Ollama worker
c-spec-worker2/    GTX 1650 Ti Ollama worker
c-spec-worker3/    HP laptop Ollama worker
k8s/app.yaml       Minikube development/demo manifests
target-architecture.md
                   Short architecture note
```

The EC2 K3s coordinator manifest and secret values are deployment-specific and are stored on the EC2 instance, not in this repository. Never commit private keys, API tokens, worker tokens, or populated secret files.
