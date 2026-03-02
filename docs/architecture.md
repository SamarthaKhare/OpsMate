# OpsMate Enterprise — Architecture

## System Overview

```
┌─────────────────────────────────────────────────────────────────────────┐
│                        OpsMate Enterprise                               │
│                   Autonomous SRE Agent Platform                         │
└─────────────────────────────────────────────────────────────────────────┘

┌──────────────┐     POST /submit-log      ┌─────────────────────────────┐
│              │ ─────────────────────────▶│                             │
│   SRE Team   │     GET /status/{id}      │      FastAPI Backend        │
│   (Client)   │ ◀─────────────────────────│       (port 8000)           │
│              │     GET /result/{id}      │                             │
└──────────────┘     POST /approve/{id}    └──────────┬──────────────────┘
                                                      │
                    ┌─────────────────────────────────▼──────────────────┐
                    │                    Redis                            │
                    │   ┌──────────┐  ┌──────────┐  ┌─────────────────┐ │
                    │   │  Queue   │  │  Job     │  │  Trace Store    │ │
                    │   │ (LPUSH/  │  │  Hashes  │  │  (Lists)        │ │
                    │   │  BRPOP)  │  │  job:*   │  │  trace:*        │ │
                    │   └──────────┘  └──────────┘  └─────────────────┘ │
                    │   ┌─────────────────────────────────────────────── │
                    │   │  Semantic Cache  cache:_index, cache:*         │ │
                    └───┴────────────────────────────────────────────────┘
                              │                         ▲
                    ┌─────────▼────────────┐            │
                    │    Worker Process     │            │
                    │    (BRPOP consumer)   │            │
                    │  ┌─────────────────┐ │            │
                    │  │  State Machine  │ │            │
                    │  │                 │ │            │
                    │  │  PENDING        │ │            │
                    │  │     ↓           │ │            │
                    │  │  TRIAGE ────────┼─┼────────────┘ emit traces
                    │  │     ↓           │ │
                    │  │  SEARCH         │ │
                    │  │     ↓           │ │
                    │  │  WAITING_FOR_   │ │
                    │  │  HUMAN  ◀──────┐│ │
                    │  │     ↓          ││ │
                    │  │  APPROVED ─────┘│ │
                    │  │     ↓           │ │
                    │  │  APPLY_FIX      │ │
                    │  │     ↓           │ │
                    │  │  DONE           │ │
                    │  └────────┬────────┘ │
                    └───────────┼──────────┘
                                │
            ┌───────────────────┴────────────────────┐
            │                                        │
    ┌───────▼────────┐                    ┌─────────▼──────────┐
    │   RAG Layer    │                    │   LLM Client       │
    │                │                    │                    │
    │ ┌────────────┐ │                    │  Triage:           │
    │ │Vector Index│ │                    │    GPT-3.5-turbo   │
    │ │  (FAISS)   │ │                    │  Apply Fix:        │
    │ └────────────┘ │                    │    GPT-4o-mini     │
    │ ┌────────────┐ │                    │                    │
    │ │  BM25 Idx  │ │                    │  (Mock fallback    │
    │ │ (rank-bm25)│ │                    │   if no API key)   │
    │ └────────────┘ │                    └────────────────────┘
    │ ┌────────────┐ │
    │ │  Hybrid    │ │
    │ │  Search    │ │
    │ │  (RRF)     │ │
    │ └────────────┘ │
    └────────────────┘

    ┌─────────────────────────────────────────────────────┐
    │              Streamlit UI (port 8501)                │
    │                                                     │
    │   Dashboard | Submit | Approve | Jobs | Traces      │
    └─────────────────────────────────────────────────────┘
```

## Component Details

### API Layer (`backend/main.py`)
FastAPI application exposing 6 REST endpoints. Validates input, creates job records
in Redis, and pushes job IDs to the queue. Returns `job_id` in < 200ms.

### Worker (`backend/worker.py`)
Redis BRPOP consumer. Runs the state machine for each job. Supports:
- Retry with exponential backoff
- Dead Letter Queue (DLQ) after max retries
- Graceful shutdown on SIGTERM
- Idempotent re-processing

### State Machine (`backend/agent/state_machine.py`)
Job lifecycle: `PENDING → TRIAGE → SEARCH → WAITING_FOR_HUMAN → APPROVED → APPLY_FIX → DONE`

Each node is modular (`backend/agent/nodes.py`):
- **triage**: Safety check + LLM severity classification
- **search**: Hybrid retrieval (FAISS + BM25 via RRF)
- **apply_fix**: Semantic cache check → LLM fix generation → result store

### RAG Layer
| Component | Technology | File |
|---|---|---|
| Vector Index | FAISS (cosine similarity) | `backend/rag/vector_index.py` |
| Lexical Index | rank-bm25 (BM25Okapi) | `backend/rag/bm25_index.py` |
| Hybrid Merge | RRF (Reciprocal Rank Fusion) | `backend/rag/hybrid_search.py` |

### Semantic Cache (`backend/cache/semantic_cache.py`)
- Embeds query → ANN lookup in Redis-backed index
- Threshold-based hit detection (default: cosine ≥ 0.95)
- TTL + LRU eviction
- Reduces LLM calls by ≥30% on typical workload

### Tracing (`backend/tracing/tracer.py`)
Per-step structured traces stored in Redis lists (`trace:{job_id}`).
Each entry: `{step, timestamp, input, output, metrics: {latency_ms, tokens}}`.
Viewable in Streamlit Trace Viewer.

### PII Scrubber (`backend/scrubber.py`)
Regex-based scrubber removes: IPs, emails, passwords, API keys, credit cards, SSNs, phone numbers.
Applied before any data is sent to external LLMs.

## Data Flow (Normal Path)

```
Client POST /submit-log
    → Redis LPUSH job_id
    → Worker BRPOP job_id
    → node_triage: scrub + LLM classify → severity, summary
    → node_search: hybrid_search → top-8 docs
    → status = waiting_for_human
    → Human reviews in UI, clicks Approve
    → POST /approve/{job_id}
    → Redis LPUSH job_id (requeue)
    → Worker BRPOP job_id (resumed)
    → node_apply_fix:
        check semantic_cache → HIT: return cached
        MISS: LLM generate fix → cache_store → result
    → status = done
Client GET /result/{job_id} → fix text
```

## Key Design Decisions

1. **Async by default**: API never blocks on LLM calls. Job queue decouples submission from processing.
2. **Multi-model policy**: Cheap model (GPT-3.5) for triage, capable model (GPT-4o-mini) only for fix generation.
3. **Hybrid retrieval**: RRF combines semantic (vector) and lexical (BM25) — better than either alone.
4. **Semantic cache**: Embedding-based similarity prevents redundant LLM calls for similar incidents.
5. **Human-in-the-loop**: Every job pauses at `waiting_for_human` by default (configurable).
6. **Graceful degradation**: Mock LLM fallback works with zero API keys for dev/demo.
