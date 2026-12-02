import json
import os
import time
import requests
import streamlit as st



API_URL = os.getenv("COORDINATOR_URL", "http://localhost:8000").rstrip("/")
API_TOKEN = os.getenv("API_TOKEN", "")
API_HEADERS = {"Authorization": f"Bearer {API_TOKEN}"}

st.set_page_config(page_title="C-Spec Scheduler", page_icon="☁️", layout="wide")
st.title("C-Spec: Heterogeneous LLM Scheduler")
st.caption("Compare routing policies and run manual or automated traffic across your workers.")

DEMO_PROMPTS = [
    "Why is the sky blue? Answer in about three sentences.",
    "How do ocean tides work? Answer in about three sentences.",
    "Why do leaves change color in autumn? Answer in about three sentences.",
    "How does a rainbow form? Answer in about three sentences.",
    "How do bees help plants reproduce? Answer in about three sentences.",
    "Why do we see different phases of the Moon? Answer in about three sentences.",
    "How do plants turn sunlight into energy? Answer in about three sentences.",
    "What causes wind? Answer in about three sentences.",
    "Why does ice float on water? Answer in about three sentences.",
    "How do airplanes stay in the air? Answer in about three sentences.",
    "Why do stars appear to twinkle? Answer in about three sentences.",
    "What causes earthquakes? Answer in about three sentences.",
    "How do glaciers shape landscapes? Answer in about three sentences.",
    "Why is the ocean salty? Answer in about three sentences.",
    "How do birds navigate during migration? Answer in about three sentences.",
    "What is the water cycle? Explain it simply.",
    "Why do deserts get cold at night? Answer in about three sentences.",
    "How do volcanoes form? Answer in about three sentences.",
    "What makes a planet different from a star? Answer in about three sentences.",
    "How do seeds know when to sprout? Answer in about three sentences.",
    "Explain the difference between weather and climate.",
    "How do solar panels generate electricity? Answer in about three sentences.",
    "What is renewable energy? Give two examples.",
    "How does a battery store energy? Answer in about three sentences.",
    "Why are power lines designed to use high voltage? Answer simply.",
    "How does a refrigerator keep food cold? Answer in about three sentences.",
    "What is the difference between an electric motor and a generator?",
    "How does wireless internet send information through the air?",
    "What happens when you type a website address into a browser?",
    "Explain how a touchscreen detects a finger.",
    "What is the difference between memory and storage in a computer?",
    "How does a search engine find useful pages? Answer in about three sentences.",
    "What is encryption and why is it useful? Answer simply.",
    "Explain what an algorithm is using a daily-life example.",
    "What is a database used for? Answer in about three sentences.",
    "How does a QR code store information? Answer simply.",
    "What is machine learning? Explain it for a beginner.",
    "Name two ways people can make online accounts safer.",
    "Why do software updates matter? Answer in about three sentences.",
    "What is cloud computing? Give a simple example.",
    "Explain the difference between a file and a folder.",
    "Why do people need sleep? Answer in about three sentences.",
    "How does the human body cool itself on a hot day?",
    "What do lungs do when we breathe? Answer simply.",
    "How does the heart move blood around the body?",
    "Why is a balanced diet important? Answer in about three sentences.",
    "What is the role of bacteria in digestion? Answer simply.",
    "How do vaccines help protect communities? Explain simply.",
    "Why should people wash their hands before eating?",
    "What is the difference between a virus and a bacterium?",
    "How do muscles work with bones to create movement?",
    "Why is drinking water important for the body?",
    "What is biodiversity and why does it matter?",
    "How can planting trees help a city? Answer in about three sentences.",
    "What causes plastic pollution in the ocean?",
    "Give three practical ways to reduce household food waste.",
    "Why are wetlands important for wildlife and people?",
    "How does composting turn scraps into useful soil?",
    "What is an invasive species? Give one example in general terms.",
    "How can cities reduce the effects of extreme heat?",
    "Why do coral reefs support many kinds of life?",
    "Explain how recycling aluminum can save resources.",
    "What are three habits that make studying more effective?",
    "Explain the difference between a fact and an opinion.",
    "How can someone break a large project into manageable tasks?",
    "What makes constructive feedback useful? Answer in about three sentences.",
    "Give a simple method for checking whether an online claim is reliable.",
    "Why is it useful to take short breaks while learning?",
    "How can a team resolve a disagreement respectfully?",
    "Explain the idea of opportunity cost with a simple example.",
    "What is compound interest? Explain without using a formula.",
    "Why do people create a monthly budget? Answer simply.",
    "How does supply and demand influence prices? Answer in about three sentences.",
    "What is the purpose of a public library in a community?",
    "Why do cities use public transportation? Give two benefits.",
    "How can a neighborhood prepare for a power outage?",
    "What information should a clear emergency message include?",
    "Why are maps useful even when people have GPS?",
    "Explain how a community garden can benefit residents.",
    "What is the difference between a rule and a law? Explain simply.",
    "How can people make a meeting shorter and more productive?",
    "What makes a good password memorable and difficult to guess?",
    "Write a polite two-sentence reminder about an upcoming meeting.",
    "Summarize why exercise can improve both physical and mental health.",
    "Give a three-step plan for organizing a cluttered desk.",
    "Explain photosynthesis to a curious ten-year-old.",
    "Compare a bicycle and a bus for a short trip in a busy city.",
    "List three questions to ask before trusting a surprising statistic.",
    "Describe how a package might travel from a warehouse to a home.",
    "What are the benefits and tradeoffs of working from home?",
    "Suggest a simple one-day itinerary for visiting a science museum.",
    "Explain why clear labels are important when storing files.",
    "Give a short, encouraging explanation of how to learn from a mistake.",
    "How can a small shop reduce energy use without disrupting customers?",
    "What should a beginner consider before choosing a programming language?",
    "Explain why testing a backup is as important as making one.",
    "Give a concise checklist for preparing a laptop for travel.",
    "Describe two ways a school can make its campus more accessible.",
    "Write a clear three-sentence explanation of why passwords should not be reused.",
    "Suggest a low-cost way for a family to save water at home.",
    "Explain how a simple queue helps organize people waiting for a service.",
]


