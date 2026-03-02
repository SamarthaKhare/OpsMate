"""
backend/agent/nodes.py — modular state machine node implementations
Each node takes a Job, mutates it, and returns the updated Job.
"""
from __future__ import annotations
import json
import time
from typing import Callable

from ..models import Job, JobStatus, Severity
from ..store import update_job
from ..scrubber import scrub
from ..llm_client import get_llm_client
from ..rag.hybrid_search import hybrid_search
from ..cache.semantic_cache import lookup as cache_lookup, store as cache_store
from ..tracing.tracer import StepTimer, trace
from ..logger import get_logger
from ..config import cfg

log = get_logger("nodes")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SENSITIVE_PATTERNS = ["rm -rf", "drop table", "format c:", "sudo rm", "__import__"]


def _is_sensitive(text: str) -> bool:
    lower = text.lower()
    return any(p in lower for p in _SENSITIVE_PATTERNS)


# ---------------------------------------------------------------------------
# Node: triage
# ---------------------------------------------------------------------------

def node_triage(job: Job) -> Job:
    """
    Quick safety check + severity estimation.
    Sets job.severity, job.triage_summary.
    """
    with StepTimer(job.job_id, "triage") as timer:
        timer.input_data = {"log_preview": job.log[:200]}

        # Safety check
        if _is_sensitive(job.log):
            job.status = JobStatus.FAILED
            job.error = "Log contains potentially dangerous commands — rejected by safety filter."
            update_job(job)
            trace(job.job_id, "triage_safety_block", input_data={"reason": job.error})
            log.warning("Job blocked by safety filter", job_id=job.job_id)
            return job

        # Scrub PII before sending to LLM
        clean_log = scrub(job.log)
        llm = get_llm_client()
        resp = llm.triage(clean_log)

        # Parse response
        try:
            parsed = json.loads(resp.content)
            severity = parsed.get("severity", "medium")
            summary = parsed.get("summary", "Unknown issue")
        except (json.JSONDecodeError, AttributeError):
            severity = "medium"
            summary = resp.content[:200] if resp.content else "Triage failed"

        job.severity = severity
        job.triage_summary = summary
        job.status = JobStatus.SEARCH
        update_job(job)

        timer.output_data = {"severity": severity, "summary": summary}
        timer.tokens = resp.total_tokens

    log.info("Triage complete", job_id=job.job_id, severity=severity)
    return job


# ---------------------------------------------------------------------------
# Node: search
# ---------------------------------------------------------------------------

def node_search(job: Job) -> Job:
    """Run hybrid retrieval; sets job.retrieved_docs."""
    with StepTimer(job.job_id, "search") as timer:
        timer.input_data = {"query": job.log[:200]}

        docs = hybrid_search(job.log, top_k=8)
        job.retrieved_docs = json.dumps(docs)

        # Decide if we need human approval
        needs_human = True  # default: always ask
        if cfg.AUTO_APPROVE_LOW_SEVERITY and job.severity == Severity.LOW:
            needs_human = False

        if needs_human:
            job.status = JobStatus.WAITING_FOR_HUMAN
        else:
            job.status = JobStatus.APPROVED  # auto-approve

        update_job(job)
        timer.output_data = {"docs_count": len(docs), "needs_human": needs_human}

    log.info("Search complete", job_id=job.job_id, docs=len(docs), needs_human=needs_human)
    return job


# ---------------------------------------------------------------------------
# Node: apply_fix
# ---------------------------------------------------------------------------

def node_apply_fix(job: Job) -> Job:
    """Build prompt from retrieved docs + call LLM to produce fix."""
    with StepTimer(job.job_id, "apply_fix") as timer:
        docs: list[dict] = []
        if job.retrieved_docs:
            try:
                docs = json.loads(job.retrieved_docs)
            except json.JSONDecodeError:
                pass

        # Check semantic cache first
        cache_key = scrub(job.log)
        cached = cache_lookup(cache_key)

        if cached:
            result = cached
            timer.output_data = {"source": "cache", "result_length": len(result)}
            trace(job.job_id, "cache_hit", output_data={"answer_preview": result[:100]})
        else:
            llm = get_llm_client()
            resp = llm.apply_fix(job.log, docs, approved_comment=job.approve_comment)
            result = resp.content
            timer.tokens = resp.total_tokens
            timer.output_data = {
                "source": "llm",
                "result_length": len(result),
                "latency_ms": round(resp.latency_ms, 2),
            }
            # Store in cache
            cache_store(cache_key, result)

        job.result = result
        job.status = JobStatus.DONE
        update_job(job)

    log.info("apply_fix complete", job_id=job.job_id)
    return job
