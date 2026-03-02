#!/usr/bin/env python3
"""
eval/run_eval.py — Evaluate OpsMate against golden dataset.

Usage:
  python -m eval.run_eval [--api-url http://localhost:8000] [--max-wait 120]

Requirements:
  - API server running (or use --mock for standalone evaluation)
  - Redis running
"""
from __future__ import annotations
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import httpx
import numpy as np

from backend.config import cfg
from backend.embeddings import embed_single, cosine_similarity
from backend.logger import get_logger
from backend.llm_client import get_llm_client
from backend.rag.hybrid_search import hybrid_search
from backend.agent.nodes import node_triage, node_apply_fix, node_search
from backend.models import Job, JobStatus

log = get_logger("eval")


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

def relevance_score(predicted: str, expected: str) -> float:
    """Cosine similarity between predicted and expected answer embeddings."""
    pred_emb = embed_single(predicted)
    exp_emb = embed_single(expected)
    return cosine_similarity(pred_emb, exp_emb)


def keyword_coverage(predicted: str, expected: str) -> float:
    """What fraction of key terms from expected appear in predicted."""
    import re
    def tokens(text):
        return set(re.findall(r"\b[a-z0-9_\-]{3,}\b", text.lower()))
    exp_tokens = tokens(expected)
    if not exp_tokens:
        return 1.0
    pred_tokens = tokens(predicted)
    overlap = exp_tokens & pred_tokens
    return len(overlap) / len(exp_tokens)


def hallucination_heuristic(predicted: str, log_text: str, docs: list[dict]) -> float:
    """
    Rough faithfulness score: how much of the predicted answer is grounded in
    either the original log or the retrieved documents.
    Returns 0–1; higher = more grounded.
    """
    import re
    grounding_texts = [log_text] + [d.get("text", "") for d in docs]
    all_text = " ".join(grounding_texts).lower()

    def key_phrases(text):
        # Extract 3-gram chunks as potential claims
        words = re.findall(r"\b[a-z0-9_\-]{3,}\b", text.lower())
        return set(words)

    predicted_phrases = key_phrases(predicted)
    grounding_phrases = key_phrases(all_text)
    if not predicted_phrases:
        return 1.0
    grounded = predicted_phrases & grounding_phrases
    return len(grounded) / len(predicted_phrases)


# ---------------------------------------------------------------------------
# Standalone evaluation (no live API needed)
# ---------------------------------------------------------------------------

def run_standalone_eval(cases: list[dict]) -> list[dict]:
    """Run evaluation directly against agent nodes (no HTTP)."""
    results = []
    for i, case in enumerate(cases):
        print(f"  [{i+1}/{len(cases)}] Evaluating: {case['id']}")
        job = Job(
            job_id=f"eval-{case['id']}",
            log=case["log"],
            status=JobStatus.PENDING,
        )

        try:
            # Run triage
            job.status = JobStatus.RUNNING
            job = node_triage(job)

            # Run search
            if job.status == JobStatus.SEARCH:
                job = node_search(job)

            # Auto-approve
            if job.status == JobStatus.WAITING_FOR_HUMAN:
                job.status = JobStatus.APPROVED

            # Apply fix
            if job.status == JobStatus.APPROVED:
                job = node_apply_fix(job)

            predicted = job.result or ""
            expected = case["expected_solution"]

            docs = []
            if job.retrieved_docs:
                try:
                    docs = json.loads(job.retrieved_docs)
                except Exception:
                    pass

            rel = relevance_score(predicted, expected)
            kw = keyword_coverage(predicted, expected)
            faith = hallucination_heuristic(predicted, case["log"], docs)

            results.append({
                "id": case["id"],
                "status": "success",
                "severity": job.severity,
                "relevance_score": round(rel, 4),
                "keyword_coverage": round(kw, 4),
                "faithfulness_score": round(faith, 4),
                "predicted_length": len(predicted),
                "expected_length": len(expected),
            })
        except Exception as e:
            results.append({
                "id": case["id"],
                "status": "error",
                "error": str(e),
                "relevance_score": 0,
                "keyword_coverage": 0,
                "faithfulness_score": 0,
            })

    return results


# ---------------------------------------------------------------------------
# API-based evaluation
# ---------------------------------------------------------------------------

