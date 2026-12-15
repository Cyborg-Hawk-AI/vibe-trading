import numpy as np
import pytest

from autotrader.stats.returns import StatisticalRefusal, long_run_variance, sharpe_influence
from autotrader.stats.studentized import estimate_and_se, studentized_test


@pytest.mark.parametrize("estimand", ["mean", "sharpe"])
def test_studentizer_matches_independent_scalar_reference(estimand):
    x = np.random.default_rng(45).normal(0.2, 1, (3, 252))
    estimate, scale = estimate_and_se(x, estimand, 3)
    psi = x if estimand == "mean" else [sharpe_influence(row) for row in x]
    expected = x.mean(axis=1)
    if estimand == "sharpe":
        expected /= x.std(axis=1)
    assert estimate == pytest.approx(expected)
    assert scale == pytest.approx([np.sqrt(long_run_variance(row, 3) / 252) for row in psi])


def test_studentized_inversion_and_degenerate_refusal():
    x = np.random.default_rng(42).normal(0.2, 1, 252)
    fit = studentized_test(x, "mean", 0.0, seed=9)
    assert fit == studentized_test(x, "mean", 0.0, seed=9)
    assert (fit["p_value"] <= 0.05) == (fit["one_sided_lower"] > 0)
    assert fit["mean_block"] == 14 and fit["bandwidth"] == 3
    assert fit["ci"][0] < fit["one_sided_lower"] < fit["ci"][1]
    with pytest.raises(StatisticalRefusal):
        studentized_test(np.ones(252), "sharpe", 0.0, seed=9)
