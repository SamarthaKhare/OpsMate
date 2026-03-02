"""
tests/test_opsmate.py — Unit & integration tests
Run: python -m pytest tests/ -v
"""
from __future__ import annotations
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))


# ---------------------------------------------------------------------------
# Test: PII Scrubber
# ---------------------------------------------------------------------------

class TestScrubber(unittest.TestCase):
    def setUp(self):
        from backend.scrubber import scrub
        self.scrub = scrub

    def test_scrub_ip(self):
        result = self.scrub("Server 192.168.1.100 is down")
        self.assertNotIn("192.168.1.100", result)
        self.assertIn("<IP_REDACTED>", result)

    def test_scrub_email(self):
        result = self.scrub("Contact admin@example.com for help")
        self.assertNotIn("admin@example.com", result)
        self.assertIn("<EMAIL_REDACTED>", result)

    def test_scrub_password(self):
        result = self.scrub("password=supersecret123")
        self.assertNotIn("supersecret123", result)

    def test_scrub_no_pii(self):
        text = "Disk full on /dev/sda1"
        result = self.scrub(text)
        self.assertEqual(result, text)


# ---------------------------------------------------------------------------
# Test: Job Model
# ---------------------------------------------------------------------------

class TestJobModel(unittest.TestCase):
    def test_to_redis_roundtrip(self):
        from backend.models import Job, JobStatus
        job = Job(job_id="test-123", log="disk full", status=JobStatus.PENDING)
        redis_data = job.to_redis()
        self.assertIsInstance(redis_data, dict)
        self.assertEqual(redis_data["job_id"], "test-123")

        recovered = Job.from_redis(redis_data)
        self.assertEqual(recovered.job_id, "test-123")
        self.assertEqual(recovered.status, JobStatus.PENDING)

    def test_status_enum_values(self):
        from backend.models import JobStatus
        self.assertIn("waiting_for_human", [s.value for s in JobStatus])
        self.assertIn("done", [s.value for s in JobStatus])


# ---------------------------------------------------------------------------
# Test: BM25 Index
# ---------------------------------------------------------------------------

class TestBM25Index(unittest.TestCase):
    def setUp(self):
        from backend.rag.bm25_index import BM25Index
        self.idx = BM25Index()
        self.docs = [
            {"id": "1", "text": "Disk full on /dev/sda1 no space left on device", "source": "s1"},
            {"id": "2", "text": "OOM killer invoked process killed memory exhausted", "source": "s2"},
            {"id": "3", "text": "SSL certificate expired TLS handshake failed", "source": "s3"},
        ]
        self.idx.build(self.docs)

    def test_search_returns_results(self):
        results = self.idx.search("disk full", top_k=2)
        self.assertTrue(len(results) > 0)

    def test_top_result_relevance(self):
        results = self.idx.search("disk full no space", top_k=3)
        top_id = results[0]["id"]
        self.assertEqual(top_id, "1")

    def test_search_oom(self):
        results = self.idx.search("memory oom kill", top_k=2)
        self.assertEqual(results[0]["id"], "2")

    def test_empty_corpus(self):
        from backend.rag.bm25_index import BM25Index
        empty = BM25Index()
        empty.build([])
        results = empty.search("disk full", top_k=3)
        self.assertEqual(results, [])


# ---------------------------------------------------------------------------
# Test: Semantic Cache
# ---------------------------------------------------------------------------

class TestSemanticCache(unittest.TestCase):
    @patch("backend.cache.semantic_cache.get_redis")
    @patch("backend.cache.semantic_cache._load_index")
    def test_cache_miss_on_empty(self, mock_load, mock_redis):
        from backend import cache as cache_mod
        import backend.cache.semantic_cache as sc
        sc._cache_index = []
        sc._index_loaded = True
        result = sc.lookup("disk full on server")
        self.assertIsNone(result)

    def test_cosine_similarity(self):
        from backend.embeddings import cosine_similarity
        import numpy as np
        a = np.array([1.0, 0.0, 0.0])
        b = np.array([1.0, 0.0, 0.0])
        self.assertAlmostEqual(cosine_similarity(a, b), 1.0)

        c = np.array([0.0, 1.0, 0.0])
        self.assertAlmostEqual(cosine_similarity(a, c), 0.0)


# ---------------------------------------------------------------------------
# Test: LLM Client Mock
# ---------------------------------------------------------------------------

class TestLLMClientMock(unittest.TestCase):
    def setUp(self):
        # Force mock mode by patching API key
        with patch.dict("os.environ", {"OPENAI_API_KEY": ""}):
            from backend.llm_client import LLMClient
            self.client = LLMClient()

    def test_triage_disk_full(self):
        resp = self.client.triage("Disk full on /dev/sda1, process crashed")
        data = json.loads(resp.content)
        self.assertEqual(data["severity"], "high")
        self.assertIn("disk", data["summary"].lower())

    def test_triage_oom(self):
        resp = self.client.triage("OOM killer invoked, out of memory")
        data = json.loads(resp.content)
        self.assertEqual(data["severity"], "critical")

    def test_apply_fix_returns_content(self):
        resp = self.client.apply_fix("disk full", [{"text": "run df -h", "source": "runbook"}])
        self.assertTrue(len(resp.content) > 50)
        self.assertIn("disk", resp.content.lower())


