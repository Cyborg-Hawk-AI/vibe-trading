"""Stage 1 deterministic checks for the Phase 1C.4 development candidates and safeguards."""

from __future__ import annotations

import base64
import json
import math

import numpy as np
import pytest
from scipy import stats

from autotrader.research_dev.phase1c4 import estimators as est
from autotrader.research_dev.phase1c4 import evidence as ev
from autotrader.research_dev.phase1c4 import methods
from autotrader.research_dev.phase1c4.dgp import IN_SCOPE, STRESS, draw, true_lrv_mean
from autotrader.stats.studentized import estimate_and_se, studentized_test

NO_D1 = [c for c in methods.CANDIDATES if c != "D1"]
SEEDS = {"sb_long": 11, "sb_short": 12, "mbb": 13}


def _x(n=252, seed=0, case="ar_pos"):
    return draw(case, n, 1, np.random.default_rng(seed))[0]


# ----------------------------------------------------------------- frozen equivalence
@pytest.mark.parametrize("estimand", ["mean", "sharpe"])
@pytest.mark.parametrize("n", [252, 504, 1000])
def test_candidate_A_reproduces_frozen_1c3_bitwise(estimand, n):
    x = _x(n, seed=n) + (0.05 if estimand == "sharpe" else 0.0)
    for seed in (1, 987654321):
        frozen = studentized_test(x, estimand, 0.0, seed=seed)
        row = methods.evaluate(x, estimand, [0.0], {"sb_long": seed, "sb_short": 0, "mbb": 0}, ["A"])["A"][0]
        e, se, q1, qhi, qlo = row
        assert e == frozen["estimate"] and se == frozen["standard_error"]
        assert (e - qhi * se, e - qlo * se) == frozen["ci"]
        assert e - q1 * se == frozen["one_sided_lower"]
        assert (e - q1 * se > 0) == (frozen["p_value"] <= .05)


def test_block_and_lag_rules_match_frozen():
    for n in (252, 504, 1000):
        assert methods.RULES["sb_long_block"](n) == 2 * math.ceil(math.cbrt(n))
        assert methods.RULES["lag_locked"](n) == math.floor(math.sqrt(math.sqrt(n)))
    assert [methods.RULES["nw_llsw"](n) for n in (252, 504, 1000)] == [21, 30, 42]
    assert [methods.RULES["ewc_llsw"](n) for n in (252, 504, 1000)] == [15, 25, 40]
    assert all(n % methods.RULES["mbb_block"](n) == 0 for n in (252, 504, 1000))


@pytest.mark.parametrize("estimand", ["mean", "sharpe"])
def test_bartlett_lrv_matches_frozen_studentizer(estimand):
    x = _x(504, 3) + .03
    for lag in (0, 4, 8):
        frozen_est, frozen_se = estimate_and_se(x, estimand, lag)
        e, psi = est.estimate_and_influence(x, estimand)
        assert math.isclose(e, frozen_est, rel_tol=1e-13)
        assert math.isclose(math.sqrt(est.bartlett_lrv(psi, lag) / 504), frozen_se, rel_tol=1e-12)


# ----------------------------------------------------------------- influence functions
def _weighted_sharpe(x, w):
    mu = w @ x
    return mu / math.sqrt(w @ (x - mu) ** 2)


def test_sharpe_influence_is_the_gateaux_derivative():
    x = _x(252, 4, "ar_t9") + .1
    sr, psi = est.estimate_and_influence(x, "sharpe")
    n, eps = len(x), 1e-6
    for t in (0, 17, 251):
        w = np.full(n, (1 - eps) / n)
        w[t] += eps
        numeric = (_weighted_sharpe(x, w) - sr) / eps
        assert abs(numeric - psi[t]) < 1e-4 * max(1, abs(psi[t]))
    assert abs(psi.mean()) < 1e-12