def api_get(path):
    response = requests.get(f"{API_URL}{path}", headers=API_HEADERS, timeout=8)
    response.raise_for_status()
    return response.json()


def create_worker_job(prompt, max_tokens, policy, hedge_delay_ms, duplicate_budget, ttft_target_ms):
    response = requests.post(
        f"{API_URL}/worker-jobs",
        json={
            "prompt": prompt,
            "model_id": "Qwen/Qwen2.5-1.5B-Instruct",
            "max_tokens": max_tokens,
            "experiment_id": "dashboard-demo",
            "policy": policy,
            "hedge_delay_ms": hedge_delay_ms,
            "duplicate_work_budget": duplicate_budget,
            "ttft_target_ms": ttft_target_ms,
        },
        headers=API_HEADERS,
        timeout=30,
    )
    response.raise_for_status()
    return response.json()["job_id"]


def get_worker_job(job_id):
    response = requests.get(
        f"{API_URL}/worker-jobs/{job_id}",
        headers=API_HEADERS,
        timeout=15,
    )
    response.raise_for_status()
    return response.json()


with st.sidebar:
    st.header("Scheduling policy")
    policy_label = st.selectbox(
        "Policy",
        [
            "Round robin (no hedge)",
            "Least outstanding",
            "Fixed-delay hedge",
            "Adaptive conformal",
        ],
    )
    policy = {
        "Round robin (no hedge)": "round_robin",
        "Least outstanding": "least_outstanding",
        "Fixed-delay hedge": "fixed_delay_hedge",
        "Adaptive conformal": "adaptive_conformal",
    }[policy_label]
    hedge_delay_ms = st.slider(
        "Fixed hedge delay (ms)", 100, 5000, 1500, 100,
        disabled=policy != "fixed_delay_hedge",
    )
    ttft_target_ms = st.slider(
        "Adaptive TTFT target (ms)", 100, 10000, 1000, 100,
        disabled=policy != "adaptive_conformal",
    )
    if policy == "fixed_delay_hedge":
        duplicate_budget = st.slider("Maximum backup attempts", 0, 1, 1, 1)
    elif policy == "adaptive_conformal":
        duplicate_budget = st.slider(
            "Adaptive backup budget (last 20 requests)", 0, 20, 4, 1
        )
    else:
        duplicate_budget = 0
    max_tokens = st.slider("Maximum output tokens", 16, 256, 128, 16)
    st.button("Refresh worker status", use_container_width=True)

