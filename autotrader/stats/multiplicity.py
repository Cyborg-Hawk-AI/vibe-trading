"""Workstream D: search accounting and multiple-testing corrections.

Search history is read from the append-only journal across every experiment of a
predeclared research family, so it never resets when a new optimization run starts.
Fixed-family corrections control error only for that predeclared family; they do not
control error across unrestricted adaptive research.
"""

from __future__ import annotations

import math

import numpy as np

from autotrader.journal import digest
from autotrader.stats.inference import stationary_bootstrap_indices
from autotrader.stats.returns import StatisticalRefusal, long_run_variance

FAMILY_FIELDS = ("name", "search_budget", "selection_protocol", "hypothesis_scope")


def family_declaration(name: str, *, search_budget: int, selection_protocol: str, hypothesis_scope: str) -> dict:
    """Experiment metadata entry that predeclares a research family before any evaluation."""
    if not name or search_budget < 1 or not selection_protocol or not hypothesis_scope:
        raise ValueError("A research family needs a name, a positive search budget, a selection protocol and scope")
    return {"name": name, "search_budget": int(search_budget), "selection_protocol": selection_protocol,
            "hypothesis_scope": hypothesis_scope}


def search_history(registry, family: str, *, _verified_snapshot=False) -> dict:
    """Cumulative search accounting for one family over the complete journal (no resets)."""
    if not _verified_snapshot:
        with registry.journal.read_snapshot():
            registry.journal.verify_projections_locked(evidence_partition="train")
            return search_history(registry, family, _verified_snapshot=True)
    declared, members = None, []
    starts = [event for event in registry.journal.events()
              if event["kind"] == "experiment_started" and event["payload"]["partition"] == "train"]
    for event in starts:
        experiment_id = event["experiment_id"]
        entry = registry.journal.experiment_metadata_locked(experiment_id).get("research_family")
        if isinstance(entry, dict) and entry.get("name") == family:
            if declared is not None and {k: entry.get(k) for k in FAMILY_FIELDS} != declared:
                raise StatisticalRefusal("assumption_violation", "Research family declaration changed between runs")
            declared = {k: entry.get(k) for k in FAMILY_FIELDS}
            members.append(experiment_id)
    if declared is None:
        raise StatisticalRefusal("unavailable", f"Research family {family!r} was never declared")
    totals, hypotheses, origins, generations = {}, set(), {}, set()
    for event in registry.journal.events():
        if event["experiment_id"] not in members:
            continue
        payload = event["payload"]
        kind = event["kind"]
        if kind in ("proposal", "intent"):
            hypotheses.add(payload["hypothesis_id"])
        if kind == "proposal":
            origins[payload["origin"]] = origins.get(payload["origin"], 0) + 1
        if kind == "generation_prepared":
            generations.add((event["experiment_id"], payload["generation"]))
    for experiment_id in members:
        for key, value in registry.journal.accounting(experiment_id).items():
            totals[key] = totals.get(key, 0) + value
    history = {
        "family": declared, "experiments": len(members), "generations": len(generations),
        "recorded_attempts": totals.get("intents", 0), "retries": totals.get("retries", 0),
        "proposal_slots": totals.get("proposal_slots", 0),
        "unique_hypotheses": len(hypotheses),
        "completed_evaluations": totals.get("completed_evaluations", 0),
        "successful": totals.get("successful", 0), "failed": totals.get("failed", 0),
        "interrupted": totals.get("interrupted", 0), "abandoned": totals.get("abandoned", 0),
        "proposals_by_origin": dict(sorted(origins.items())),
        "llm_proposals": sum(v for k, v in origins.items() if k.startswith("llm")),
        "adaptive": len(generations) > len(members) or any(k != "seed" for k in origins),
    }
    history["inferential_claims"] = None  # journal records evaluations; no frozen claim set exists
    history["budget_exhausted"] = history["unique_hypotheses"] > declared["search_budget"]
    history["sha256"] = digest(history)
    return history