def run_api_eval(cases: list[dict], api_url: str, max_wait: int = 120) -> list[dict]:
    results = []
    client = httpx.Client(base_url=api_url, timeout=30)

    for i, case in enumerate(cases):
        print(f"  [{i+1}/{len(cases)}] {case['id']}: Submitting job…")
        try:
            resp = client.post("/submit-log", json={"log": case["log"], "metadata": {"eval_id": case["id"]}})
            resp.raise_for_status()
            job_id = resp.json()["job_id"]

            # Poll for waiting_for_human or done
            for _ in range(max_wait):
                status_resp = client.get(f"/status/{job_id}")
                status = status_resp.json()["status"]
                if status == "waiting_for_human":
                    # Auto-approve
                    client.post(f"/approve/{job_id}", json={"approve": True, "comment": "eval auto-approve"})
                elif status in ("done", "failed"):
                    break
                time.sleep(1)

            result_resp = client.get(f"/result/{job_id}")
            result_data = result_resp.json()

            predicted = result_data.get("result", "") or ""
            expected = case["expected_solution"]
            docs = result_data.get("retrieved_docs") or []

            rel = relevance_score(predicted, expected)
            kw = keyword_coverage(predicted, expected)
            faith = hallucination_heuristic(predicted, case["log"], docs)

            results.append({
                "id": case["id"],
                "job_id": job_id,
                "status": result_data.get("status"),
                "relevance_score": round(rel, 4),
                "keyword_coverage": round(kw, 4),
                "faithfulness_score": round(faith, 4),
            })
            print(f"     ✓ Relevance={rel:.2f}, Coverage={kw:.2f}, Faithfulness={faith:.2f}")

        except Exception as e:
            print(f"     ✗ Error: {e}")
            results.append({"id": case["id"], "status": "error", "error": str(e),
                            "relevance_score": 0, "keyword_coverage": 0, "faithfulness_score": 0})

    return results


# ---------------------------------------------------------------------------
# Report generation
# ---------------------------------------------------------------------------

def generate_report(results: list[dict], output_path: Path) -> dict:
    successful = [r for r in results if r.get("status") != "error"]
    if not successful:
        return {"error": "No successful evaluations"}

    avg_relevance = np.mean([r["relevance_score"] for r in successful])
    avg_coverage = np.mean([r["keyword_coverage"] for r in successful])
    avg_faithfulness = np.mean([r["faithfulness_score"] for r in successful])

    report = {
        "total_cases": len(results),
        "successful": len(successful),
        "failed": len(results) - len(successful),
        "metrics": {
            "avg_relevance": round(float(avg_relevance), 4),
            "avg_keyword_coverage": round(float(avg_coverage), 4),
            "avg_faithfulness": round(float(avg_faithfulness), 4),
            "overall_score": round(float((avg_relevance + avg_coverage + avg_faithfulness) / 3), 4),
        },
        "pass_threshold": {
            "relevance_≥0.6": sum(1 for r in successful if r["relevance_score"] >= 0.6),
            "coverage_≥0.4": sum(1 for r in successful if r["keyword_coverage"] >= 0.4),
            "faithfulness_≥0.5": sum(1 for r in successful if r["faithfulness_score"] >= 0.5),
        },
        "case_results": results,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w") as f:
        json.dump(report, f, indent=2)

    return report


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="OpsMate Evaluation Runner")
    parser.add_argument("--api-url", default=None, help="API base URL. If not set, runs standalone.")
    parser.add_argument("--max-wait", type=int, default=120, help="Max seconds to wait per job in API mode")
    parser.add_argument("--dataset", default=str(cfg.GOLDEN_DATASET_PATH), help="Path to golden_dataset.jsonl")
    parser.add_argument("--output", default="eval/eval_report.json", help="Output report path")
    args = parser.parse_args()

    dataset_path = Path(args.dataset)
    if not dataset_path.exists():
        print(f"❌ Dataset not found: {dataset_path}")
        sys.exit(1)

    cases = []
    with open(dataset_path) as f:
        for line in f:
            if line.strip():
                cases.append(json.loads(line))

    print(f"\n🔍 OpsMate Evaluation — {len(cases)} cases")
    print("=" * 60)

    if args.api_url:
        print(f"Mode: API ({args.api_url})")
        results = run_api_eval(cases, args.api_url, args.max_wait)
    else:
        print("Mode: Standalone (direct node execution)")
        results = run_standalone_eval(cases)

    report = generate_report(results, Path(args.output))

    print("\n" + "=" * 60)
    print("📊 EVALUATION REPORT")
    print("=" * 60)
    m = report.get("metrics", {})
    print(f"  Total cases:         {report['total_cases']}")
    print(f"  Successful:          {report['successful']}")
    print(f"  Failed:              {report['failed']}")
    print(f"  Avg Relevance:       {m.get('avg_relevance', 0):.1%}")
    print(f"  Avg Coverage:        {m.get('avg_keyword_coverage', 0):.1%}")
    print(f"  Avg Faithfulness:    {m.get('avg_faithfulness', 0):.1%}")
    print(f"  Overall Score:       {m.get('overall_score', 0):.1%}")
    print(f"\n  Report saved to: {args.output}")

    overall = m.get("overall_score", 0)
    if overall >= 0.60:
        print("\n✅ PASS — overall score meets ≥60% threshold")
    else:
        print(f"\n⚠️  Below threshold (got {overall:.1%}, target ≥60%)")


if __name__ == "__main__":
    main()
