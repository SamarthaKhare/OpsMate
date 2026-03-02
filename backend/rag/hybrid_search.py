"""
backend/rag/hybrid_search.py — merge vector + BM25 results using RRF
"""
from __future__ import annotations
import json
from pathlib import Path
from typing import Optional

from ..config import cfg
from ..logger import get_logger
from .vector_index import get_vector_index
from .bm25_index import get_bm25_index

log = get_logger("hybrid_search")

# RRF constant
_K = 60


def _rrf_score(rank: int) -> float:
    return 1.0 / (_K + rank + 1)


def hybrid_search(query: str, top_k: int = 8) -> list[dict]:
    """
    Combine vector and BM25 results using Reciprocal Rank Fusion.
    Returns deduplicated list of docs sorted by fused score.
    """
    # Load corpus for BM25 (lazy)
    corpus = _load_corpus()
    bm25_idx = get_bm25_index(corpus)
    vector_idx = get_vector_index()

    vec_results = vector_idx.search(query, top_k=cfg.TOP_K_VECTOR)
    bm25_results = bm25_idx.search(query, top_k=cfg.TOP_K_BM25)

    # Build RRF scores
    fused: dict[str, dict] = {}

    for rank, doc in enumerate(vec_results):
        doc_id = doc.get("id", doc.get("text", "")[:40])
        if doc_id not in fused:
            fused[doc_id] = {"doc": doc, "rrf": 0.0}
        fused[doc_id]["rrf"] += cfg.HYBRID_ALPHA * _rrf_score(rank)

    for rank, doc in enumerate(bm25_results):
        doc_id = doc.get("id", doc.get("text", "")[:40])
        if doc_id not in fused:
            fused[doc_id] = {"doc": doc, "rrf": 0.0}
        fused[doc_id]["rrf"] += (1 - cfg.HYBRID_ALPHA) * _rrf_score(rank)

    # Sort by RRF score
    sorted_docs = sorted(fused.values(), key=lambda x: x["rrf"], reverse=True)
    results = []
    for item in sorted_docs[:top_k]:
        doc = dict(item["doc"])
        doc["score"] = round(item["rrf"], 4)
        doc["retrieval_type"] = "hybrid"
        results.append(doc)

    log.info("Hybrid search complete", query_preview=query[:60], results=len(results))
    return results


# ---------------------------------------------------------------------------
# Corpus loader (lazy)
# ---------------------------------------------------------------------------
_corpus: Optional[list[dict]] = None


def _load_corpus() -> list[dict]:
    global _corpus
    if _corpus is not None:
        return _corpus

    path = cfg.CORPUS_PATH
    if not Path(path).exists():
        log.warning("Corpus not found — using empty corpus", path=str(path))
        _corpus = []
        return _corpus

    docs = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    docs.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    _corpus = docs
    log.info("Corpus loaded", total=len(docs))
    return _corpus


def reload_corpus() -> None:
    """Force corpus reload (call after ingestion)."""
    global _corpus
    _corpus = None