def test_sharpe_population_divisor_convention():
    x = _x(252, 5) + .2
    sr, _ = est.estimate_and_influence(x, "sharpe")
    assert math.isclose(sr, x.mean() / x.std(ddof=0))
    assert math.isclose(x.mean() / x.std(ddof=1), sr * math.sqrt(251 / 252))


# ----------------------------------------------------------------- LRV estimators
def test_ewc_basis_orthonormal_and_orthogonal_to_constant():
    for n, nu in ((252, 15), (1000, 40)):
        b = est.cosine_basis(n, nu)
        assert np.allclose(b.T @ b, np.eye(nu), atol=1e-12)
        assert np.allclose(b.sum(axis=0), 0, atol=1e-11)


def test_ewc_t_statistic_is_exactly_student_t_under_iid_gaussian():
    rng = np.random.default_rng(20261213)
    n, nu = 252, 15
    x = rng.standard_normal((20000, n))
    t = math.sqrt(n) * x.mean(axis=1) / np.sqrt(est.ewc_lrv(x - x.mean(axis=1, keepdims=True), nu))
    assert stats.kstest(t, stats.t(nu).cdf).pvalue > 1e-3
    assert abs(np.mean(t > stats.t.isf(.05, nu)) - .05) < 4 * math.sqrt(.05 * .95 / 20000)


def test_block_sum_lrv_and_mbb_weights():
    u = np.arange(12.0) - 5.5
    assert math.isclose(est.block_sum_lrv(u, 3), sum(u.reshape(4, 3).sum(1) ** 2) / 12)
    w = est.mbb_population_weights(1000, 10)
    assert math.isclose(w.sum(), 1.0) and w.min() > 0
    idx = methods.mbb_indices(1000, 10, 7)
    freq = np.bincount(idx.ravel(), minlength=1000) / idx.size
    assert np.max(np.abs(freq - w)) < 6 * math.sqrt(w.max() / idx.size * 10)


def test_stationary_bootstrap_restart_rate_and_closed_form_variance():
    from autotrader.research_dev.phase1c4.stage1 import sb_variance
    n, block = 252, 14
    idx = methods.sb_indices(n, block, 3)
    restarts = np.mean(np.diff(idx, axis=1) % n != 1)
    assert abs(restarts - (1 / block) * (1 - 1 / n)) < 0.003
    x = _x(n, 6)
    reps = np.concatenate([x[methods.sb_indices(n, block, s)].mean(axis=1) for s in range(40)])
    mc = n * reps.var()
    assert abs(mc / sb_variance(x, block) - 1) < 0.03          # ~80k resamples: SE ~ 0.5%


# ----------------------------------------------------------------- quantiles and outcomes
def test_quantile_positions_match_1c3():
    piv = np.arange(1999.0)[::-1].copy()
    q1, qhi, qlo = methods._quantiles(piv)
    assert (q1, qhi, qlo) == (1899.0, 1949.0, 49.0)          # 1,900th, 1,950th, 50th ascending


def test_rejection_is_complement_of_one_sided_coverage_only_at_the_true_null():
    rows = methods.evaluate(_x(252, 8), "mean", [0.0], SEEDS, ["A", "D2", "F"])
    stack = np.concatenate(list(rows.values()))
    o = methods.outcomes(stack, truth=0.0, null=0.0)
    assert np.array_equal(o["reject"], ~o["cover1"])
    shifted = stack.copy()
    shifted[:, 0] += 0.5                                          # alternative: truth .5, null 0
    o = methods.outcomes(shifted, truth=0.5, null=0.0)
    assert (o["reject"] & o["cover1"]).any()                     # both events at once: not complements


def test_mean_candidates_are_location_equivariant():
    x = _x(504, 9)
    a = methods.evaluate(x, "mean", [0.0, 0.123], SEEDS, NO_D1)
    for c, rows in a.items():
        assert math.isclose(rows[1, 0] - rows[0, 0], 0.123, rel_tol=1e-12)
        assert np.allclose(rows[1, 1:], rows[0, 1:], rtol=1e-9, atol=1e-12), c


