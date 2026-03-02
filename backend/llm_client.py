"""
backend/llm_client.py — LLM abstraction layer with mock fallback
"""
from __future__ import annotations
import time
from typing import Optional

from .config import cfg
from .logger import get_logger

log = get_logger("llm_client")

# Try to import openai; fall back to mock mode
try:
    from openai import OpenAI
    _openai_available = True
except ImportError:
    _openai_available = False


class LLMResponse:
    def __init__(self, content: str, prompt_tokens: int = 0, completion_tokens: int = 0, latency_ms: float = 0):
        self.content = content
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.total_tokens = prompt_tokens + completion_tokens
        self.latency_ms = latency_ms


def _mock_triage(log_text: str) -> LLMResponse:
    """Deterministic mock for triage when no API key is configured."""
    log_lower = log_text.lower()
    if any(w in log_lower for w in ["disk full", "no space", "enospc"]):
        severity = "high"
        summary = "Disk space exhaustion detected. Immediate cleanup or expansion required."
    elif any(w in log_lower for w in ["oom", "out of memory", "killed process"]):
        severity = "critical"
        summary = "Out-of-memory condition. Process was OOM-killed. Memory leak or underconfiguration."
    elif any(w in log_lower for w in ["timeout", "connection refused", "refused"]):
        severity = "medium"
        summary = "Network connectivity issue. Service unreachable or timing out."
    elif any(w in log_lower for w in ["cpu", "load average", "throttl"]):
        severity = "medium"
        summary = "High CPU utilisation detected. Consider scaling or profiling."
    elif any(w in log_lower for w in ["certificate", "ssl", "tls", "cert"]):
        severity = "high"
        summary = "SSL/TLS certificate issue. Check expiry and validity."
    elif any(w in log_lower for w in ["crash", "panic", "segfault", "core dump"]):
        severity = "critical"
        summary = "Process crash/panic detected. Immediate investigation required."
    else:
        severity = "low"
        summary = "General operational issue detected. Requires investigation."
    return LLMResponse(
        content=f'{{"severity": "{severity}", "summary": "{summary}"}}',
        prompt_tokens=50, completion_tokens=40, latency_ms=5
    )


def _mock_apply_fix(log_text: str, docs: list[dict]) -> LLMResponse:
    """Mock fix generation."""
    log_lower = log_text.lower()
    context = "\n".join(d.get("text", "")[:200] for d in docs[:2]) if docs else ""

    if "disk full" in log_lower or "no space" in log_lower:
        fix = (
            "## Recommended Fix: Disk Space Exhaustion\n\n"
            "**Immediate actions:**\n"
            "1. Run `df -h` to identify full partitions\n"
            "2. Clean old logs: `journalctl --vacuum-time=3d`\n"
            "3. Remove dangling Docker images: `docker system prune -f`\n"
            "4. Check for large files: `du -sh /* 2>/dev/null | sort -rh | head -20`\n\n"
            "**Longer term:** Increase disk size or implement log rotation.\n"
        )
    elif "oom" in log_lower or "out of memory" in log_lower:
        fix = (
            "## Recommended Fix: OOM Kill\n\n"
            "**Immediate actions:**\n"
            "1. Restart the affected service\n"
            "2. Check memory usage: `free -h` and `ps aux --sort=-%mem | head`\n"
            "3. Increase container/process memory limits\n"
            "4. Review application for memory leaks (heapdump, profiler)\n\n"
            "**Longer term:** Increase node memory or add swap space.\n"
        )
    elif "timeout" in log_lower or "connection refused" in log_lower:
        fix = (
            "## Recommended Fix: Connection Timeout / Refused\n\n"
            "1. Check service health: `systemctl status <service>`\n"
            "2. Verify port is listening: `ss -tlnp | grep <port>`\n"
            "3. Review firewall rules: `iptables -L` or cloud security groups\n"
            "4. Check application logs for upstream failures\n"
            "5. Increase connection timeout if transient\n"
        )
    elif "certificate" in log_lower or "ssl" in log_lower:
        fix = (
            "## Recommended Fix: SSL/TLS Certificate Issue\n\n"
            "1. Check certificate expiry: `openssl x509 -in cert.pem -noout -dates`\n"
            "2. Renew with: `certbot renew --force-renewal`\n"
            "3. Verify chain: `openssl verify -CAfile ca.pem cert.pem`\n"
            "4. Reload nginx/apache after renewal\n"
        )
    else:
        fix = (
            "## Recommended Investigation Steps\n\n"
            "1. Review full application logs around the incident time\n"
            "2. Check system resource utilisation (CPU, memory, disk, network)\n"
            "3. Verify dependent services are healthy\n"
            "4. Review recent deployments or configuration changes\n"
            f"\n**Relevant knowledge base context:**\n{context[:300] if context else 'N/A'}\n"
        )
    return LLMResponse(content=fix, prompt_tokens=200, completion_tokens=150, latency_ms=10)


