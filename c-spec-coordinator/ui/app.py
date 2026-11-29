import json
import os

import requests
import streamlit as st


API_URL = os.getenv("COORDINATOR_URL", "http://localhost:8000").rstrip("/")

st.set_page_config(page_title="C-Spec Scheduler", page_icon="☁️", layout="wide")
st.title("C-Spec: Heterogeneous LLM Scheduler")
st.caption("Compare routing policies, adaptive TTFT estimates, and speculative hedging.")


def api_get(path):
    response = requests.get(f"{API_URL}{path}", timeout=8)
    response.raise_for_status()
    return response.json()


with st.sidebar:
    st.header("Scheduling policy")
    policy_label = st.selectbox(
        "Policy",
        ["Round robin (no hedge)", "Least outstanding", "Fixed-delay hedge", "Adaptive conformal"],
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
    ttft_target_ms = st.slider("TTFT target (ms)", 100, 10000, 1000, 100)
    duplicate_budget = st.slider(
        "Duplicate work budget (hedges / last 20 adaptive requests)", 0, 20, 4,
        disabled=policy != "adaptive_conformal",
    )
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

st.subheader("Submit a prompt")
prompt = st.text_area("Prompt", height=120, placeholder="Enter a prompt for the local LLM workers…")
st.caption(f"Prompt length: {len(prompt)} characters · estimated {max(1, round(len(prompt) / 4))} tokens")

if st.button("Send request", type="primary", disabled=not prompt.strip()):
    response_box, status_box = st.empty(), st.empty()
    answer, request_meta, done_meta, error_meta = "", None, None, None
    current_event = "message"
    payload = {
        "prompt": prompt, "max_tokens": max_tokens, "policy": policy,
        "hedge_delay_ms": hedge_delay_ms, "ttft_target_ms": ttft_target_ms,
        "duplicate_work_budget": duplicate_budget,
    }
    try:
        with requests.post(f"{API_URL}/chat", json=payload, stream=True, timeout=(10, None)) as response:
            response.raise_for_status()
            for raw_line in response.iter_lines(decode_unicode=True):
                if not raw_line:
                    continue
                line = raw_line.decode("utf-8") if isinstance(raw_line, bytes) else raw_line
                if line.startswith("event:"):
                    current_event = line[6:].strip()
                elif line.startswith("data:"):
                    data = json.loads(line[5:].strip())
                    if current_event == "meta":
                        request_meta = data
                        status_box.info(
                            f"Request {data['request_id']} · primary {data['primary_worker']} · "
                            f"backup {data.get('backup_worker') or 'not launched'} · "
                            f"prompt {data['prompt_chars']} chars · "
                            f"predicted primary TTFT {data['predictions'][data['primary_worker']]['predicted_ttft_ms']:.0f} ms "
                            f"(upper {data['predictions'][data['primary_worker']]['upper_ttft_ms']:.0f} ms)"
                        )
                    elif current_event == "token":
                        answer += data.get("text", "")
                        response_box.markdown(answer)
                    elif current_event == "done":
                        done_meta = data
                    elif current_event == "error":
                        error_meta = data
                        st.error(data.get("error", "Request failed"))
                        if data.get("attempts"):
                            st.dataframe(
                                [
                                    {
                                        "Attempt": attempt["attempt_role"],
                                        "Worker": attempt["worker_id"],
                                        "Status": attempt["status"],
                                        "First-token time (ms)": attempt["first_token_ms"],
                                        "Error": attempt.get("error"),
                                        "Cancellation": "requested; stop unconfirmed" if attempt.get("cancel_requested") else "—",
                                    }
                                    for attempt in data["attempts"]
                                ], use_container_width=True, hide_index=True,
                            )
        if done_meta:
            status_box.success(
                f"Winner: {done_meta['winner_attempt']} attempt on {done_meta['winner_worker']} · "
                f"TTFT {done_meta['ttft_ms']:.0f} ms · total {done_meta['completion_ms']:.0f} ms"
            )
            st.dataframe(
                [
                    {
                        "Attempt": attempt["attempt_role"],
                        "Worker": attempt["worker_id"],
                        "Status": attempt["status"],
                        "First-token time (ms)": round(attempt["first_token_ms"], 1) if attempt["first_token_ms"] is not None else None,
                        "Chunks produced": attempt["output_chunks"],
                        "Winner": attempt["worker_id"] == done_meta["winner_worker"],
                        "Cancellation": "requested; stop unconfirmed" if attempt.get("cancel_requested") else "—",
                    }
                    for attempt in done_meta["attempts"]
                ], use_container_width=True, hide_index=True,
            )
            st.caption(
                f"Backup launched: {done_meta['backup_launched']} · "
                f"Losing attempt chunks observed before cancellation: {done_meta['loser_output_chunks']} "
                "(this is a proxy for duplicate work, not GPU work confirmed by the worker)."
            )
        elif request_meta is None:
            if not error_meta:
                st.warning("The stream ended before a response event was received.")
    except Exception as exc:
        st.error(f"Request failed: {exc}")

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