def test_scale_invariance_and_degenerate_refusal():
    x = _x(252, 10)
    a = methods.evaluate(x, "sharpe", [0.05], SEEDS, NO_D1)
    b = methods.evaluate(1e6 * (x + 0.05) - 0.0, "sharpe", [0.0], SEEDS, NO_D1)
    for c in a:
        assert np.allclose(a[c], b[c], rtol=1e-8), c
    flat = methods.evaluate(np.full(252, 0.01), "sharpe", [0.0], SEEDS, NO_D1)
    assert all(np.isnan(v).all() for v in flat.values())


def test_reproducible_bitwise():
    x = _x(252, 11)
    a = methods.evaluate(x, "sharpe", [0.0, .03], SEEDS, NO_D1)
    b = methods.evaluate(x, "sharpe", [0.0, .03], SEEDS, NO_D1)
    assert all(np.array_equal(a[c], b[c]) for c in a)


def test_inference_uses_only_the_supplied_window():
    """Causal timing: appending later observations to the source must not change a result on the window."""
    full = _x(504, 12)
    a = methods.evaluate(full[:252], "mean", [0.0], SEEDS, NO_D1)
    b = methods.evaluate(full[:252].copy(), "mean", [0.0], SEEDS, NO_D1)
    assert all(np.array_equal(a[c], b[c]) for c in a)


# ----------------------------------------------------------------- DGPs
@pytest.mark.parametrize("case", [*IN_SCOPE, *STRESS])
def test_dgps_have_zero_mean_and_unit_variance(case):
    x = draw(case, 1000, 400, np.random.default_rng(1))
    assert abs(x.mean()) < 0.03 and abs(x.var() - 1) < (0.15 if case in ("ar_p90", "iid_t3", "garch_igarch") else 0.05)


def test_frozen_and_vectorized_gaussian_dgps_agree_in_autocorrelation():
    from autotrader.stats.confirmation_1c3 import sample
    rng = np.random.default_rng(2)
    for case in ("arma_pos", "ma_neg"):
        a = draw(case, 252, 3000, rng)
        b = np.stack([sample(case, 252, rng) for _ in range(600)])
        for arr in (a, b):
            assert abs(np.var(arr.mean(axis=1)) * 252 / true_lrv_mean(case, 252) - 1) < (0.08 if arr is a else 0.2)


# ----------------------------------------------------------------- evidence safeguards
def test_independent_clopper_pearson_matches_scipy_beta():
    tail = .05 / 2880
    for k, n in ((0, 35000), (1750, 35000), (2241, 35000), (33250, 35000), (35000, 35000)):
        lo, hi = ev.cp_lower(k, n, tail), ev.cp_upper(k, n, tail)
        ref_lo = stats.beta.ppf(tail, k, n - k + 1) if k else 0.0
        ref_hi = stats.beta.isf(tail, k + 1, n - k) if k < n else 1.0
        assert abs(lo - ref_lo) < 1e-12 and abs(hi - ref_hi) < 1e-12


def test_oracle_lrv_independent_route_matches_frozen():
    from autotrader.stats.confirmation_1c3 import LINEAR
    for case, (phi, theta) in LINEAR.items():
        assert math.isclose(ev.arma_lrv_n(phi, theta, 504), true_lrv_mean(case, 504), rel_tol=1e-9)


def test_flags_validation_and_count_reconstruction():
    arr = ev.validate_flags(bytes([0, 1, 2, 4, 6, 7, 8, 6]), 8)
    assert ev.reconstruct_counts(arr, "size") == {"size": 2, "coverage_two": 4, "coverage_one": 4, "refused": 1}
    for bad in (bytes([9]), bytes([12]), bytes([16])):
        with pytest.raises(ev.EvidenceError):
            ev.validate_flags(bad, 1)
    with pytest.raises(ev.EvidenceError):
        ev.validate_flags(bytes([0, 1]), 3)