def _probabilities(p):
    p = np.asarray(p, dtype=float)
    if p.ndim != 1 or not p.size or not np.isfinite(p).all() or np.any((p < 0) | (p > 1)):
        raise StatisticalRefusal("unavailable", "Expected a nonempty vector of probabilities in [0, 1]")
    return p


def bonferroni(p) -> np.ndarray:
    p = _probabilities(p)
    return np.minimum(1.0, p * len(p))


def holm(p) -> np.ndarray:
    p = _probabilities(p)
    m = len(p)
    order = np.argsort(p, kind="stable")
    adjusted = np.maximum.accumulate((m - np.arange(m)) * p[order])
    out = np.empty(m)
    out[order] = np.minimum(1.0, adjusted)
    return out


def benjamini_hochberg(p, *, dependence: str) -> np.ndarray:
    """BH q-values; valid only under independence or positive regression dependence (PRDS)."""
    if dependence not in ("independent", "prds"):
        raise StatisticalRefusal("assumption_violation", "BH requires a justified independence or PRDS assumption")
    return _step_up(p, 1.0)


def benjamini_yekutieli(p) -> np.ndarray:
    """BY q-values, valid under arbitrary dependence."""
    p = _probabilities(p)
    m = len(p)
    return _step_up(p, float(np.sum(1.0 / np.arange(1, m + 1))))


def _step_up(p, constant: float) -> np.ndarray:
    p = _probabilities(p)
    m = len(p)
    order = np.argsort(p, kind="stable")
    ranked = p[order] * m * constant / np.arange(1, m + 1)
    adjusted = np.minimum.accumulate(ranked[::-1])[::-1]
    out = np.empty(m)
    out[order] = np.minimum(1.0, adjusted)
    return out


def romano_wolf(returns, delta: float = 0.0, *, resamples: int, seed: int, block: float) -> dict:
    """Romano–Wolf step-down max-t with joint stationary-bootstrap resampling of all strategies.

    ``returns`` is T x N on one shared scored grid. Joint (common-index) resampling keeps
    cross-strategy correlation, so correlated families are not over-penalized.
    """
    x = np.asarray(returns, dtype=float)
    if x.ndim != 2 or x.shape[1] < 1 or not np.isfinite(x).all():
        raise StatisticalRefusal("unavailable", "Aligned finite T x N strategy returns are required")
    t_len, n = x.shape
    means = x.mean(axis=0)
    variances = np.array([long_run_variance(x[:, j]) for j in range(n)])
    if not np.isfinite(variances).all() or np.any(variances <= 0):
        raise StatisticalRefusal("unavailable", "Undefined max-t studentizer")
    se = np.sqrt(variances / t_len)
    stat = (means - delta) / se
    idx = stationary_bootstrap_indices(t_len, resamples, block, np.random.default_rng(seed))
    boot = np.stack([(x[idx, j].mean(axis=1) - means[j]) / se[j] for j in range(n)], axis=1)  # B x N
    order = np.argsort(-stat, kind="stable")
    adjusted = np.empty(n)
    running = 0.0
    for k, j in enumerate(order):
        remaining = order[k:]
        max_null = boot[:, remaining].max(axis=1)
        running = max(running, (1 + np.sum(max_null >= stat[j])) / (resamples + 1))
        adjusted[j] = running
    return {"evidence_class": "diagnostic_only", "statistic": stat, "adjusted_p": adjusted, "resamples": resamples, "seed": seed, "block": block}


def effective_trials(correlation) -> dict:
    """Effective number of independent tests from the eigenvalues of a correlation matrix."""
    c = np.asarray(correlation, dtype=float)
    m = c.shape[0]
    eig = np.clip(np.linalg.eigvalsh(c), 0.0, None)
    li_ji = float(np.sum((eig >= 1.0) + (eig - np.floor(eig))))
    nyholt = float(1 + (m - 1) * (1 - np.var(eig, ddof=1) / m)) if m > 1 else 1.0
    return {"tests": m, "li_ji_2005": li_ji, "nyholt_2004": max(1.0, nyholt)}
