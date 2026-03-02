"""
backend/store.py — Redis connection + job CRUD helpers
"""
from __future__ import annotations
import json
import time
import uuid
from typing import Optional

import redis

from .config import cfg
from .models import Job, JobStatus, TraceEntry

# ---------------------------------------------------------------------------
# Connection pool
# ---------------------------------------------------------------------------

_pool: Optional[redis.ConnectionPool] = None


def get_redis() -> redis.Redis:
    global _pool
    if _pool is None:
        _pool = redis.ConnectionPool.from_url(cfg.REDIS_URL, decode_responses=False)
    return redis.Redis(connection_pool=_pool)


# ---------------------------------------------------------------------------
# Job helpers
# ---------------------------------------------------------------------------

JOB_KEY = "job:{}"
QUEUE_KEY = "jobs"
DLQ_KEY = "dlq"
TRACE_KEY = "trace:{}"


def create_job(log: str, metadata: dict) -> Job:
    r = get_redis()
    job_id = str(uuid.uuid4())
    job = Job(job_id=job_id, log=log, metadata=metadata, status=JobStatus.PENDING)
    _save_job(r, job)
    # Push to queue
    r.lpush(QUEUE_KEY, job_id.encode())
    return job


def get_job(job_id: str) -> Optional[Job]:
    r = get_redis()
    data = r.hgetall(JOB_KEY.format(job_id))
    if not data:
        return None
    return Job.from_redis(data)


def update_job(job: Job) -> None:
    r = get_redis()
    job.updated_at = str(time.time())
    _save_job(r, job)


def _save_job(r: redis.Redis, job: Job) -> None:
    key = JOB_KEY.format(job.job_id)
    r.hset(key, mapping=job.to_redis())
    r.expire(key, cfg.JOB_TTL)


def list_jobs(status: Optional[str] = None, page: int = 1, page_size: int = 20) -> list[dict]:
    r = get_redis()
    pattern = "job:*"
    jobs = []
    cursor = 0
    while True:
        cursor, keys = r.scan(cursor, match=pattern, count=100)
        for key in keys:
            data = r.hgetall(key)
            if not data:
                continue
            try:
                job = Job.from_redis(data)
                if status is None or job.status == status:
                    jobs.append(job.model_dump())
            except Exception:
                pass
        if cursor == 0:
            break

    # Sort by created_at desc
    jobs.sort(key=lambda x: float(x.get("created_at", 0)), reverse=True)
    start = (page - 1) * page_size
    return jobs[start: start + page_size]


def push_to_dlq(job_id: str) -> None:
    r = get_redis()
    r.lpush(DLQ_KEY, job_id.encode())


def requeue_job(job_id: str) -> None:
    r = get_redis()
    r.lpush(QUEUE_KEY, job_id.encode())


# ---------------------------------------------------------------------------
# Trace helpers
# ---------------------------------------------------------------------------

def append_trace(entry: TraceEntry) -> None:
    r = get_redis()
    key = TRACE_KEY.format(entry.job_id)
    r.rpush(key, entry.model_dump_json().encode())
    r.expire(key, cfg.JOB_TTL)


def get_traces(job_id: str) -> list[dict]:
    r = get_redis()
    key = TRACE_KEY.format(job_id)
    raw_list = r.lrange(key, 0, -1)
    result = []
    for item in raw_list:
        try:
            result.append(json.loads(item.decode() if isinstance(item, bytes) else item))
        except Exception:
            pass
    return result
