"""Deterministic Phase 1C.5 tests: estimators, refusals, max-t equivalence, screen, governance."""

from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
import pytest

from autotrader.research_dev.phase1c5 import alpha, common, eligibility, evaluate, governance, multiplicity, prereg, selection
from autotrader.research_registration import register_plan


# ---------------------------------------------------------------- A
def _factor_data(n=252, seed=3):
    g = np.random.default_rng(seed)
    f = g.standard_normal((n, 3))
    y = 0.1 + f @ np.array([1.0, .5, -.3]) + .5 * g.standard_normal(n)
    return y, f


def test_alpha_batch_matches_statsmodels_style_ols():
    y, f = _factor_data()
    x = np.column_stack([np.ones(len(y)), f])
    coef, *_ = np.linalg.lstsq(x, y, rcond=None)
    e = y - x @ coef
    iid_se = math.sqrt(e @ e / (len(y) - 4) * np.linalg.inv(x.T @ x)[0, 0])
    out = alpha.batch_alpha(y[None], f[None])
    assert out["OLS_IID"][0][0] == pytest.approx(coef[0], abs=1e-12)
    assert out["OLS_IID"][1][0] == pytest.approx(iid_se, rel=1e-10)
    # HC0 from the sandwich formula
    inv = np.linalg.inv(x.T @ x)
    hc0 = inv @ (x.T * e**2) @ x @ inv
    assert out["HC0_N"][1][0] == pytest.approx(math.sqrt(hc0[0, 0]), rel=1e-8)


def test_alpha_single_and_refusals():
    y, f = _factor_data()
    r = alpha.single_alpha(y, f)
    assert r["ci"][0] < r["alpha"] < r["ci"][1]
    y2 = y.copy()
    y2[5] = np.nan
    with pytest.raises(alpha.AlphaRefusal, match="Missing"):
        alpha.single_alpha(y2, f)
    with pytest.raises(alpha.AlphaRefusal, match="Rank|ill"):
        alpha.single_alpha(y, np.column_stack([f[:, 0], f[:, 0], f[:, 1]]))
    with pytest.raises(alpha.AlphaRefusal, match="Too few"):
        alpha.single_alpha(y[:30], f[:30])
    ts = pd.date_range("2019-01-01", periods=len(y), freq="D", tz="UTC")
    with pytest.raises(alpha.AlphaRefusal, match="timestamps"):
        alpha.single_alpha(y, f, y_times=ts, f_times=ts + pd.Timedelta(days=1))
    with pytest.raises(alpha.AlphaRefusal, match="lengths"):
        alpha.single_alpha(y[:-1], f)


# ---------------------------------------------------------------- B
def test_maxt_count_matrix_equals_explicit_gather():
    g = np.random.default_rng(1)
    x = g.standard_normal((252, 12))
    n, K = x.shape
    b = math.ceil(n ** (1 / 3))
    m = n // b
    res = multiplicity.maxt_mbb(x, np.random.default_rng(5), resamples=49)
    cs = np.vstack([np.zeros((1, K)), np.cumsum(x, 0)])
    obm = (cs[b:] - cs[:-b]) / b
    st = np.random.default_rng(5).integers(0, n - b + 1, size=(49, m))
    sel = obm[st]
    ref = math.sqrt(m * b) * (sel.mean(1) - obm.mean(0)) / np.sqrt(b * sel.var(1, ddof=1))
    assert res["block"] == b and res["blocks"] == m
    # step-down with the reference resamples
    t, rej = res["t"], np.zeros(K, bool)
    while True:
        crit = np.quantile(ref[:, ~rej].max(1), .95, method="higher") if (~rej).any() else np.inf
        new = ~rej & (t > crit)
        if not new.any():
            break
        rej |= new
    assert (rej == res["reject"]).all()


def test_maxt_detects_large_effect_and_is_deterministic():
    g = np.random.default_rng(2)
    x = g.standard_normal((500, 8))
    x[:, 0] += 0.5
    a = multiplicity.maxt_mbb(x, np.random.default_rng(9))
    b = multiplicity.maxt_mbb(x, np.random.default_rng(9))
    assert a["reject"][0] and (a["reject"] == b["reject"]).all()
    with pytest.raises(ValueError):
        multiplicity.maxt_mbb(np.full((100, 3), np.nan), g)


def test_family_data_structure():
    x = multiplicity.family_data(20, 2000, .5, 4, .3, np.random.default_rng(0))
    assert x.shape == (2000, 20)
    assert x[:, :4].mean() > x[:, 4:].mean() + .2
    c = np.corrcoef(x[:, 4:].T)
    assert abs(c[np.triu_indices(16, 1)].mean() - .5) < .05


def test_procedures_use_frozen_corrections():
    x = multiplicity.family_data(10, 252, 0, 2, 1.0, np.random.default_rng(4))
    out = multiplicity.procedures(x, np.random.default_rng(1), with_maxt=False)
    assert set(out) == {"BONF_D2", "HOLM_D2", "BH_D2", "BY_D2"}
    assert out["HOLM_D2"].sum() >= out["BONF_D2"].sum()
    assert out["BH_D2"].sum() >= out["BY_D2"].sum()


# ---------------------------------------------------------------- C
def test_selection_returns_and_holdout_split():
    g = np.random.default_rng(0)
    x = selection.returns(30, 5000, 0, "overlap5", 0.0, g)
    assert abs(x.var() - 1) < .05
    r = selection.one_dataset(20, 0, "ar_pos", .3, np.random.default_rng(1), with_maxt=False)
    assert {"NAIVE", "HOLDOUT", "REUSE5", "pick"} <= set(r)


