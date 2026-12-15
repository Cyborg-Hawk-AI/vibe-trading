"""Provider-routing chat client for the outer loop.

Sole provider by default: Kimi K3 via Moonshot's OpenAI-compatible API
(user directive 2026-08-31). The AWS Bedrock (Claude Opus) path via boto3
``converse`` is retained but excluded from the default provider chain.

Every outer-loop LLM touchpoint (check-ins, diagnostics memos, mutation
proposals, attribution deep-dives, daemon amendments) goes through
:func:`chat`. The inner simulation loop never calls this. When no provider
is reachable the pipeline degrades to fully deterministic no-ops.

Credentials are loaded from ``~/.config/autotrader/llm.env`` (never from the
repo) by ``LlmConfig`` in config.py; AWS credentials come from the standard
``~/.aws`` chain.
"""

from __future__ import annotations

import json
import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from autotrader.config import LlmConfig

logger = logging.getLogger(__name__)


_EVIDENCE = ContextVar("research_llm_evidence", default=None)
_CREDENTIAL_PATTERNS = (
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)(?:[\w-]*(?:api[_-]?key|token|secret|password|credentials?)[\w-]*)(?:[\"']?\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;}]+)"),
    re.compile(r"\b(?:gh[pousr]_|github_pat_|xox[baprs]-|sk-(?:proj-)?)[A-Za-z0-9_-]{12,}"),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"https?://[^\s/:]+:[^\s/@]+@"),
)


def redact_text(value: str, known_secret: str = "") -> str:
    if known_secret:
        value = value.replace(known_secret, "[REDACTED]")
    for pattern in _CREDENTIAL_PATTERNS:
        value = pattern.sub('[REDACTED]', value)
    return value


_SENSITIVE_FIELDS = re.compile(
    r"(?:^|[_-])(?:api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|password|credentials?|authorization)(?:$|[_-])",
    re.IGNORECASE,
)


def redact_evidence(value: Any, known_secret: str = "") -> Any:
    if isinstance(value, str):
        return redact_text(value, known_secret)
    if isinstance(value, dict):
        return {
            redact_text(key, known_secret): (
                "[REDACTED]" if _SENSITIVE_FIELDS.search(key) else redact_evidence(item, known_secret)
            )
            for key, item in value.items()
        }
    if isinstance(value, (tuple, list)):
        return [redact_evidence(item, known_secret) for item in value]
    return value


@contextmanager
def capture_chat(record):
    """Capture sanitized model-visible inputs and responses for one research context."""
    token = _EVIDENCE.set(record)
    try:
        yield
    finally:
        _EVIDENCE.reset(token)


def _chat_kimi(
    llm: LlmConfig, system: str, user: str, *, max_tokens: int
) -> str | None:
    """OpenAI-compatible completion against Moonshot/Kimi. None on failure."""
    if not llm.api_key:
        return None
    import urllib.error
    import urllib.request

    url = llm.base_url.rstrip("/") + "/chat/completions"
    # No temperature: Kimi chat models reject anything but the default (1).
    # reasoning_effort "low": kimi-k3 is reasoning-only (valid: low/high/max,
    # default max); left high, it burns the token budget (and minutes of
    # latency) on reasoning_content and can return an empty visible reply.
    # Outer-loop memos don't need deep reasoning.
    payload = {
        "model": llm.model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "max_tokens": max_tokens,
        "reasoning_effort": "low",
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {llm.api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=llm.timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        content = body["choices"][0]["message"].get("content") or ""
        if not content.strip():
            # Reasoning budget exhausted before any visible output.
            logger.warning("Kimi returned empty content; trying next provider")
            return None
        return content
    except Exception as exc:  # noqa: BLE001 — any failure routes to the next provider
        logger.warning("Kimi call failed (%s); trying next provider", type(exc).__name__)
        return None


def _chat_bedrock(
    llm: LlmConfig, system: str, user: str, *, max_tokens: int
) -> str | None:
    """Bedrock Claude completion via the Converse API. None on failure."""
    try:
        import boto3
        from botocore.config import Config as BotoConfig
    except ImportError:
        logger.warning("boto3 not installed; Bedrock fallback unavailable")
        return None
    try:
        client = boto3.client(
            "bedrock-runtime",
            region_name=llm.bedrock_region,
            config=BotoConfig(
                read_timeout=llm.timeout_s, connect_timeout=15, retries={"max_attempts": 2}
            ),
        )
        response = client.converse(
            modelId=llm.bedrock_model,
            system=[{"text": system}],
            messages=[{"role": "user", "content": [{"text": user}]}],
            inferenceConfig={"maxTokens": max_tokens, "temperature": 0.6},
        )
        parts = response["output"]["message"]["content"]
        return "".join(p.get("text", "") for p in parts)
    except Exception as exc:  # noqa: BLE001 — degrade to deterministic pipeline
        logger.warning("Bedrock call failed (%s); continuing without LLM", type(exc).__name__)
        return None


_PROVIDERS = {"kimi": _chat_kimi, "bedrock": _chat_bedrock}


def chat(
    llm: LlmConfig,
    system: str,
    user: str,
    *,
    max_tokens: int = 1200,
) -> str | None:
    """One chat completion through the provider chain. None if all fail."""
    record = _EVIDENCE.get()
    settings = {"max_tokens": max_tokens}
    prompt = {"system": system, "user": user}
    if not llm.available:
        if record is not None:
            record(redact_evidence({"provider": None, "model": llm.model, "settings": settings,
                                    "prompt": prompt, "response": None}, llm.api_key))
        return None
    for name in llm.provider_order:
        fn = _PROVIDERS.get(name)
        if fn is None:
            continue
        provider_settings = {**settings, **(
            {"temperature": 0.6} if name == "bedrock" else {"reasoning_effort": "low"}
        )}
        model = llm.bedrock_model if name == "bedrock" else llm.model
        reply = fn(llm, system, user, max_tokens=max_tokens)
        if record is not None:
            record(redact_evidence({
                "provider": name, "model": model, "settings": provider_settings,
                "prompt": prompt, "response": reply,
            }, llm.api_key))
        if reply:
            if name != llm.provider_order[0]:
                logger.info("LLM reply served by fallback provider %r", name)
            return redact_text(reply, llm.api_key)
    return None


def extract_json_block(text: str) -> Any | None:
    """Pull the first JSON object/array out of an LLM reply."""
    if not text:
        return None
    start_candidates = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if not start_candidates:
        return None
    start = min(start_candidates)
    decoder = json.JSONDecoder()
    for i in range(start, len(text)):
        if text[i] in "{[":
            try:
                obj, _end = decoder.raw_decode(text[i:])
                return obj
            except json.JSONDecodeError:
                continue
    return None