st.subheader("Workers")
try:
    worker_rows = api_get("/workers")
    st.dataframe(
        [
            {
                "Worker": row["worker_id"],
                "Reachable": "yes" if row["reachable"] else "no",
                "Model": row["model"] or "—",
                "Active requests": row["active_requests"] if row["active_requests"] is not None else "—",
                "Network RTT (ms)": round(row["network_rtt_ms"], 1) if row["network_rtt_ms"] is not None else "—",
                "Error": row["error"] or "",
            }
            for row in worker_rows
        ], use_container_width=True, hide_index=True,
    )
except Exception as exc:
    st.error(f"Could not reach coordinator API at {API_URL}: {exc}")

st.subheader("Send prompts")

st.info(
    "Queue policies: Round Robin, Least Outstanding, Fixed-delay Hedge, and "
    "Adaptive Conformal. Hedging requires another matching worker to be online."
)

input_mode = st.radio(
    "Prompt source",
    ["Manual prompt", "Automated demo traffic"],
    horizontal=True,
)

if input_mode == "Manual prompt":
    prompt = st.text_area(
        "Prompt", height=120, placeholder="Enter a prompt for the worker pool…"
    )
    st.caption(
        f"Prompt length: {len(prompt)} characters · "
        f"estimated {max(1, round(len(prompt) / 4))} tokens"
    )

    if st.button("Send request", type="primary", disabled=not prompt.strip()):
        response_box = st.empty()
        status_box = st.empty()
        try:
            job_id = create_worker_job(
                prompt,
                max_tokens,
                policy,
                hedge_delay_ms,
                duplicate_budget,
                ttft_target_ms,
            )
            status_box.info(f"Job {job_id} queued; waiting for a worker.")

            deadline = time.monotonic() + 30 * 60
            while time.monotonic() < deadline:
                job_status = get_worker_job(job_id)
                if job_status["status"] == "done":
                    result = job_status["result"]
                    response_box.markdown(result["text"])
                    status_box.success(
                        f"Completed by {result['worker_id']} · "
                        f"TTFT {result['first_token_ms']:.0f} ms · "
                        f"total {result['completion_ms']:.0f} ms"
                    )
                    break

                status_box.info(
                    f"Job {job_id} is {job_status['status']}; waiting for a worker…"
                )
                time.sleep(2)
            else:
                status_box.warning(
                    "No result arrived within 30 minutes. The job may still be queued."
                )
        except requests.RequestException as exc:
            st.error(f"Coordinator request failed: {exc}")
        except (KeyError, TypeError, ValueError) as exc:
            st.error(f"Unexpected job response: {exc}")
