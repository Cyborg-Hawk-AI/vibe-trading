"""PC-M6-001 engine: known answers on synthetic data only (no snapshot, no founder-only data)."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from autotrader.phase3 import crypto_m6 as M, crypto_m6_run as R

SYMS = ["BTC/USD", "ETH/USD"] + [f"A{i:02d}/USD" for i in range(20)] + ["USDT/USD"]


def synthetic(T=1095, seed=1, drop=None, delist=None):
    g = np.random.default_rng(seed)
    days = pd.date_range("2021-01-01", periods=T, freq="D", tz="UTC")
    rows = []
    for j, s in enumerate(SYMS):
        r = g.normal(0.0005 if s != "USDT/USD" else 0, 0.04 if s != "USDT/USD" else 1e-4, T)
        close = 100 * np.exp(np.cumsum(r))
        opn = np.r_[100, close[:-1]]
        for t in range(T):
            if (drop and (s, t) in drop) or (delist and s == delist[0] and t >= delist[1]):
                continue
            rows.append({"symbol": s, "ts": days[t], "open": opn[t], "close": close[t], "volume": 1e4 / close[t] * 1e3,
                         "vwap": close[t]})
    return pd.DataFrame(rows)


def test_registration_is_deterministic_and_counts_every_configuration():
    a, b = M.registration(), M.registration()
    assert a == b and len(a["hypotheses"]) == 60 and a["registration"]["registration"]["max_evaluations"] == 61
    assert "USDT/USD" in a["stablecoins_excluded"]


def test_panel_excludes_stablecoins_and_refuses_duplicates():
    f = synthetic(T=50)
    p = M.panel_from_frame(f)
    assert "USDT/USD" not in p.symbols and len(p.symbols) == 22
    with pytest.raises(ValueError):
        M.panel_from_frame(pd.concat([f, f.iloc[:1]]))


def test_signals_use_only_past_closes():
    p = M.panel_from_frame(synthetic(T=400))
    feat = M.features(p)
    cfg = {"signal": "sma", "lookback": 20, "vol_target": 0.5, "horizon": 1}
    fixed, k = M.cost_rates(p, feat)
    for cut in (100, 250, 399):
        assert R.leakage_check(p, feat, cfg, fixed, k, cut, seed=cut)


def test_constant_prices_give_zero_gross_and_costs_only_on_trades():
    f = synthetic(T=300)
    f["open"] = f["close"] = 50.0
    p = M.panel_from_frame(f)
    feat = M.features(p)
    feat["sigma"][:] = 0.5  # constant prices have zero volatility; give the cost model a finite sigma
    fixed, k = M.cost_rates(p, feat)
    w = M.targets(p, feat, M.signal(p, "long", 1), 0.0)
    sim = M.simulate(p, w, 7, fixed, k)
    assert np.allclose(sim["gross"], 0) and sim["net"][0] < 0 and np.allclose(sim["net"][1:7], 0)
    assert abs(sim["turnover"][0] - 1.0) < 1e-9


def test_missing_next_open_forces_exit_at_last_close_without_fill():
    f = synthetic(T=400, delist=("A05/USD", 300))
    p = M.panel_from_frame(f)
    feat = M.features(p)
    fixed, k = M.cost_rates(p, feat)
    w = M.targets(p, feat, M.signal(p, "long", 1), 0.0)
    sim = M.simulate(p, w, 7, fixed, k)
    assert sim["forced_exits"] >= 1
    a = p.symbols.index("A05/USD")
    assert (w[300:, a] == 0).all()


def test_full_protocol_on_synthetic_noise_finds_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "MC_RESAMPLES", 200)
    monkeypatch.setattr(M, "RANDOM_CONTROLS", 3)
    monkeypatch.setattr(M, "PERTURBATIONS", 2)
    reg = tmp_path / "reg.json"
    reg.write_text(json.dumps(M.registration()))
    out = R.run(None, reg, tmp_path / "out", frame=synthetic(seed=7))
    assert out["trials_counted"] == 61
    assert out["status_counts"].get("EXPLORATORY_PROMISING", 0) == 0     # pure noise: nothing may pass
    assert not any(c["dossier"]["leakage_check_failed"] for c in out["candidates"].values())


def test_run_refuses_an_edited_registration(tmp_path):
    reg = json.loads(json.dumps(M.registration()))   # copy: registration() shares module-level GRID
    reg["grid"]["lookback"].append(320)
    (tmp_path / "reg.json").write_text(json.dumps(reg))
    with pytest.raises(SystemExit, match="differs"):
        R.run(None, tmp_path / "reg.json", tmp_path / "out", frame=synthetic(T=50))


def test_jensen_alpha_matches_the_development_ewc_t_rule_at_a_tabled_n():
    from autotrader.research_dev.phase1c5 import alpha as dev
    g = np.random.default_rng(3)
    f = g.normal(0, 1, (252, 1))
    y = 0.1 + 0.8 * f[:, 0] + g.normal(0, 1, 252)
    ours, ref = M.jensen_alpha(y, f), dev.single_alpha(y, f, rule="EWC_T")
    assert abs(ours["alpha_daily"] - ref["alpha"]) < 1e-12 and abs(ours["se"] - ref["se"]) < 1e-12


def test_zero_volume_asset_is_not_entered_and_impact_is_capped():
    f = synthetic(T=300)
    f.loc[f["symbol"] == "A03/USD", "volume"] = 0.0
    p = M.panel_from_frame(f)
    feat = M.features(p)
    fixed, k = M.cost_rates(p, feat)
    w = M.targets(p, feat, M.signal(p, "long", 1), 0.0)
    assert (w[:, p.symbols.index("A03/USD")] == 0).all()
    assert np.isinf(k[:, p.symbols.index("A03/USD")][40:]).all()
    assert M._impact(np.array([np.inf, 1e-3, np.inf]), np.array([5.0, 4.0, 0.0])).tolist() == [1.0, 2e-3, 0.0]
    assert np.isfinite(M.simulate(p, w, 1, fixed, k)["net"]).all()
