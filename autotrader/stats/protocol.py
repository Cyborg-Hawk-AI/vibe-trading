"""Phase 1C statistical protocol: predeclared, versioned and digest-bound.

Every statistical diagnostic binds to ``PROTOCOL_VERSION`` and ``protocol_digest()``.
Changing any value below is a new protocol version; results produced under one
version must never be re-evaluated against criteria chosen after observing them.
"""

from __future__ import annotations

import hashlib
import json

PROTOCOL_VERSION = "1C.2"

PROTOCOL = {
    "version": PROTOCOL_VERSION,
    "estimands": {
        "period_return": "r_t = E_t / E_{t-1} - 1 on the scored grid, E_0 = initial capital; net of fees, "
                         "slippage and financing already reflected in retained equity",
        "expected_net_return": "mu = E[r_t] per scored period (arithmetic)",
        "excess_return": "x_t = r_t - rf_t, rf_t = (1 + rf_annual) ** (1 / P) - 1",
        "benchmark_relative_return": "d_t = r_t - b_t on identical timestamps, capital and cost conventions",
        "trade_expectancy": "mean net round-trip PnL / initial capital; descriptive only (irregular sequence)",
        "sharpe": "SR = mean(x) / sd(x) per period (ddof=1)",
        "sortino": "mean(r - tau) / sqrt(mean(min(r - tau, 0) ** 2)), tau = rf_t (minimum acceptable return)",
        "drawdown": "1 - E_t / max(E_0..E_t), starting at initial capital",
        "annualization": {
            "periods_per_year": "P = observations per calendar year on the scored grid "
                                "(n / elapsed years between first and last scored mark, 365.25-day years)",
            "arithmetic": "mu * P",
            "geometric": "(E_n / E_0) ** (P / n) - 1 (realized compounded growth; never conflated with mu * P)",
            "volatility_iid_scaled": "sd * sqrt(P); labelled IID-scaled",
            "volatility_long_run": "sqrt(LRV * P), LRV = HAC long-run variance; required when dependence is present",
        },
    },
    "conventions": {"rf_annual": 0.0, "sharpe_units": "per scored period unless labelled annualized"},
    "hypotheses": {
        "positive_expected_return": "H0: E[r_t] <= delta vs H1: > delta",
        "benchmark_outperformance": "H0: E[d_t] <= delta vs H1: > delta (primary)",
        "risk_adjusted": "H0: SR_x <= SR0 vs H1: SR_x > SR0",
        "predictive_signal": "H0: signal timing carries no information about later returns "
                             "(circular block shift of the causal signal, strategy rerun)",
        "economic_viability": "H0: E[d_t] net of all costs <= economic threshold delta_econ",
    },
    "thresholds": {
        "alpha_one_sided": 0.05,
        "family_alpha": 0.05,
        "economic_delta_annual": [0.0, 0.02, 0.05],
        "sharpe0_annual": [0.0, 0.5],
        "default_economic_delta_annual": 0.02,
    },
    "methods": {
        "hac_mean_t": {"kernel": "bartlett", "bandwidth": "newey_west_1994: floor(4 * (n / 100) ** (2 / 9))",
                       "sensitivity_bandwidths": ["andrews_1991_ar1", "fixed:0", "fixed:2x"],
                       "reference": "t(n - 1)"},
        "stationary_bootstrap_mean": {"block_length": "politis_white_2004_patton_2009", "resamples": 999,
                                      "null": "recentred at delta", "ci": "percentile"},
        "hac_sharpe": {"influence": "psi = z - SR / 2 * (z ** 2 - 1)", "variance": "HAC LRV of psi / n"},
        "psr_dsr": {"assumption": "IID, asymptotic normality of SR (Mertens 2002 / Bailey & Lopez de Prado)"},
        "multiple_testing": ["bonferroni", "holm", "bh_prds_only", "by", "romano_wolf_stepdown_max_t"],
        "pbo": {"method": "CSCV", "blocks": 10, "max_combinations": 252},
    },
    "prerequisites": {
        "min_observations": 60,
        "min_effective_observations": 30,
        "max_abs_lag1_autocorrelation": 0.5,
        "max_nonfinite_fraction": 0.0,
        "min_variance": 1e-14,
        "insolvency": "any E_t <= 0 refuses return-based inference",
    },
    "calibration": {
        "nominal_alpha": 0.05,
        "nominal_coverage": 0.95,
        "size_upper": "alpha + 3 * sqrt(alpha * (1 - alpha) / R)",
        "size_conservative_flag": "alpha / 2 (reported, not failure)",
        "coverage_lower": "0.95 - 3 * sqrt(0.95 * 0.05 / R)",
        "power_agreement": "|power_sim - power_analytic| <= 3 * sqrt(p(1-p)/R) + 0.03 (IID Gaussian only)",
        "pbo_noise_mean": "|mean PBO - 0.5| <= 0.10",
        "pbo_planted_mean": "mean PBO <= 0.25",
        "replications": {"analytic": 2000, "bootstrap": 1000, "multiplicity": 1000, "dsr": 2000, "pbo": 200,
                          "signal": 300},
        "bootstrap_resamples_in_calibration": 499,
        "seeds": {"base": 20261209, "replicate_sets": [20261209, 1729, 31337]},
        "sample_sizes": [252, 504, 1000],
        "required_cases": ["iid_gaussian", "student_t5", "ar1_+0.3", "ar1_-0.3", "garch_0.05_0.90"],
        "stress_cases": ["ar1_+0.6", "n_126", "student_t3", "regime_switch", "nonstationary_drift"],
        "authority_rule": "a method is calibrated only inside every required case it passed; any required "
                          "failure makes the method unavailable for inferential authority in that domain",
    },
    "governance": {
        "statuses": ["completed", "unavailable", "insufficient_evidence", "assumption_violation",
                     "calibration_failure"],
        "research_family_required": True,
        "confirmation_required": "internal development folds are never external confirmation",
        "live_eligibility": "disabled",
        "external_validation": "disabled",
        "family_adjustment": "bonferroni over max(predeclared search budget, cumulative unique hypotheses)",
    },
    "amendments": [{
        "version": "1C.2",
        "supersedes": "1C.1",
        "observed": "1C.1 preliminary calibration: Bonferroni over the cumulative count of hypotheses tried "
                    "so far, applied when a sequential null search stops at its first p <= alpha, gave a "
                    "false-discovery rate of 0.157 (bound 0.064, R=2000). That procedure is not valid under "
                    "adaptive stopping and is withdrawn.",
        "change": "Governance family adjustment uses the predeclared search budget (or the cumulative unique "
                  "hypotheses if larger); an added required calibration cell measures that procedure. "
                  "This only tightens inference. No tolerance, replication count, case, seed or sample "
                  "size changed, and every 1C.1 failure remains recorded.",
    }],
}


def protocol_digest() -> str:
    return hashlib.sha256(json.dumps(PROTOCOL, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
