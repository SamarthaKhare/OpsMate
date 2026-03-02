"""
backend/main.py — FastAPI application
"""
from __future__ import annotations
import time
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import cfg
from .logger import get_logger
from .models import (
    SubmitLogRequest,
    SubmitLogResponse,
    StatusResponse,
    ResultResponse,
    ApproveRequest,
    ApproveResponse,
    JobListResponse,
    JobStatus,
)
from .store import (
    create_job,
    get_job,
    update_job,
    list_jobs,
    requeue_job,
    get_traces,
)
from .cache.semantic_cache import cache_stats

log = get_logger("api")


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("OpsMate API starting up", host=cfg.API_HOST, port=cfg.API_PORT)
    yield
    log.info("OpsMate API shutting down")


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(
    title="OpsMate Enterprise",
    description="Autonomous SRE Agent — async log triage with human-in-the-loop approval.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
async def health():
    return {"status": "ok", "timestamp": time.time()}


@app.post("/submit-log", response_model=SubmitLogResponse, status_code=202)
async def submit_log(request: SubmitLogRequest):
    """
    Submit a server log for async triage.
    Returns a job_id immediately; process runs in background worker.
    """
    job = create_job(log=request.log, metadata=request.metadata)
    log.info("Job submitted", job_id=job.job_id)
    return SubmitLogResponse(job_id=job.job_id)


@app.get("/status/{job_id}", response_model=StatusResponse)
async def get_status(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
    return StatusResponse(
        job_id=job.job_id,
        status=job.status,
        severity=job.severity,
        updated_at=job.updated_at,
        created_at=job.created_at,
    )


@app.get("/result/{job_id}", response_model=ResultResponse)
async def get_result(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

    import json
    docs = None
    if job.retrieved_docs:
        try:
            docs = json.loads(job.retrieved_docs)
        except Exception:
            pass

    return ResultResponse(
        job_id=job.job_id,
        status=job.status,
        result=job.result,
        triage_summary=job.triage_summary,
        retrieved_docs=docs,
        trace_link=f"/traces/{job_id}",
        error=job.error,
    )


@app.post("/approve/{job_id}", response_model=ApproveResponse)
async def approve_job(job_id: str, request: ApproveRequest):
    """
    Approve or reject a job waiting for human review.
    Approved jobs are re-queued to continue processing.
    """
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

    if job.status != JobStatus.WAITING_FOR_HUMAN:
        raise HTTPException(
            status_code=400,
            detail=f"Job {job_id} is not waiting for approval (status: {job.status})"
        )

    if request.approve:
        job.status = JobStatus.APPROVED
        job.approve_comment = request.comment
        update_job(job)
        requeue_job(job_id)
        log.info("Job approved and requeued", job_id=job_id, comment=request.comment)
        return ApproveResponse(job_id=job_id, status="approved")
    else:
        job.status = JobStatus.REJECTED
        job.approve_comment = request.comment
        job.error = f"Rejected by human operator. Comment: {request.comment}"
        update_job(job)
        log.info("Job rejected", job_id=job_id, comment=request.comment)
        return ApproveResponse(job_id=job_id, status="rejected")


@app.get("/jobs", response_model=JobListResponse)
async def list_all_jobs(
    status: Optional[str] = Query(None, description="Filter by status"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    jobs = list_jobs(status=status, page=page, page_size=page_size)
    return JobListResponse(jobs=jobs, total=len(jobs), page=page, page_size=page_size)


@app.get("/traces/{job_id}")
async def get_job_traces(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
    traces = get_traces(job_id)
    return {"job_id": job_id, "traces": traces, "count": len(traces)}


@app.get("/cache/stats")
async def get_cache_stats():
    return cache_stats()


@app.get("/metrics")
async def get_metrics():
    """Simple operational metrics."""
    all_jobs = list_jobs()
    statuses: dict[str, int] = {}
    for j in all_jobs:
        s = j.get("status", "unknown")
        statuses[s] = statuses.get(s, 0) + 1
    return {
        "jobs_by_status": statuses,
        "total_jobs": len(all_jobs),
        "cache": cache_stats(),
        "timestamp": time.time(),
    }
