"""
ui/app.py — OpsMate Enterprise UI
Run: streamlit run ui/app.py
"""
import json
import time
from pathlib import Path
import sys

import streamlit as st
import requests

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
API_URL = "http://localhost:8000"

st.set_page_config(
    page_title="OpsMate Enterprise",
    page_icon="🤖",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------------------------
# Custom CSS
# ---------------------------------------------------------------------------
st.markdown("""
<style>
.stApp { background-color: #0f1117; color: #e0e0e0; }
.metric-card {
    background: #1c1f2e;
    border: 1px solid #2d3748;
    border-radius: 8px;
    padding: 16px;
    margin: 8px 0;
}
.status-pending   { color: #a0aec0; }
.status-running   { color: #63b3ed; }
.status-waiting   { color: #f6ad55; font-weight: bold; }
.status-approved  { color: #68d391; }
.status-done      { color: #48bb78; font-weight: bold; }
.status-failed    { color: #fc8181; font-weight: bold; }
.status-rejected  { color: #fc8181; }
.severity-low      { background: #276749; color: #c6f6d5; padding: 2px 8px; border-radius: 4px; }
.severity-medium   { background: #744210; color: #fefcbf; padding: 2px 8px; border-radius: 4px; }
.severity-high     { background: #7b341e; color: #fbd38d; padding: 2px 8px; border-radius: 4px; }
.severity-critical { background: #742a2a; color: #feb2b2; padding: 2px 8px; border-radius: 4px; }
</style>
""", unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------

def api_get(path: str):
    try:
        r = requests.get(f"{API_URL}{path}", timeout=5)
        r.raise_for_status()
        return r.json(), None
    except requests.exceptions.ConnectionError:
        return None, "❌ Cannot connect to API. Is the backend running?"
    except Exception as e:
        return None, str(e)


def api_post(path: str, payload: dict):
    try:
        r = requests.post(f"{API_URL}{path}", json=payload, timeout=10)
        r.raise_for_status()
        return r.json(), None
    except requests.exceptions.ConnectionError:
        return None, "❌ Cannot connect to API. Is the backend running?"
    except Exception as e:
        return None, str(e)


def status_badge(status: str) -> str:
    css_class = {
        "pending": "status-pending",
        "running": "status-running",
        "triage": "status-running",
        "search": "status-running",
        "waiting_for_human": "status-waiting",
        "approved": "status-approved",
        "apply_fix": "status-approved",
        "done": "status-done",
        "failed": "status-failed",
        "rejected": "status-rejected",
    }.get(status, "")
    label = status.replace("_", " ").upper()
    return f'<span class="{css_class}">{label}</span>'


def severity_badge(severity: str) -> str:
    css = f"severity-{severity.lower()}"
    return f'<span class="{css}">{severity.upper()}</span>'


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

def page_dashboard():
    st.title("🤖 OpsMate Enterprise")
    st.caption("Autonomous SRE Agent — Real-time Operations Dashboard")

    metrics_data, err = api_get("/metrics")
    if err:
        st.error(err)
        return

    # Top metrics row
    statuses = metrics_data.get("jobs_by_status", {})
    total = metrics_data.get("total_jobs", 0)
    cache = metrics_data.get("cache", {})
    pending_approval = statuses.get("waiting_for_human", 0)

    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Total Jobs", total)
    col2.metric("✅ Done", statuses.get("done", 0))
    col3.metric("⏳ Pending Approval", pending_approval, delta="needs attention" if pending_approval > 0 else None)
    col4.metric("❌ Failed", statuses.get("failed", 0))
    col5.metric("🗃️ Cache Entries", cache.get("total_entries", 0))

    if pending_approval > 0:
        st.warning(f"⚠️ {pending_approval} job(s) are waiting for your approval! Go to the **Approve Jobs** tab.")

    # Status breakdown chart
    if statuses:
        st.subheader("Job Status Distribution")
        import pandas as pd
        df = pd.DataFrame(list(statuses.items()), columns=["Status", "Count"])
        df = df.sort_values("Count", ascending=False)
        st.bar_chart(df.set_index("Status"))


def page_submit():
    st.title("📤 Submit Log for Triage")

    with st.form("submit_form"):
        st.subheader("Log / Error Input")
        log_text = st.text_area(
            "Paste your server log or error message",
            height=200,
            placeholder="e.g. Disk full on /dev/sda1, process nginx crashed with exit code 1",
        )
        col1, col2 = st.columns(2)
        with col1:
            host = st.text_input("Host", placeholder="web-01")
        with col2:
            env = st.selectbox("Environment", ["prod", "staging", "dev"])

        submitted = st.form_submit_button("🚀 Submit for Triage", use_container_width=True)

    if submitted:
        if not log_text.strip():
            st.error("Please enter a log message.")
        else:
            payload = {
                "log": log_text,
                "metadata": {"host": host, "env": env}
            }
            result, err = api_post("/submit-log", payload)
            if err:
                st.error(err)
            else:
                job_id = result.get("job_id", "")
                st.success(f"✅ Job submitted successfully!")
                st.code(f"Job ID: {job_id}", language="text")
                st.info("The worker will now triage this log. Check the **Job Status** tab to monitor progress.")
                st.session_state["last_job_id"] = job_id

    # Pre-filled examples
    st.subheader("📋 Quick Examples")
    examples = [
        ("Disk Full", "Disk full on /dev/sda1. df -h shows / at 100%. Nginx process exiting."),
        ("OOM Kill", "OOM killer invoked: java process pid 12345 killed. free -h shows 0 available."),
        ("SSL Expired", "curl: SSL certificate problem: certificate has expired for api.example.com"),
        ("Pod CrashLoop", "Kubernetes pod app-7d9f8c in CrashLoopBackOff. Exit code 137."),
        ("Connection Refused", "Connection refused to PostgreSQL on port 5432 from app server."),
    ]
    cols = st.columns(len(examples))
    for col, (label, text) in zip(cols, examples):
        if col.button(label, key=f"example_{label}"):
            st.session_state["example_log"] = text
            st.rerun()

    if "example_log" in st.session_state:
        st.text_area("Use this example ↑ by pasting above:", value=st.session_state["example_log"], height=80)


def page_approve():
    st.title("✅ Approve / Review Jobs")
    st.caption("Jobs waiting for human review before AI generates a fix.")

    jobs_data, err = api_get("/jobs?status=waiting_for_human")
    if err:
        st.error(err)
        return

    jobs = jobs_data.get("jobs", [])
    if not jobs:
        st.success("🎉 No jobs pending approval!")
        return

    st.warning(f"⚠️ {len(jobs)} job(s) require your review")

    for job in jobs:
        job_id = job.get("job_id", "")
        with st.expander(f"🔔 Job: {job_id[:8]}… — {job.get('severity', 'unknown').upper()} severity", expanded=True):
            col1, col2 = st.columns([2, 1])
            with col1:
                st.markdown("**📋 Original Log:**")
                st.code(job.get("log", "")[:500], language="text")
                if job.get("triage_summary"):
                    st.markdown(f"**🔍 Triage Summary:** {job.get('triage_summary')}")

            with col2:
                severity = job.get("severity", "medium")
                st.markdown(f"**Severity:** {severity_badge(severity)}", unsafe_allow_html=True)
                st.markdown(f"**Status:** {status_badge(job.get('status', ''))}", unsafe_allow_html=True)
                st.markdown(f"**Created:** {_format_ts(job.get('created_at', ''))}")

            # Show retrieved docs
            result_data, _ = api_get(f"/result/{job_id}")
            if result_data and result_data.get("retrieved_docs"):
                with st.expander("📚 Retrieved Knowledge Base Docs"):
                    for doc in result_data["retrieved_docs"][:3]:
                        st.markdown(f"**[{doc.get('source', 'unknown')}]** score: `{doc.get('score', 0):.3f}`")
                        st.text(doc.get("text", "")[:300] + "...")
                        st.divider()

            # Approval form
            with st.form(f"approve_form_{job_id}"):
                comment = st.text_input("Comment (optional)", placeholder="Add context for the AI fix generator…")
                col_a, col_r = st.columns(2)
                approved = col_a.form_submit_button("✅ Approve — Generate Fix", use_container_width=True)
                rejected = col_r.form_submit_button("❌ Reject", use_container_width=True)

            if approved:
                resp, err = api_post(f"/approve/{job_id}", {"approve": True, "comment": comment})
                if err:
                    st.error(err)
                else:
                    st.success(f"✅ Job approved! Fix is being generated…")
                    time.sleep(1)
                    st.rerun()

            if rejected:
                resp, err = api_post(f"/approve/{job_id}", {"approve": False, "comment": comment})
                if err:
                    st.error(err)
                else:
                    st.warning("Job rejected.")
                    time.sleep(1)
                    st.rerun()


def page_jobs():
    st.title("📋 All Jobs")

    status_filter = st.selectbox(
        "Filter by status",
        ["all", "pending", "running", "waiting_for_human", "done", "failed", "rejected"],
    )

    query = "" if status_filter == "all" else f"?status={status_filter}"
    jobs_data, err = api_get(f"/jobs{query}")
    if err:
        st.error(err)
        return

    jobs = jobs_data.get("jobs", [])
    st.caption(f"Showing {len(jobs)} jobs")

    if not jobs:
        st.info("No jobs found.")
        return

    for job in jobs:
        job_id = job.get("job_id", "")
        status = job.get("status", "")
        severity = job.get("severity", "")

        with st.expander(
            f"{status_badge(status)} {job_id[:8]}… | {severity_badge(severity) if severity else ''} | "
            f"{_format_ts(job.get('created_at', ''))}",
            expanded=False
        ):
            col1, col2 = st.columns([3, 1])
            with col1:
                st.markdown("**Log:**")
                st.code(str(job.get("log", ""))[:300], language="text")
                if job.get("triage_summary"):
                    st.info(f"🔍 {job.get('triage_summary')}")
                if job.get("result"):
                    st.markdown("**📝 Result / Fix:**")
                    st.markdown(job.get("result"))
                if job.get("error"):
                    st.error(f"Error: {job.get('error')}")
            with col2:
                if st.button("📊 View Traces", key=f"traces_{job_id}"):
                    st.session_state["trace_job_id"] = job_id


def page_traces():
    st.title("🔬 Trace Viewer")

    job_id = st.text_input(
        "Enter Job ID",
        value=st.session_state.get("trace_job_id", ""),
        placeholder="paste job UUID here…",
    )

    if not job_id:
        st.info("Enter a job ID to view its execution traces.")
        return

    traces_data, err = api_get(f"/traces/{job_id}")
    if err:
        st.error(err)
        return

    traces = traces_data.get("traces", [])
    if not traces:
        st.warning("No traces found for this job.")
        return

    st.caption(f"{len(traces)} trace entries")

    for i, t in enumerate(traces):
        step = t.get("step", "unknown")
        ts = t.get("timestamp", 0)
        metrics = t.get("metrics", {})
        latency = metrics.get("latency_ms", 0)
        tokens = metrics.get("tokens", 0)

        icon = {"triage": "🔍", "search": "🔎", "apply_fix": "🔧", "cache_hit": "⚡"}.get(step, "📍")

        with st.expander(f"{icon} Step {i+1}: `{step}` — {latency:.0f}ms | {tokens} tokens | {_format_ts(str(ts))}"):
            col1, col2 = st.columns(2)
            with col1:
                st.markdown("**Input:**")
                st.json(t.get("input", {}))
            with col2:
                st.markdown("**Output:**")
                st.json(t.get("output", {}))


def page_settings():
    st.title("⚙️ Settings & Status")

    health, err = api_get("/health")
    if err:
        st.error(f"API Offline: {err}")
    else:
        st.success(f"✅ API Online — {API_URL}")

    cache_stats, _ = api_get("/cache/stats")
    if cache_stats:
        st.subheader("🗃️ Semantic Cache")
        st.metric("Cache Entries", cache_stats.get("total_entries", 0))
        st.metric("Similarity Threshold", cache_stats.get("threshold", 0))


def _format_ts(ts: str) -> str:
    try:
        import datetime
        return datetime.datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return ts or "—"


# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------

page = st.sidebar.selectbox(
    "Navigate",
    ["Dashboard", "Submit Log", "Approve Jobs", "All Jobs", "Trace Viewer", "Settings"],
    format_func=lambda p: {
        "Dashboard": "📊 Dashboard",
        "Submit Log": "📤 Submit Log",
        "Approve Jobs": "✅ Approve Jobs",
        "All Jobs": "📋 All Jobs",
        "Trace Viewer": "🔬 Trace Viewer",
        "Settings": "⚙️ Settings",
    }[p],
)

st.sidebar.divider()
st.sidebar.caption("OpsMate Enterprise v1.0")
st.sidebar.caption(f"API: `{API_URL}`")

if st.sidebar.button("🔄 Refresh"):
    st.rerun()

# Route pages
if page == "Dashboard":
    page_dashboard()
elif page == "Submit Log":
    page_submit()
elif page == "Approve Jobs":
    page_approve()
elif page == "All Jobs":
    page_jobs()
elif page == "Trace Viewer":
    page_traces()
elif page == "Settings":
    page_settings()