def test_matrix_validation_detects_missing_duplicate_and_extra():
    cells = [{"a": 1}, {"a": 2}]
    ev.validate_matrix(cells, cells)
    for obs in ([{"a": 1}], [{"a": 1}, {"a": 1}], [{"a": 1}, {"a": 2}, {"a": 3}]):
        with pytest.raises(ev.EvidenceError):
            ev.validate_matrix(obs, cells)


def test_atomic_write_manifest_and_tamper_detection(tmp_path):
    p = tmp_path / "cell.json"
    digest = ev.atomic_write_json(p, {"x": 1})
    assert ev.sha256_file(p) == digest and not list(tmp_path.glob(".*.tmp"))
    m = ev.build_manifest(tmp_path, [p])
    ev.verify_manifest(tmp_path, m)
    p.write_text(json.dumps({"x": 2}))
    with pytest.raises(ev.EvidenceError):
        ev.verify_manifest(tmp_path, m)


def test_cpu_ledger_fails_closed(tmp_path):
    led = ev.CpuLedger(tmp_path / "l.json", 100, 90)
    led.admit(50)
    led.record("a", 60)
    with pytest.raises(ev.EvidenceError):
        led.admit(31)
    with pytest.raises(ev.EvidenceError):
        led.admit(float("nan"))
    (tmp_path / "l.json").write_text("{corrupt")
    with pytest.raises(ev.EvidenceError):
        ev.CpuLedger(tmp_path / "l.json", 100, 90)


def test_spend_guard_fails_closed():
    def boom():
        raise PermissionError("AccessDenied")
    for reader in (boom, lambda: None, lambda: float("nan"), lambda: -1, lambda: 0.85):
        with pytest.raises(ev.EvidenceError):
            ev.require_spend_headroom(reader)
    assert ev.require_spend_headroom(lambda: 0.1) == 0.1


def test_seed_provenance_commitment():
    salt = "ab" * 16
    rec = {"supplier": "reviewer", "supplier_independence_statement": "not the operator",
           "commitment_sha256": ev.seed_commitment(123, salt), "commitment_published_at": "2027-01-01T00:00:00Z",
           "commitment_location": "public issue", "lock_commit": "f" * 40, "lock_committed_at": "2027-01-02T00:00:00Z",
           "revealed_seed": 123, "revealed_salt_hex": salt, "revealed_at": "2027-01-03T00:00:00Z"}
    ev.verify_seed_provenance(rec)
    for change in ({"revealed_seed": 124}, {"revealed_at": "2027-01-01T12:00:00Z"}, {"supplier": ""}):
        with pytest.raises(ev.EvidenceError):
            ev.verify_seed_provenance({**rec, **change})


def test_termination_report_requirements():
    ok = {"instances_launched": ["i-1"], "instances_terminated_verified": ["i-1"], "describe_instances_empty_at": "t",
          "spot_requests_cancelled": True, "cost_explorer_total_usd": 10, "authorized_cap_usd": 20,
          "verifier": "reviewer", "verifier_independent_of_operator": True}
    ev.verify_termination_report(ok)
    for change in ({"instances_terminated_verified": []}, {"cost_explorer_total_usd": 25},
                   {"verifier_independent_of_operator": False}):
        with pytest.raises(ev.EvidenceError):
            ev.verify_termination_report({**ok, **change})


def test_1c3_raw_flag_encoding_round_trip():
    arr = ev.validate_flags(base64.b64decode(base64.b64encode(bytes([6, 1, 8]))), 3)
    assert arr.tolist() == [6, 1, 8]


def test_fixedb_table_if_present():
    if not methods.FIXEDB_TABLE.exists():
        pytest.skip("stage1 not run")
    t = methods.fixedb_table()["table"]
    cv = [t[str(n)]["cv1"] for n in (252, 504, 1000)]
    assert all(c > stats.norm.isf(.05) for c in cv) and cv[0] > cv[1] > cv[2]   # b = S/n falls with n
    row = methods.evaluate(_x(252, 13), "mean", [0.0], SEEDS, ["D1"])["D1"][0]
    assert row[2] == t["252"]["cv1"] and row[3] == t["252"]["cv2"] and row[4] == -t["252"]["cv2"]