class LLMClient:
    def __init__(self):
        self._use_real = _openai_available and bool(cfg.OPENAI_API_KEY)
        if self._use_real:
            self._client = OpenAI(api_key=cfg.OPENAI_API_KEY)
            log.info("LLM client initialised with OpenAI")
        else:
            log.info("LLM client running in MOCK mode (no API key or openai not installed)")

    def triage(self, log_text: str) -> LLMResponse:
        """Run triage: return JSON with severity + summary."""
        if not self._use_real:
            return _mock_triage(log_text)

        t0 = time.time()
        try:
            resp = self._client.chat.completions.create(
                model=cfg.OPENAI_MODEL_TRIAGE,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": (
                        "You are an expert SRE. Analyse the log/error and return JSON with:\n"
                        '{"severity": "low|medium|high|critical", "summary": "<one sentence>"}'
                    )},
                    {"role": "user", "content": f"Log:\n{log_text[:3000]}"}
                ],
                max_tokens=200,
                temperature=0.1,
            )
            content = resp.choices[0].message.content or ""
            return LLMResponse(
                content=content,
                prompt_tokens=resp.usage.prompt_tokens,
                completion_tokens=resp.usage.completion_tokens,
                latency_ms=(time.time() - t0) * 1000,
            )
        except Exception as e:
            log.error("LLM triage failed", error=str(e))
            return _mock_triage(log_text)

    def apply_fix(self, log_text: str, docs: list[dict], approved_comment: str = "") -> LLMResponse:
        """Generate fix/recommendation using retrieved docs as context."""
        if not self._use_real:
            return _mock_apply_fix(log_text, docs)

        context_str = "\n\n---\n".join(
            f"[Source: {d.get('source', 'unknown')}]\n{d.get('text', '')[:800]}"
            for d in docs[:5]
        )
        t0 = time.time()
        try:
            resp = self._client.chat.completions.create(
                model=cfg.OPENAI_MODEL_MAIN,
                messages=[
                    {"role": "system", "content": (
                        "You are an expert SRE assistant. Using the provided knowledge base context, "
                        "generate a clear, actionable fix/recommendation for the reported issue. "
                        "Format your response with markdown headings."
                    )},
                    {"role": "user", "content": (
                        f"Incident log:\n{log_text[:3000]}\n\n"
                        f"Human reviewer comment: {approved_comment or 'N/A'}\n\n"
                        f"Knowledge base context:\n{context_str[:4000]}"
                    )},
                ],
                max_tokens=800,
                temperature=0.2,
            )
            content = resp.choices[0].message.content or ""
            return LLMResponse(
                content=content,
                prompt_tokens=resp.usage.prompt_tokens,
                completion_tokens=resp.usage.completion_tokens,
                latency_ms=(time.time() - t0) * 1000,
            )
        except Exception as e:
            log.error("LLM apply_fix failed", error=str(e))
            return _mock_apply_fix(log_text, docs)


# Singleton
_client: Optional[LLMClient] = None


def get_llm_client() -> LLMClient:
    global _client
    if _client is None:
        _client = LLMClient()
    return _client