# ---------------------------------------------------------------------------
# Test: State Machine Transitions
# ---------------------------------------------------------------------------

class TestStateMachine(unittest.TestCase):
    def _make_job(self, status="pending"):
        from backend.models import Job, JobStatus
        return Job(job_id="sm-test-001", log="disk full /dev/sda1", status=getattr(JobStatus, status.upper()))

    @patch("backend.agent.nodes.update_job")
    @patch("backend.agent.nodes.get_llm_client")
    def test_triage_sets_severity(self, mock_llm, mock_update):
        mock_client = MagicMock()
        mock_client.triage.return_value = MagicMock(
            content='{"severity": "high", "summary": "Disk full"}',
            total_tokens=50,
        )
        mock_llm.return_value = mock_client

        from backend.agent.nodes import node_triage
        from backend.models import JobStatus

        job = self._make_job("running")
        result = node_triage(job)
        self.assertEqual(result.severity, "high")
        self.assertEqual(result.status, JobStatus.SEARCH)

    @patch("backend.agent.nodes.update_job")
    @patch("backend.agent.nodes.hybrid_search")
    def test_search_sets_waiting(self, mock_search, mock_update):
        mock_search.return_value = [{"id": "1", "text": "fix it", "source": "s", "score": 0.9}]

        from backend.agent.nodes import node_search
        from backend.models import JobStatus

        job = self._make_job("search")
        result = node_search(job)
        self.assertEqual(result.status, JobStatus.WAITING_FOR_HUMAN)
        self.assertIsNotNone(result.retrieved_docs)

    @patch("backend.agent.nodes.update_job")
    @patch("backend.agent.nodes.cache_lookup", return_value=None)
    @patch("backend.agent.nodes.cache_store")
    @patch("backend.agent.nodes.get_llm_client")
    def test_apply_fix_sets_done(self, mock_llm, mock_store, mock_lookup, mock_update):
        mock_client = MagicMock()
        mock_client.apply_fix.return_value = MagicMock(content="## Fix: clean disk", total_tokens=100)
        mock_llm.return_value = mock_client

        from backend.agent.nodes import node_apply_fix
        from backend.models import JobStatus

        job = self._make_job("approved")
        result = node_apply_fix(job)
        self.assertEqual(result.status, JobStatus.DONE)
        self.assertIn("Fix", result.result)


# ---------------------------------------------------------------------------
# Test: Hybrid Search
# ---------------------------------------------------------------------------

class TestHybridSearch(unittest.TestCase):
    @patch("backend.rag.hybrid_search._load_corpus")
    @patch("backend.rag.hybrid_search.get_bm25_index")
    @patch("backend.rag.hybrid_search.get_vector_index")
    def test_rrf_merging(self, mock_vec_idx, mock_bm25_idx, mock_corpus):
        mock_corpus.return_value = []

        mock_vec = MagicMock()
        mock_vec.search.return_value = [
            {"id": "a", "text": "disk full fix", "source": "s1", "score": 0.9},
            {"id": "b", "text": "memory oom", "source": "s2", "score": 0.8},
        ]
        mock_vec_idx.return_value = mock_vec

        mock_bm = MagicMock()
        mock_bm.search.return_value = [
            {"id": "b", "text": "memory oom", "source": "s2", "score": 5.0},
            {"id": "c", "text": "ssl cert", "source": "s3", "score": 3.0},
        ]
        mock_bm25_idx.return_value = mock_bm

        from backend.rag.hybrid_search import hybrid_search
        results = hybrid_search("disk memory", top_k=5)
        # Should have 3 unique docs
        self.assertEqual(len(results), 3)
        # All should have score
        for r in results:
            self.assertIn("score", r)


# ---------------------------------------------------------------------------
# Test: Safety Filter
# ---------------------------------------------------------------------------

class TestSafetyFilter(unittest.TestCase):
    @patch("backend.agent.nodes.update_job")
    def test_sensitive_log_blocked(self, mock_update):
        from backend.agent.nodes import node_triage
        from backend.models import Job, JobStatus

        job = Job(job_id="safe-test", log="rm -rf / --no-preserve-root", status=JobStatus.RUNNING)
        result = node_triage(job)
        self.assertEqual(result.status, JobStatus.FAILED)
        self.assertIn("safety", result.error.lower())


# ---------------------------------------------------------------------------
# Test: Evaluation Metrics
# ---------------------------------------------------------------------------

class TestEvalMetrics(unittest.TestCase):
    def test_relevance_score_identical(self):
        sys.path.insert(0, str(Path(__file__).parent.parent / "eval"))
        from eval.run_eval import relevance_score
        score = relevance_score("disk full clean up space", "disk full clean up space")
        self.assertAlmostEqual(score, 1.0, places=3)

    def test_keyword_coverage_partial(self):
        from eval.run_eval import keyword_coverage
        # 50% overlap
        score = keyword_coverage("fix the disk full issue", "resolve disk memory crash")
        self.assertGreater(score, 0.0)
        self.assertLessEqual(score, 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
