"""
backend/agent/state_machine.py — drives a job through the state machine
"""
from __future__ import annotations
from ..models import Job, JobStatus
from ..store import update_job
from ..logger import get_logger
from .nodes import node_triage, node_search, node_apply_fix

log = get_logger("state_machine")


def run(job: Job) -> Job:
    """
    Execute all runnable states for a job.
    Stops at WAITING_FOR_HUMAN (waits for /approve), DONE, FAILED, or REJECTED.
    Idempotent: re-calling with an approved job resumes from apply_fix.
    """
    log.info("State machine starting", job_id=job.job_id, status=job.status)

    while True:
        current = job.status

        if current == JobStatus.PENDING:
            job.status = JobStatus.RUNNING
            update_job(job)
            job = node_triage(job)

        elif current == JobStatus.RUNNING:
            # Shouldn't normally land here; triage sets to SEARCH or FAILED
            job = node_triage(job)

        elif current == JobStatus.TRIAGE:
            job = node_triage(job)

        elif current == JobStatus.SEARCH:
            job = node_search(job)

        elif current == JobStatus.WAITING_FOR_HUMAN:
            # Pause — worker will be re-triggered when /approve is called
            log.info("Waiting for human approval", job_id=job.job_id)
            break

        elif current == JobStatus.APPROVED:
            job.status = JobStatus.APPLY_FIX
            update_job(job)
            job = node_apply_fix(job)

        elif current == JobStatus.APPLY_FIX:
            job = node_apply_fix(job)

        elif current in (JobStatus.DONE, JobStatus.FAILED, JobStatus.REJECTED):
            log.info("Terminal state reached", job_id=job.job_id, status=current)
            break

        else:
            log.warning("Unknown state", job_id=job.job_id, status=current)
            break

        # Safety: if status didn't change, break to avoid infinite loop
        if job.status == current:
            log.warning("State did not advance — breaking", job_id=job.job_id, status=current)
            break

    return job
