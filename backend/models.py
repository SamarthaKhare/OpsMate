"""
backend/models.py — shared Pydantic schemas & domain enums
"""
from __future__ import annotations
from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field
import time


# ---------------------------------------------------------------------------
# Job Status Enum
# ---------------------------------------------------------------------------

class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    TRIAGE = "triage"
    SEARCH = "search"
    WAITING_FOR_HUMAN = "waiting_for_human"
    APPROVED = "approved"
    REJECTED = "rejected"
    APPLY_FIX = "apply_fix"
    DONE = "done"
    FAILED = "failed"


class Severity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


# ---------------------------------------------------------------------------
# API Request / Response schemas
# ---------------------------------------------------------------------------

class SubmitLogRequest(BaseModel):
    log: str = Field(..., min_length=1, max_length=10000)
    metadata: dict[str, Any] = Field(default_factory=dict)


class SubmitLogResponse(BaseModel):
    job_id: str


class StatusResponse(BaseModel):
    job_id: str
    status: JobStatus
    severity: Optional[str] = None
    updated_at: Optional[str] = None
    created_at: Optional[str] = None


class ResultResponse(BaseModel):
    job_id: str
    status: JobStatus
    result: Optional[str] = None
    triage_summary: Optional[str] = None
    retrieved_docs: Optional[list[dict]] = None
    trace_link: Optional[str] = None
    error: Optional[str] = None


class ApproveRequest(BaseModel):
    approve: bool
    comment: str = ""


class ApproveResponse(BaseModel):
    job_id: str
    status: str


class JobListResponse(BaseModel):
    jobs: list[dict]
    total: int
    page: int
    page_size: int


# ---------------------------------------------------------------------------
# Internal domain models
# ---------------------------------------------------------------------------

class Job(BaseModel):
    job_id: str
    status: JobStatus = JobStatus.PENDING
    log: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)
    result: Optional[str] = None
    triage_summary: Optional[str] = None
    severity: str = Severity.MEDIUM
    retrieved_docs: Optional[str] = None  # JSON string
    error: Optional[str] = None
    retry_count: int = 0
    created_at: str = Field(default_factory=lambda: str(time.time()))
    updated_at: str = Field(default_factory=lambda: str(time.time()))
    approve_comment: str = ""

    def to_redis(self) -> dict[str, str]:
        """Serialise all fields to string for Redis HSET."""
        import json
        d = self.model_dump()
        return {k: json.dumps(v) if isinstance(v, (dict, list)) else str(v) for k, v in d.items()}

    @classmethod
    def from_redis(cls, data: dict[bytes | str, bytes | str]) -> "Job":
        import json
        decoded: dict[str, Any] = {}
        for k, v in data.items():
            key = k.decode() if isinstance(k, bytes) else k
            val = v.decode() if isinstance(v, bytes) else v
            # Try JSON decode for complex types
            try:
                decoded[key] = json.loads(val)
            except (json.JSONDecodeError, TypeError):
                decoded[key] = val
        return cls(**decoded)


class TraceEntry(BaseModel):
    job_id: str
    step: str
    timestamp: float = Field(default_factory=time.time)
    input: dict[str, Any] = Field(default_factory=dict)
    output: dict[str, Any] = Field(default_factory=dict)
    metrics: dict[str, Any] = Field(default_factory=dict)


class RetrievedDoc(BaseModel):
    id: str
    score: float
    source: str
    text: str
