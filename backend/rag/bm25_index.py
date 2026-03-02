"""
backend/rag/bm25_index.py — BM25 lexical retrieval using rank-bm25
"""
from __future__ import annotations
import re
from typing import Optional

from ..logger import get_logger

log = get_logger("bm25_index")

try:
    from rank_bm25 import BM25Okapi
    _bm25_available = True
except ImportError:
    _bm25_available = False
    log.warning("rank-bm25 not installed — BM25 search disabled")


def _tokenise(text: str) -> list[str]:
    """Simple whitespace + punctuation tokeniser."""
    text = text.lower()
    tokens = re.findall(r"\b[a-z0-9_\-]+\b", text)
    return tokens


class BM25Index:
    def __init__(self):
        self._bm25: Optional[object] = None
        self._docs: list[dict] = []

    def build(self, docs: list[dict]) -> None:
        if not docs or not _bm25_available:
            self._docs = docs
            return
        self._docs = docs
        corpus = [_tokenise(d["text"]) for d in docs]
        self._bm25 = BM25Okapi(corpus)
        log.info("BM25 index built", total=len(docs))

    def search(self, query: str, top_k: int = 5) -> list[dict]:
        if not self._docs:
            return []

        if not _bm25_available or self._bm25 is None:
            # Keyword fallback
            q_tokens = set(_tokenise(query))
            scored = []
            for doc in self._docs:
                doc_tokens = set(_tokenise(doc.get("text", "")))
                score = len(q_tokens & doc_tokens) / (len(q_tokens) + 1)
                scored.append((score, doc))
            scored.sort(key=lambda x: x[0], reverse=True)
            results = []
            for score, doc in scored[:top_k]:
                d = dict(doc)
                d["score"] = float(score)
                results.append(d)
            return results

        q_tokens = _tokenise(query)
        scores = self._bm25.get_scores(q_tokens)
        top_indices = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:top_k]
        results = []
        for idx in top_indices:
            doc = dict(self._docs[idx])
            doc["score"] = float(scores[idx])
            results.append(doc)
        return results


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------
_bm25_idx: Optional[BM25Index] = None
_docs_cache: list[dict] = []


def get_bm25_index(docs: Optional[list[dict]] = None) -> BM25Index:
    global _bm25_idx, _docs_cache
    if _bm25_idx is None or (docs is not None and docs is not _docs_cache):
        _bm25_idx = BM25Index()
        if docs:
            _bm25_idx.build(docs)
            _docs_cache = docs
    return _bm25_idx
