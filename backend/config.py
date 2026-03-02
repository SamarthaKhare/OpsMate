"""
backend/config.py — centralised settings via pydantic-settings pattern
"""
from __future__ import annotations
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent


def _get(key: str, default: str = "") -> str:
    return os.environ.get(key, default)


def _get_int(key: str, default: int = 0) -> int:
    try:
        return int(os.environ.get(key, default))
    except (TypeError, ValueError):
        return default


def _get_float(key: str, default: float = 0.0) -> float:
    try:
        return float(os.environ.get(key, default))
    except (TypeError, ValueError):
        return default


def _get_bool(key: str, default: bool = False) -> bool:
    val = os.environ.get(key, str(default)).lower()
    return val in ("1", "true", "yes")


class Config:
    # LLM
    OPENAI_API_KEY: str = _get("OPENAI_API_KEY", "")
    OPENAI_MODEL_TRIAGE: str = _get("OPENAI_MODEL_TRIAGE", "gpt-3.5-turbo")
    OPENAI_MODEL_MAIN: str = _get("OPENAI_MODEL_MAIN", "gpt-4o-mini")

    # Redis
    REDIS_URL: str = _get("REDIS_URL", "redis://localhost:6379/0")

    # Worker
    WORKER_CONCURRENCY: int = _get_int("WORKER_CONCURRENCY", 2)
    MAX_RETRIES: int = _get_int("MAX_RETRIES", 3)
    JOB_TTL: int = _get_int("JOB_TTL_SECONDS", 86400)

    # RAG
    VECTOR_DIM: int = _get_int("VECTOR_DIM", 384)
    TOP_K_VECTOR: int = _get_int("TOP_K_VECTOR", 5)
    TOP_K_BM25: int = _get_int("TOP_K_BM25", 5)
    HYBRID_ALPHA: float = _get_float("HYBRID_ALPHA", 0.6)

    # Semantic Cache
    CACHE_SIMILARITY_THRESHOLD: float = _get_float("CACHE_SIMILARITY_THRESHOLD", 0.95)
    CACHE_TTL: int = _get_int("CACHE_TTL_SECONDS", 3600)

    # API
    API_HOST: str = _get("API_HOST", "0.0.0.0")
    API_PORT: int = _get_int("API_PORT", 8000)

    # Paths
    CORPUS_PATH: Path = BASE_DIR / _get("CORPUS_PATH", "data/backend_corpus.jsonl")
    FAISS_INDEX_PATH: Path = BASE_DIR / _get("FAISS_INDEX_PATH", "data/faiss_index")
    FAISS_META_PATH: Path = BASE_DIR / _get("FAISS_META_PATH", "data/faiss_meta.json")
    GOLDEN_DATASET_PATH: Path = BASE_DIR / _get("GOLDEN_DATASET_PATH", "eval/golden_dataset.jsonl")
    TRACES_DIR: Path = BASE_DIR / _get("TRACES_DIR", "data/traces")

    # Misc
    AUTO_APPROVE_LOW_SEVERITY: bool = _get_bool("AUTO_APPROVE_LOW_SEVERITY", False)


cfg = Config()
