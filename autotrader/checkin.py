"""Optional LLM feedback from the current training experiment.

Check-ins persist the training evidence, memo, and bounded search proposals
for audit. Research daemons apply accepted search knobs to subsequent cycles.
"""

from __future__ import annotations

import json
import logging
import math
import time
import uuid
from pathlib import Path
from typing import Any

from autotrader.bootstrap import state_dir
from autotrader.config import PipelineConfig
from autotrader.llm import chat, extract_json_block, redact_evidence
from autotrader.strategy_space import HARD_GENE_SPACE

logger = logging.getLogger(__name__)

CHECKIN_SYSTEM_PROMPT = (
    "Review only the training results in this experiment. Discuss observed failure modes "
    "and the risk of fitting noise. Suggest exploratory adjustments using JSON keys "
    "mutation_sigma, population_size, llm_proposals_per_gen, equity_universe_size, "
    "crypto_universe_size, penny_universe_size, gene_bounds, focus_failures, or notes. "
    "Treat the results as in-sample evidence."
)


def objective_text(cfg: PipelineConfig, state: dict[str, Any] | None = None) -> str:
    return (
        "Rank training strategies by window/session pass rate, net window/session "
        f"return and post-warmup Sharpe over {cfg.data.partition_bounds('train')}. "
        "Treat this score as a search heuristic."
    )


# Hard limits the LLM cannot exceed regardless of what it proposes.
_AMENDMENT_LIMITS: dict[str, tuple[float, float]] = {
    "mutation_sigma": (0.05, 0.6),
    "population_size": (8, 128),
    "llm_proposals_per_gen": (0, 4),
    "equity_universe_size": (10, 120),
    "crypto_universe_size": (4, 30),
    "penny_universe_size": (5, 40),
}
_INT_FIELDS = {
    "population_size", "llm_proposals_per_gen",
    "equity_universe_size", "crypto_universe_size", "penny_universe_size",
}


def checkins_dir() -> Path:
    d = state_dir() / "checkins"
    d.mkdir(parents=True, exist_ok=True)
    return d


def build_cycle_payload(
    sleeve: str,
    cycle: int,
    results: list[dict[str, Any]],
    failure_counts: dict[str, int],
    leaderboard: list[dict[str, Any]],
    attribution: list[dict[str, Any]] | None = None,
    objective: str | None = None,
) -> dict[str, Any]:
    """Compact, JSON-serializable account of one training cycle for the LLM."""
    results = [r for r in results if r.get("partition") == "train" and r.get("ok")]

    def _slim(r: dict[str, Any]) -> dict[str, Any]:
        return {
            "gid": r.get("gid"),
            "train_pass_rate": r.get("train_pass_rate"),
            "train_mean_window_ret": r.get("train_mean_window_ret"),
            "train_sharpe": r.get("train_sharpe"),
        }

    return {
        "sleeve": sleeve,
        "cycle": cycle,
        "objective": objective or "",
        "results": [_slim(r) for r in results],
        "failure_counts": failure_counts,
        "leaderboard_top5": [
            _slim(r) for r in results[:5]
        ],
        "attribution": attribution or [],
        "gene_space_hard_bounds": {
            name: [low, high] for name, (low, high, _k) in HARD_GENE_SPACE.items()
        },
    }


def validate_amendments(raw: Any) -> dict[str, Any]:
    """Clamp/filter an LLM amendment proposal to the safe schema.

    Returns only the accepted fields. Anything outside the schema or the
    hard limits is dropped (logged), never applied.
    """
    if not isinstance(raw, dict):
        return {}
    accepted: dict[str, Any] = {}
    for key, value in raw.items():
        if key == "notes" and isinstance(value, str):
            accepted["notes"] = value[:2000]
        elif key == "focus_failures" and isinstance(value, list):
            accepted["focus_failures"] = [str(v) for v in value[:5]]
        elif key == "gene_bounds" and isinstance(value, dict):
            bounds: dict[str, list[float]] = {}
            for gene, rng in value.items():
                if gene not in HARD_GENE_SPACE or not isinstance(rng, (list, tuple)) or len(rng) != 2:
                    logger.info("amendment rejected: gene_bounds[%r]", gene)
                    continue
                hard_low, hard_high, _kind = HARD_GENE_SPACE[gene]
                try:
                    low, high = map(float, rng)
                    if not math.isfinite(low) or not math.isfinite(high):
                        continue
                    low, high = max(low, hard_low), min(high, hard_high)
                except (TypeError, ValueError):
                    continue
                if low < high:
                    bounds[gene] = [low, high]
            if bounds:
                accepted["gene_bounds"] = bounds
        elif key == "hypotheses" and isinstance(value, list):
            hyps = [h for h in value[:10] if isinstance(h, dict)]
            if hyps:
                accepted["hypotheses"] = hyps
        elif key in _AMENDMENT_LIMITS:
            lo, hi = _AMENDMENT_LIMITS[key]
            try:
                v = float(value)
            except (TypeError, ValueError):
                logger.info("amendment rejected (non-numeric): %s=%r", key, value)
                continue
            if not math.isfinite(v):
                continue
            v = min(max(v, lo), hi)
            accepted[key] = int(round(v)) if key in _INT_FIELDS else v
        else:
            logger.info("amendment rejected (unknown/forbidden key): %r", key)
    return accepted


def checkin_cycle(
    cfg: PipelineConfig,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Send one cycle's results to the LLM; return memo + validated amendments.

    Always persisted to state/checkins/ (including the no-LLM case, so the
    audit trail shows the cycle happened).
    """
    record: dict[str, Any] = {
        "ts": time.time(),
        "sleeve": payload.get("sleeve"),
        "cycle": payload.get("cycle"),
        "payload": payload,
        "memo": "",
        "amendments": {},
        "provider_used": None,
    }
    reply = chat(
        cfg.llm,
        CHECKIN_SYSTEM_PROMPT,
        json.dumps(payload, default=str),
        max_tokens=1600,
    )
    if reply:
        record["memo"] = reply
        validated = validate_amendments(extract_json_block(reply))
        validated.pop("hypotheses", None)
        record["amendments"] = validated
        record["provider_used"] = "llm"
    else:
        record["memo"] = "(no LLM provider reachable; cycle ran deterministically)"
        record["hypotheses"] = []

    path = checkins_dir() / (
        f"{payload.get('sleeve','all')}_cycle{payload.get('cycle',0):04d}_{uuid.uuid4().hex}.json"
    )
    record = redact_evidence(record, cfg.llm.api_key)
    path.write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    logger.info(
        "[checkin] %s cycle %s -> memo %d chars, %d amendments accepted",
        payload.get("sleeve"), payload.get("cycle"),
        len(record["memo"]), len(record["amendments"]),
    )
    return record
