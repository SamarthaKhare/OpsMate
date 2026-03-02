"""
backend/tracing/tracer.py — emit structured trace entries per agent step
"""
from __future__ import annotations
import time
from typing import Any

from ..models import TraceEntry
from ..store import append_trace
from ..logger import get_logger

log = get_logger("tracer")


def trace(
    job_id: str,
    step: str,
    input_data: dict[str, Any] | None = None,
    output_data: dict[str, Any] | None = None,
    latency_ms: float = 0.0,
    tokens: int = 0,
    extra: dict[str, Any] | None = None,
) -> None:
    """Emit a trace entry for a pipeline step."""
    metrics: dict[str, Any] = {"latency_ms": round(latency_ms, 2), "tokens": tokens}
    if extra:
        metrics.update(extra)

    entry = TraceEntry(
        job_id=job_id,
        step=step,
        timestamp=time.time(),
        input=input_data or {},
        output=output_data or {},
        metrics=metrics,
    )
    try:
        append_trace(entry)
    except Exception as e:
        log.warning("Failed to append trace", error=str(e), job_id=job_id, step=step)


class StepTimer:
    """Context manager that measures elapsed time and auto-emits a trace."""

    def __init__(self, job_id: str, step: str):
        self.job_id = job_id
        self.step = step
        self._t0 = 0.0
        self.input_data: dict = {}
        self.output_data: dict = {}
        self.tokens: int = 0

    def __enter__(self) -> "StepTimer":
        self._t0 = time.time()
        return self

    def __exit__(self, *_):
        elapsed = (time.time() - self._t0) * 1000
        trace(
            job_id=self.job_id,
            step=self.step,
            input_data=self.input_data,
            output_data=self.output_data,
            latency_ms=elapsed,
            tokens=self.tokens,
        )
