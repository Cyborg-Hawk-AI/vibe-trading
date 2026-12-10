"""Independent numerical cross-checks of statistical kernels (analytic limits and Monte Carlo).

Each kernel is compared with a calculation that shares none of its code: a brute-force
quadratic form, a closed-form population value, or a direct simulation of the estimator.
Tolerances are several Monte Carlo standard errors.
"""

import math

import numpy as np
import pytest
from scipy import signal as sps
from scipy import stats

from autotrader.stats import overfitting as O
from autotrader.stats.inference import stationary_bootstrap_indices
from autotrader.stats.returns import long_run_variance, sharpe_standard_error


def ar1(rho, n, rng, reps=None):
    shape = (reps, n) if reps else (n,)
    e = rng.normal(size=shape) * math.sqrt(1 - rho ** 2)
    e[..., 0] = rng.normal(size=shape[:-1]) if reps else rng.normal()
    return sps.lfilter([1.0], [1.0, -rho], e, axis=-1)


def test_bartlett_lrv_equals_brute_force_quadratic_form():
    # Bartlett LRV = (1/n) x_c' W x_c with W_ij = max(0, 1 - |i-j|/(L+1)).
    x = np.random.default_rng(0).normal(size=80)
    for lag in (0, 1, 3, 10):
        c = x - x.mean()
        i = np.arange(len(x))
        w = np.clip(1 - np.abs(i[:, None] - i[None, :]) / (lag + 1), 0, None)
        assert long_run_variance(x, lag) == pytest.approx(c @ w @ c / len(x), rel=1e-12)


@pytest.mark.parametrize("rho", [0.0, 0.3, -0.3])
def test_lrv_converges_to_analytic_ar1_value(rho):
    x = ar1(rho, 400_000, np.random.default_rng(1))
    assert long_run_variance(x, 60) == pytest.approx((1 + rho) / (1 - rho), rel=0.04)


@pytest.mark.parametrize("rho, mu", [(0.0, 0.1), (0.3, 0.1)])
def test_sharpe_se_matches_monte_carlo_dispersion(rho, mu):
    rng = np.random.default_rng(2)
    sims = ar1(rho, 1000, rng, reps=4000) + mu
    estimates = sims.mean(axis=1) / sims.std(axis=1, ddof=1)
    mc_sd = estimates.std(ddof=1)
    analytic = np.median([sharpe_standard_error(s, 20) for s in sims[:300]])
    assert analytic == pytest.approx(mc_sd, rel=0.08)


def test_expected_maximum_sharpe_matches_simulated_maximum():
    # E[max of N iid N(0, V)] versus the false-strategy approximation (accurate to a few % for N >= 10).
    rng = np.random.default_rng(3)
    for n_trials in (10, 100, 1000):
        simulated = rng.normal(0, 0.1, (20_000, n_trials)).max(axis=1).mean()
        assert O.expected_maximum_sharpe(n_trials, 0.01) == pytest.approx(simulated, rel=0.03)


def test_psr_is_uniform_under_its_null():
    # With true SR = SR*, PSR is asymptotically U(0,1): P(PSR > 0.95) ~= 0.05.
    rng = np.random.default_rng(4)
    sims = rng.normal(0.05, 1.0, (4000, 1000))
    sr = sims.mean(axis=1) / sims.std(axis=1, ddof=1)
    psr = np.array([O.probabilistic_sharpe_ratio(s, 0.05, 1000, 0.0, 3.0) for s in sr])
    assert np.mean(psr > 0.95) == pytest.approx(0.05, abs=3 * math.sqrt(0.0475 / 4000))
    assert stats.kstest(psr, "uniform").pvalue > 0.001


def test_stationary_bootstrap_block_law_and_variance_of_mean():
    rng = np.random.default_rng(5)
    idx = stationary_bootstrap_indices(5000, 200, 8.0, rng)
    breaks = np.mean(np.diff(idx, axis=1) != 1)              # P(new block) = 1/b (wrap rare)
    assert breaks == pytest.approx(1 / 8.0, rel=0.03)
    x = ar1(0.3, 20_000, np.random.default_rng(6))
    boot = x[stationary_bootstrap_indices(len(x), 2000, 30.0, np.random.default_rng(7))].mean(axis=1)
    # Var(mean*) -> LRV / n for b -> inf, b / n -> 0; analytic AR(1) LRV = (1+rho)/(1-rho).
    assert boot.var() * len(x) == pytest.approx(1.3 / 0.7, rel=0.15)