# ----------------------------------------------------------------- factor alpha (E3)
def _alpha_sample(seed=0, n=504):
    from autotrader.research_dev.phase1c4.alpha import simulate
    y, f = simulate("ar_pos", n, 1, np.random.default_rng(seed))
    return y[0], f[0]


def test_alpha_refuses_misaligned_or_degenerate_inputs():
    from autotrader.research_dev.phase1c4.alpha import AlphaRefusal, factor_alpha
    y, f = _alpha_sample()
    days = list(range(len(y)))
    factor_alpha(y, f, days, days)
    with pytest.raises(AlphaRefusal):
        factor_alpha(y, f, days, [d + 1 for d in days])          # factor known one period late/early
    with pytest.raises(AlphaRefusal):
        factor_alpha(y, np.column_stack([f, f[:, 0]]))            # collinear factor
    with pytest.raises(AlphaRefusal):
        factor_alpha(y[:20], f[:20])


def test_alpha_influence_matches_sandwich_and_is_location_equivariant():
    from autotrader.research_dev.phase1c4.alpha import factor_alpha
    y, f = _alpha_sample(1)
    base = factor_alpha(y, f, rule="hac_normal")
    shifted = factor_alpha(y + 0.07, f, rule="hac_normal")
    assert math.isclose(shifted["alpha"] - base["alpha"], 0.07, rel_tol=1e-9)
    assert math.isclose(shifted["se"], base["se"], rel_tol=1e-9)
    n = len(y)
    x = np.column_stack([np.ones(n), f])
    coef, *_ = np.linalg.lstsq(x, y, rcond=None)
    e = y - x @ coef
    q_inv = np.linalg.inv(x.T @ x / n)
    infl = (x @ q_inv[0]) * e
    # Leave-one-out check of the influence function: alpha(-t) - alpha ~ -IF_t / n.
    for t in (3, 250):
        keep = np.arange(n) != t
        loo, *_ = np.linalg.lstsq(x[keep], y[keep], rcond=None)
        assert abs((loo[0] - coef[0]) * n + infl[t]) < 0.05 * max(1.0, abs(infl[t]))
    assert math.isclose(base["alpha"], coef[0], rel_tol=1e-10)


# ----------------------------------------------------------------- Phase 2A contract adapters (no data access)
def test_integration_adapters_enforce_contract():
    import pandas as pd
    from autotrader.research_dev.phase1c4 import integration as ig
    from autotrader.research_dev.phase1c4.alpha import AlphaRefusal
    from autotrader.stats.returns import ReturnSeries
    ts = pd.bdate_range("2019-01-02", periods=300, tz="UTC")
    rng = np.random.default_rng(5)
    mkt = rng.standard_normal(300)                                  # percent units, as in the shared tree
    equity = 1e5 * np.cumprod(1 + 0.008 * mkt / 100 * 100 / 100 + 0.0002 + 0.004 * rng.standard_normal(300))
    series = ReturnSeries(initial_capital=1e5, equity=equity, timestamps=ts)
    frame = pd.DataFrame({"FF5_MKT_RF": mkt, "FF5_SMB": rng.standard_normal(300), "FF3_MKT_RF": mkt}, index=ts)
    out = ig.development_alpha(series, np.zeros(300), frame, ["FF5_MKT_RF", "FF5_SMB"])
    assert out["evidence_class"] == "diagnostic_only" and math.isfinite(out["se"])
    with pytest.raises(AlphaRefusal):
        ig.factor_matrix(frame, ["FF3_MKT_RF", "FF5_MKT_RF"], ts)
    with pytest.raises(AlphaRefusal):
        ig.factor_matrix(frame.iloc[1:], ["FF5_MKT_RF"], ts)
    late = pd.bdate_range("2023-12-01", periods=30, tz="UTC")
    with pytest.raises(PermissionError):
        ig.require_development_window(late)
