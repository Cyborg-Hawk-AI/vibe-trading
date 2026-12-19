"""Synthetic cohort-bound (managed) training evidence for registry and journal tests."""

from autotrader.journal import digest

COHORT = {"interval": "1D", "scored_start": "2024-01-02", "scored_end": "2024-06-28", "scored_bars": 120}


def managed_metadata(**extra) -> dict:
    """Experiment metadata declaring the synthetic scored cohort."""
    return {"scored_cohort": dict(COHORT), **extra}


def bind(result: dict) -> dict:
    """Bind a synthetic result to the declared cohort with a retained evidence reference."""
    expected = {key: COHORT[key] for key in ("scored_start", "scored_end", "scored_bars")}
    expected["sha256"] = digest(COHORT)
    return dict(result, scored_cohort=expected,
                execution_evidence={"version": 2, "status": "completed", "sha256": "a" * 64})