else:
    st.caption(
        f"Choose from {len(DEMO_PROMPTS)} preset prompts and submit up to all of them "
        "to create scheduler traffic. Requests are recorded alongside manual prompts."
    )
    auto_columns = st.columns(2)
    auto_count = auto_columns[0].slider(
        "Number of prompts", 1, len(DEMO_PROMPTS), 10, 1
    )
    submission_gap = auto_columns[1].slider(
        "Delay between submissions (seconds)", 0, 5, 0, 1
    )
    if st.button("Run automated demo", type="primary"):
        batch = []
        submit_error = None
        for index in range(auto_count):
            demo_prompt = DEMO_PROMPTS[index % len(DEMO_PROMPTS)]
            try:
                job_id = create_worker_job(
                    demo_prompt,
                    max_tokens,
                    policy,
                    hedge_delay_ms,
                    duplicate_budget,
                    ttft_target_ms,
                )
                batch.append(
                    {
                        "number": index + 1,
                        "prompt": demo_prompt,
                        "job_id": job_id,
                        "status": "queued",
                        "worker_id": None,
                        "ttft_ms": None,
                        "completion_ms": None,
                        "text": None,
                        "error": None,
                    }
                )
            except requests.RequestException as exc:
                submit_error = str(exc)
                break

            if submission_gap and index + 1 < auto_count:
                time.sleep(submission_gap)

        if submit_error:
            st.error(f"Could not submit the full batch: {submit_error}")

        if batch:
            progress = st.progress(0.0)
            batch_status = st.empty()
            results_table = st.empty()
            deadline = time.monotonic() + 30 * 60
            pending = {item["job_id"] for item in batch}

            while pending and time.monotonic() < deadline:
                for item in batch:
                    if item["job_id"] not in pending:
                        continue
                    try:
                        status_response = get_worker_job(item["job_id"])
                        item["status"] = status_response["status"]
                        if item["status"] == "done":
                            result = status_response["result"] or {}
                            item["worker_id"] = result.get("worker_id")
                            item["ttft_ms"] = result.get("first_token_ms")
                            item["completion_ms"] = result.get("completion_ms")
                            item["text"] = result.get("text", "")
                            pending.remove(item["job_id"])
                    except requests.RequestException as exc:
                        item["status"] = "error"
                        item["error"] = str(exc)
                        pending.remove(item["job_id"])

                complete_count = len(batch) - len(pending)
                progress.progress(complete_count / len(batch))
                batch_status.info(
                    f"Automated traffic: {complete_count}/{len(batch)} requests finished."
                )
                results_table.dataframe(
                    [
                        {
                            "#": item["number"],
                            "Prompt": item["prompt"],
                            "Status": item["status"],
                            "Worker": item["worker_id"] or "—",
                            "TTFT (ms)": item["ttft_ms"],
                            "Total (ms)": item["completion_ms"],
                            "Error": item["error"] or "",
                        }
                        for item in batch
                    ],
                    use_container_width=True,
                    hide_index=True,
                )
                if pending:
                    time.sleep(2)

            if pending:
                batch_status.warning(
                    f"Timed out waiting for {len(pending)} request(s); they may still be queued."
                )
            else:
                batch_status.success("Automated demo traffic completed.")

            for item in batch:
                if item["text"]:
                    with st.expander(
                        f"Prompt {item['number']} · {item['worker_id']} · "
                        f"{item['ttft_ms']:.0f} ms TTFT"
                    ):
                        st.markdown(item["text"])

st.divider()
st.subheader("Recorded metrics")
try:
    metrics = api_get("/metrics")
    cols = st.columns(6)
    cols[0].metric("Requests", metrics["total_requests"])
    cols[1].metric("Hedge rate", f"{metrics['hedge_rate']:.0%}")
    cols[2].metric("P50 TTFT", f"{metrics['p50_ttft_ms']:.0f} ms" if metrics["p50_ttft_ms"] is not None else "—")
    cols[3].metric("P95 TTFT", f"{metrics['p95_ttft_ms']:.0f} ms" if metrics["p95_ttft_ms"] is not None else "—")
    coverage = metrics["adaptive_observed_upper_coverage"]
    cols[4].metric("Adaptive upper-bound coverage", f"{coverage:.0%}" if coverage is not None else "—")
    cols[5].metric("Adaptive attempts", metrics["adaptive_prediction_attempts"])
    st.caption("Coverage is empirical on recorded adaptive attempts; it is not a guarantee, especially with small or shifting samples.")
    history = api_get("/requests?limit=50")
    if history:
        columns = [
            "created_at", "policy", "prompt_chars", "primary_worker", "backup_worker",
            "primary_ttft_ms", "backup_ttft_ms", "winner_attempt", "winner_worker",
            "loser_worker", "loser_output_chunks", "loser_cancel_requested", "ttft_ms",
            "predicted_primary_ms", "upper_primary_ms", "ttft_target_ms",
            "adaptive_hedge_delay_ms", "duplicate_budget_used_before", "outcome", "error",
        ]
        st.dataframe([{key: row.get(key) for key in columns} for row in history], use_container_width=True, hide_index=True)
    else:
        st.info("No requests have been recorded yet.")
except Exception as exc:
    st.caption(f"Metrics will appear after the coordinator API is available ({exc}).")
