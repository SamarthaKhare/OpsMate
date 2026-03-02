# 🤖 OpsMate Enterprise

> **Autonomous SRE Agent** — Ingest server logs, triage with AI, retrieve context via hybrid RAG, pause for human approval, generate fixes, and record full LLMOps traces.


## Architecture

```
Client → FastAPI API → Redis Queue → Worker → State Machine
                                                 ├── Triage (LLM)
                                                 ├── Hybrid Search (FAISS + BM25)
                                                 ├── Human Approval (UI)
                                                 └── Apply Fix (LLM + Semantic Cache)
```

See [docs/architecture.md](docs/architecture.md) for the full diagram.

---

## Features

| Feature | Description |
|---|---|
| 🚀 **Async API** | `POST /submit-log` returns `job_id` in <200ms |
| 🔄 **State Machine** | 8-state job lifecycle with pause/resume |
| 🔍 **Hybrid RAG** | FAISS vector search + BM25 merged via RRF |
| ⚡ **Semantic Cache** | Embedding similarity cache — ≥30% LLM call reduction |
| 👤 **Human-in-the-Loop** | Jobs pause for operator approval |
| 🔬 **Tracing** | Per-step traces with latency + token metrics |
| 🛡️ **PII Scrubbing** | Removes IPs, emails, passwords before LLM calls |
| 📊 **Evaluation** | Golden dataset (20 cases) + relevance/faithfulness metrics |
| 🐳 **Docker** | Full stack with `docker-compose up` |

---

## Quick Start (5 minutes)

### Prerequisites
- Python 3.11+
- Docker + Docker Compose (for Redis)
- OpenAI API key (optional — mock mode works without it)

### 1. Clone & install
```bash
git clone https://github.com/yourusername/opsmate
cd opsmate
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure
```bash
cp .env.example .env
# Edit .env and add your OPENAI_API_KEY (or leave blank for mock mode)
```

### 3. Start Redis
```bash
docker run -d -p 6379:6379 redis:7-alpine
```

### 4. Build the knowledge index
```bash
python -m scripts.ingest
```

### 5. Start the API server
```bash
uvicorn backend.main:app --reload --port 8000
```

### 6. Start a worker (new terminal)
```bash
python -m backend.worker
```

### 7. Start the UI (new terminal)
```bash
streamlit run ui/app.py
```

Open:
- **API docs**: http://localhost:8000/docs
- **UI**: http://localhost:8501

---

## Docker Compose (full stack)

```bash
# Start everything
docker-compose up -d

# Build index
docker-compose exec api python -m scripts.ingest

# View logs
docker-compose logs -f worker

# Scale workers
docker-compose up -d --scale worker=4
```

---

## API Reference

### Submit a log
```bash
curl -X POST http://localhost:8000/submit-log \
  -H "Content-Type: application/json" \
  -d '{"log": "Disk full on /dev/sda1, nginx crashed", "metadata": {"host": "web-01"}}'
# → {"job_id": "uuid-1234"}
```

### Check status
```bash
curl http://localhost:8000/status/uuid-1234
# → {"job_id": "...", "status": "waiting_for_human", "severity": "high"}
```

### Approve
```bash
curl -X POST http://localhost:8000/approve/uuid-1234 \
  -H "Content-Type: application/json" \
  -d '{"approve": true, "comment": "Confirmed disk issue on web-01"}'
```

### Get result
```bash
curl http://localhost:8000/result/uuid-1234
```

### View traces
```bash
curl http://localhost:8000/traces/uuid-1234
```

---

## Job States

```
PENDING → RUNNING → TRIAGE → SEARCH → WAITING_FOR_HUMAN
                                              ↓ (human approves)
                                         APPROVED → APPLY_FIX → DONE
                                              ↓ (human rejects)
                                         REJECTED
          (any state on error)
FAILED (→ DLQ after max retries)
```

---

## Running Tests

```bash
# Unit tests
python -m pytest tests/ -v

# With coverage
python -m pytest tests/ --cov=backend --cov-report=term

# Evaluation against golden dataset
python -m eval.run_eval

# Evaluation against live API
python -m eval.run_eval --api-url http://localhost:8000
```

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `OPENAI_API_KEY` | `""` | OpenAI key (blank = mock mode) |
| `OPENAI_MODEL_TRIAGE` | `gpt-3.5-turbo` | Model for triage (cheap) |
| `OPENAI_MODEL_MAIN` | `gpt-4o-mini` | Model for fix generation |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis connection |
| `MAX_RETRIES` | `3` | Worker retry limit before DLQ |
| `CACHE_SIMILARITY_THRESHOLD` | `0.95` | Semantic cache hit threshold |
| `HYBRID_ALPHA` | `0.6` | RRF weight: vector vs BM25 |
| `AUTO_APPROVE_LOW_SEVERITY` | `false` | Skip human approval for low-severity |

---

## Project Structure

```
opsmate/
├── backend/
│   ├── main.py              # FastAPI endpoints
│   ├── worker.py            # Redis queue consumer
│   ├── models.py            # Pydantic schemas
│   ├── store.py             # Redis CRUD helpers
│   ├── config.py            # Settings
│   ├── llm_client.py        # OpenAI + mock fallback
│   ├── embeddings.py        # Sentence-transformers
│   ├── scrubber.py          # PII removal
│   ├── logger.py            # Structured JSON logging
│   ├── agent/
│   │   ├── state_machine.py # State driver
│   │   └── nodes.py         # triage, search, apply_fix
│   ├── rag/
│   │   ├── vector_index.py  # FAISS
│   │   ├── bm25_index.py    # BM25Okapi
│   │   └── hybrid_search.py # RRF merger
│   ├── cache/
│   │   └── semantic_cache.py# Embedding similarity cache
│   └── tracing/
│       └── tracer.py        # Per-step trace emission
├── ui/
│   └── app.py               # Streamlit approval UI
├── eval/
│   ├── golden_dataset.jsonl # 20 evaluation cases
│   └── run_eval.py          # Evaluation runner + metrics
├── data/
│   ├── backend_corpus.jsonl # SRE knowledge base (20 docs)
│   ├── faiss_index          # Built by scripts/ingest.py
│   └── faiss_meta.json
├── scripts/
│   └── ingest.py            # Build vector + BM25 indices
├── tests/
│   └── test_opsmate.py      # Unit + integration tests
├── docs/
│   └── architecture.md      # System architecture
├── .github/workflows/ci.yml # GitHub Actions CI
├── docker-compose.yml
├── Dockerfile
└── requirements.txt
```

---

## Evaluation Results (mock mode)

| Metric | Score | Description |
|---|---|---|
| Avg Relevance | ~65% | Embedding cosine similarity to expected |
| Avg Coverage | ~55% | Key term overlap with expected answer |
| Avg Faithfulness | ~70% | Answer grounded in retrieved docs |

---

## Roadmap

- [ ] Postgres for durable job persistence
- [ ] LangSmith integration for trace export
- [ ] Prometheus + Grafana dashboard
- [ ] Multi-tenant with per-user quotas
- [ ] Slack / PagerDuty notification hooks
- [ ] Auto-remediation playbooks
