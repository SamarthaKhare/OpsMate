#!/usr/bin/env python3
"""
scripts/ingest.py — Build FAISS + BM25 indices from corpus JSONL.
Run from project root: python -m scripts.ingest
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.config import cfg
from backend.rag.vector_index import VectorIndex
from backend.rag.bm25_index import BM25Index
from backend.rag.hybrid_search import reload_corpus
from backend.logger import get_logger

log = get_logger("ingest")


def load_corpus(path: Path) -> list[dict]:
    docs = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                docs.append(json.loads(line))
    return docs


def main():
    corpus_path = cfg.CORPUS_PATH
    if not corpus_path.exists():
        log.error("Corpus file not found", path=str(corpus_path))
        sys.exit(1)

    log.info("Loading corpus", path=str(corpus_path))
    docs = load_corpus(corpus_path)
    log.info("Corpus loaded", total=len(docs))

    # ------------------------------------
    # Build vector index
    # ------------------------------------
    log.info("Building vector index…")
    vector_idx = VectorIndex()
    vector_idx.build(docs)

    index_path = cfg.FAISS_INDEX_PATH
    meta_path = cfg.FAISS_META_PATH
    Path(index_path).parent.mkdir(parents=True, exist_ok=True)

    vector_idx.save(index_path, meta_path)
    log.info("Vector index saved", path=str(index_path))

    # ------------------------------------
    # Verify BM25 loads on demand
    # ------------------------------------
    log.info("Verifying BM25 index…")
    bm25_idx = BM25Index()
    bm25_idx.build(docs)
    test_results = bm25_idx.search("disk full", top_k=3)
    log.info("BM25 test search", query="disk full", top_results=[r["id"] for r in test_results])

    # ------------------------------------
    # Verify vector search
    # ------------------------------------
    test_vec = vector_idx.search("out of memory oom kill", top_k=3)
    log.info("Vector test search", query="oom kill", top_results=[r["id"] for r in test_vec])

    # Invalidate corpus cache
    reload_corpus()

    log.info("✅ Ingestion complete!")
    print(f"\n✅ Index built from {len(docs)} documents.")
    print(f"   FAISS index: {index_path}")
    print(f"   Metadata:    {meta_path}")


if __name__ == "__main__":
    main()