# ---------------------------------------------------------------- D
def _series(n=252, seed=0, phi=0.0):
    g = np.random.default_rng(seed)
    e = g.standard_normal(n + 200)
    x = np.zeros_like(e)
    for t in range(1, len(e)):
        x[t] = phi * x[t - 1] + e[t]
    ts = pd.date_range("2019-01-01", periods=n, freq="D", tz="UTC")
    return x[200:] * .01, ts


def test_screen_accepts_white_noise_and_refuses_violations():
    x, ts = _series()
    assert eligibility.screen(x, ts, estimand="mean", frequency="D")["eligible"]
    y, _ = _series(phi=.97)
    r = eligibility.screen(y, ts, estimand="mean", frequency="D")
    assert not r["eligible"] and any("persistence" in s for s in r["reasons"])
    z = x.copy()
    z[3] = np.nan
    assert not eligibility.screen(z, ts, estimand="mean", frequency="D")["eligible"]
    gap = ts.delete(10)
    assert not eligibility.screen(x[:-1], gap, estimand="mean", frequency="D")["eligible"]
    naive = pd.date_range("2019-01-01", periods=252, freq="D")
    assert not eligibility.screen(x, naive, estimand="mean", frequency="D")["eligible"]
    x3, ts3 = _series(n=300)
    r3 = eligibility.screen(x3, ts3, estimand="mean", frequency="D")
    assert not r3["eligible"] and "exploratory" in r3["reasons"][0]
    heavy = np.random.default_rng(1).standard_t(2.1, 252) * .01
    assert not eligibility.screen(heavy, ts, estimand="sharpe", frequency="D")["eligible"]


def test_hill_index_recovers_pareto_tail():
    g = np.random.default_rng(0)
    x = (g.pareto(3.0, (200, 4000)) + 1) * g.choice([-1, 1], (200, 4000))
    assert 2.4 < np.median(eligibility.hill_index(x)) < 3.6


# ---------------------------------------------------------------- E
def _envelope(method="D2_MEAN", max_evaluations=5):
    item = dict.fromkeys(("hypothesis_id", "economic_thesis", "estimand", "null", "alternative",
                          "feature_availability", "model", "parameter_space", "horizon", "multiplicity_family",
                          "power_analysis", "benchmark", "cost_assumptions", "validation", "invalidation"),
                         "synthetic")
    return register_plan(dict(item, version=1, meaningful_effect=.01, dataset_identity="synthetic",
                              window={"start": "2019-01-01T00:00:00Z", "end": "2020-01-01T00:00:00Z"},
                              statistical_method=method, max_evaluations=max_evaluations,
                              qualification="diagnostic_only"))


def test_registry_cannot_self_qualify():
    assert not any(c.status == "qualified" for c in governance.REGISTRY)
    with pytest.raises(ValueError, match="qualified requires"):
        governance.Capability("X", "f", "mean", "qualified", "-", "-", "-", "-", "-")
    ids = [c.method_id for c in governance.REGISTRY]
    assert len(ids) == len(set(ids))
    json.dumps(governance.registry_document())


def test_request_validation_is_fail_closed(tmp_path):
    x, ts = _series()
    kw = dict(values=x, timestamps=ts, frequency="D", evaluations_used=1)
    ok = governance.request_validation(_envelope(), **kw)
    assert ok["accepted"] and ok["label"] == "exploratory"
    tampered = _envelope()
    tampered["registration"] = dict(tampered["registration"], benchmark="changed")
    assert governance.request_validation(tampered, **kw)["label"] == "refused"
    late = pd.date_range("2023-10-01", periods=252, freq="D", tz="UTC")
    assert governance.request_validation(_envelope(), **dict(kw, timestamps=late))["label"] == "refused"
    for m in ("MAXT_MBB", "NAIVE_SELECTION", "UNKNOWN_METHOD"):
        assert governance.request_validation(_envelope(m), **kw)["label"] == "refused"
    assert governance.request_validation(_envelope(max_evaluations=1), **dict(kw, evaluations_used=2))["label"] == "refused"
    y, _ = _series(phi=.97)
    assert governance.request_validation(_envelope(), **dict(kw, values=y))["label"] == "refused"
    led = governance.HoldoutLedger(tmp_path / "holdout.json")
    assert governance.request_validation(_envelope("HOLDOUT"), **kw)["label"] == "refused"  # no ledger
    assert governance.request_validation(_envelope("HOLDOUT"), **kw, holdout=led)["accepted"]
    again = governance.HoldoutLedger(tmp_path / "holdout.json")
    assert governance.request_validation(_envelope("HOLDOUT"), **kw, holdout=again)["label"] == "refused"


# ---------------------------------------------------------------- evidence integrity
def test_results_bound_to_preregistration():
    for name in ("alpha", "tail", "family", "selection", "eligibility"):
        doc = json.loads((common.RESULTS / f"{name}.json").read_text())
        assert doc["prereg_digest"] == prereg.digest(), name
    ev = json.loads((common.RESULTS / "evaluation.json").read_text())
    assert ev["prereg_digest"] == prereg.digest()
    assert ev["alpha"] == evaluate.alpha() and ev["family"] == evaluate.family()
    led = json.loads((common.RESULTS / "cpu_ledger.json").read_text())
    assert led["cpu_seconds_used"] <= prereg.BUDGET["stop_new_jobs_above"]
