"""Workstream E: Probabilistic / Deflated Sharpe Ratio and Probability of Backtest Overfitting.

PSR and DSR follow Bailey & López de Prado (2012, 2014). They assume IID returns and
asymptotic normality of the Sharpe estimator; they are NOT dependence-robust. Sharpe
ratios are per period throughout. PBO follows Bailey, Borwein, López de Prado & Zhu
(2017) CSCV. PBO diagnoses selection overfitting only; it is not evidence of
profitability and does not replace chronological out-of-sample testing.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
from scipy import stats

from autotrader.stats.protocol import PROTOCOL
from autotrader.stats.returns import StatisticalRefusal, check_series

EULER_GAMMA = 0.5772156649015329
ASSUMPTIONS = "IID returns; asymptotic normality of the Sharpe estimator; not dependence-robust"


def moments(x) -> dict:
    x = np.asarray(x, dtype=float)
    return {"skew": float(stats.skew(x)), "kurtosis": float(stats.kurtosis(x, fisher=False))}


def probabilistic_sharpe_ratio(sharpe: float, sharpe_star: float, n: int, skew: float, kurtosis: float) -> float:
    """PSR = Phi((SR - SR*) sqrt(n - 1) / sqrt(1 - skew SR + (kurtosis - 1)/4 SR^2)); kurtosis non-excess."""
    variance = 1.0 - skew * sharpe + (kurtosis - 1.0) / 4.0 * sharpe ** 2
    if n < 2 or variance <= 0:
        raise StatisticalRefusal("assumption_violation", "PSR variance term is not positive")
    return float(stats.norm.cdf((sharpe - sharpe_star) * math.sqrt(n - 1) / math.sqrt(variance)))


def expected_maximum_sharpe(trials: float, sharpe_variance: float) -> float:
    """E[max SR] over N independent trials with cross-trial Sharpe variance V (false strategy theorem)."""
    if trials < 1 or sharpe_variance < 0:
        raise StatisticalRefusal("unavailable", "Trials must be >= 1 and variance non-negative")
    if trials == 1:
        return 0.0
    return math.sqrt(sharpe_variance) * ((1 - EULER_GAMMA) * stats.norm.ppf(1 - 1.0 / trials)
                                         + EULER_GAMMA * stats.norm.ppf(1 - 1.0 / (trials * math.e)))


def deflated_sharpe_ratio(selected_returns, trial_sharpes, trials: float) -> dict:
    """DSR of the selected strategy given the Sharpe ratios of the trials it was chosen from."""
    x = check_series(selected_returns)
    trial_sharpes = np.asarray(trial_sharpes, dtype=float)
    if len(trial_sharpes) < 2 or not np.isfinite(trial_sharpes).all():
        raise StatisticalRefusal("insufficient_evidence", "At least two finite trial Sharpe ratios are required")
    sharpe = float(np.mean(x) / np.std(x, ddof=1))
    variance = float(np.var(trial_sharpes, ddof=1))
    threshold = expected_maximum_sharpe(trials, variance)
    m = moments(x)
    return {"method": "deflated_sharpe_ratio", "sharpe": sharpe, "trials": trials, "trial_sharpe_variance": variance,
            "expected_max_sharpe": threshold, "n": len(x), **m,
            "dsr": probabilistic_sharpe_ratio(sharpe, threshold, len(x), m["skew"], m["kurtosis"]),
            "assumptions": ASSUMPTIONS}


def dsr_sensitivity(selected_returns, trial_sharpes, trial_counts: dict) -> dict:
    """DSR across defensible multiplicity assumptions (attempts, unique, completed, effective)."""
    out = {}
    for label, count in trial_counts.items():
        try:
            out[label] = deflated_sharpe_ratio(selected_returns, trial_sharpes, max(1.0, float(count)))["dsr"]
        except StatisticalRefusal as refusal:
            out[label] = refusal.status
    numeric = [v for v in out.values() if isinstance(v, float)]
    return {"by_assumption": out, "min_dsr": min(numeric) if numeric else None, "assumptions": ASSUMPTIONS}


def _rank_average(values: np.ndarray) -> np.ndarray:
    return stats.rankdata(values, method="average")


def probability_of_backtest_overfitting(matrix, *, blocks: int | None = None, max_combinations: int | None = None) -> dict:
    """CSCV PBO on an aligned T x N matrix of comparable per-period strategy returns."""
    config = PROTOCOL["methods"]["pbo"]
    blocks = config["blocks"] if blocks is None else blocks
    max_combinations = config["max_combinations"] if max_combinations is None else max_combinations
    m = np.asarray(matrix, dtype=float)
    if m.ndim != 2 or m.shape[1] < 2:
        raise StatisticalRefusal("unavailable", "PBO needs at least two strategies on one aligned grid")
    if not np.isfinite(m).all():
        raise StatisticalRefusal("unavailable", "Missing or invalid strategy results; refuse rather than impute")
    if blocks % 2 or blocks < 2:
        raise StatisticalRefusal("unavailable", "CSCV requires an even number of blocks")
    t_len, n = m.shape
    if t_len < blocks * 5:
        raise StatisticalRefusal("insufficient_evidence", "Fewer than five observations per CSCV block")
    if (m.std(axis=0) <= 0).any():
        raise StatisticalRefusal("unavailable", "Constant strategy return column")
    combos = math.comb(blocks, blocks // 2)
    if combos > max_combinations:
        raise StatisticalRefusal("unavailable", f"{combos} CSCV splits exceed the computational budget")
    parts = np.array_split(np.arange(t_len), blocks)
    logits, degradation, losses, ties, below = [], [], 0, 0, 0.0
    for chosen in itertools.combinations(range(blocks), blocks // 2):
        is_rows = np.concatenate([parts[i] for i in chosen])
        oos_rows = np.concatenate([parts[i] for i in range(blocks) if i not in chosen])
        scores = []
        for rows in (is_rows, oos_rows):
            sample = m[rows]
            scale = sample.std(axis=0, ddof=1)
            if not np.isfinite(scale).all() or np.any(scale <= 0):
                raise StatisticalRefusal("unavailable", "Undefined CSCV split score")
            score = sample.mean(axis=0) / scale
            if not np.isfinite(score).all():
                raise StatisticalRefusal("unavailable", "Undefined CSCV split score")
            scores.append(score)
        is_perf, oos_perf = scores
        best = np.flatnonzero(is_perf == is_perf.max())
        ties += len(best) > 1
        omega = _rank_average(oos_perf)[best] / (n + 1)
        logit = np.log(omega / (1 - omega))
        logits.append(float(np.mean(logit)))
        below += float(np.mean(logit <= 0))
        degradation.append((is_perf[best[0]], float(np.mean(oos_perf[best]))))
        losses += float(np.mean(oos_perf[best] < 0))
    logits = np.array(logits)
    pairs = np.array(degradation)
    slope = float(np.polyfit(pairs[:, 0], pairs[:, 1], 1)[0]) if np.ptp(pairs[:, 0]) > 0 else None
    return {"method": "pbo_cscv", "pbo": below / combos, "splits": combos, "blocks": blocks,
            "tie_policy": "equal_weight_is_winners_and_midrank_oos",
            "block_lengths": [len(part) for part in parts], "strategies": n, "observations": t_len, "median_logit": float(np.median(logits)),
            "probability_oos_loss": losses / combos, "degradation_slope": slope, "is_ties": ties,
            "interpretation": "selection-overfitting diagnostic only; not profitability evidence"}
