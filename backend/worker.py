"""
backend/worker.py — event loop that consumes jobs from Redis queue
Run: python -m backend.worker
"""
from __future__ import annotations
import signal
import sys
import time
import traceback

from .config import cfg
from .logger import get_logger
from .models import JobStatus
from .store import get_redis, get_job, update_job, push_to_dlq, QUEUE_KEY, DLQ_KEY
from .agent.state_machine import run as run_state_machine

log = get_logger("worker")

_running = True


def _handle_signal(signum, frame):
    global _running
    log.info("Signal received — shutting down worker", signal=signum)
    _running = False


def process_job(job_id: str) -> None:
    log.info("Processing job", job_id=job_id)

    job = get_job(job_id)
    if job is None:
        log.warning("Job not found — skipping", job_id=job_id)
        return

    # Skip terminal states
    if job.status in (JobStatus.DONE, JobStatus.REJECTED, JobStatus.FAILED):
        log.info("Job already in terminal state", job_id=job_id, status=job.status)
        return

    try:
        run_state_machine(job)
    except Exception as exc:
        tb = traceback.format_exc()
        log.error("Job processing error", job_id=job_id, error=str(exc), traceback=tb)

        job = get_job(job_id)
        if job:
            job.retry_count = int(job.retry_count or 0) + 1
            job.error = str(exc)[:500]
            if job.retry_count >= cfg.MAX_RETRIES:
                job.status = JobStatus.FAILED
                update_job(job)
                push_to_dlq(job_id)
                log.error("Job moved to DLQ", job_id=job_id, retries=job.retry_count)
            else:
                # Exponential backoff: re-queue after delay
                backoff = 2 ** job.retry_count
                log.info("Scheduling retry", job_id=job_id, retry=job.retry_count, backoff_s=backoff)
                update_job(job)
                time.sleep(backoff)
                r = get_redis()
                r.lpush(QUEUE_KEY.encode() if isinstance(QUEUE_KEY, str) else QUEUE_KEY, job_id.encode())


def run_worker(worker_id: int = 0) -> None:
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    r = get_redis()
    log.info("Worker started", worker_id=worker_id, queue=QUEUE_KEY)

    while _running:
        try:
            # BRPOP blocks up to 2s waiting for a job
            item = r.brpop([QUEUE_KEY.encode()], timeout=2)
            if item is None:
                continue
            _, job_id_bytes = item
            job_id = job_id_bytes.decode() if isinstance(job_id_bytes, bytes) else job_id_bytes
            process_job(job_id)
        except Exception as e:
            log.error("Worker loop error", error=str(e))
            time.sleep(1)

    log.info("Worker stopped gracefully", worker_id=worker_id)


if __name__ == "__main__":
    worker_id = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    run_worker(worker_id=worker_id)
