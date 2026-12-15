"""Phase 2A.0 targeted tests: zero-spend guard, economics, sufficiency, snapshots, model requirements, status."""

from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from autotrader import economics, model_requirements, phase2a_status, research_snapshot, sufficiency_plan as sp

REPO = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------- zero spend
@pytest.mark.parametrize("env,ok", [({}, True), ({"DATABENTO_BUDGET_USD": "10"}, False),
                                    ({"DATABENTO_BUDGET_USD": "10", "DATABENTO_CREDIT_CONFIRMED_USD": "5"}, False)])
def test_databento_zero_spend_guard_refuses_before_any_network(tmp_path, env, ok):
    if ok:
        pytest.skip("the default path builds public proposals over the network; covered by the refusal cases")
    run = subprocess.run([sys.executable, "-I", str(REPO / "ops/acquisition/build_proposals.py"), "--repo", str(REPO),
                          "--out", str(tmp_path)], capture_output=True, text=True,
                         env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **env}, timeout=120)
    assert run.returncode != 0 and "zero additional expenditure" in (run.stderr + run.stdout)
    assert not any(tmp_path.iterdir())


def test_operator_session_excludes_databento_by_default():
    text = (REPO / "ops/acquisition/operator-session.sh").read_text()
    order = text.split("ORDER=(")[1].split(")")[0]
    assert "databento" not in order
    assert "[databento]=databento-equities-b1" in text
    assert 'unset DATABENTO_BUDGET_USD' in text


# ---------------------------------------------------------------- economics
def _trade(**kw):
    base = dict(venue="ALPACA_US_EQUITY", liquidity_class="US_EQUITY_LARGE", notional=10_000.0, price=100.0,
                adv_dollars=1e8, sigma_daily=0.02)
    return economics.Trade(**{**base, **kw})


def test_round_trip_cost_known_answer():
    c = economics.round_trip_cost(_trade(), "base")
    n = 10_000.0
    expected = (2 * n * 1.0 / 1e4 + 2 * n * 1.0 * 0.02 * math.sqrt(n / 1e8)
                + n * 20.60e-6 + (n / 100) * 0.000166 + 2 * 0.01)
    assert c["total_usd"] == pytest.approx(expected)
    assert c["components_usd"]["commission_verified"] == 0.0
    crypto = economics.round_trip_cost(_trade(venue="KRAKEN_PRO", liquidity_class="CRYPTO_MAJOR"), "favorable")
    assert crypto["components_usd"]["commission_verified"] == pytest.approx(2 * n * 0.008)
    costs = [economics.round_trip_cost(_trade(), s)["total_bps"] for s in economics.SCENARIOS]
    assert costs == sorted(costs)


def test_finra_taf_cap_and_refusals():
    big = economics.round_trip_cost(_trade(notional=10_000_000.0, price=1.0, adv_dollars=1e10), "favorable")
    assert big["components_usd"]["regulatory_verified_plus_assumed_cat"] == pytest.approx(10_000_000 * 20.60e-6 + 8.30)
    for bad in (dict(venue="NOWHERE"), dict(liquidity_class="X"), dict(adv_dollars=None), dict(sigma_daily=0),
                dict(notional=-1), dict(venue="KRAKEN_PRO")):
        with pytest.raises(economics.EconomicsRefusal):
            economics.round_trip_cost(_trade(**bad), "base")
    with pytest.raises(economics.EconomicsRefusal):
        economics.round_trip_cost(_trade(), "optimistic")


def test_break_even_and_capacity():
    be = economics.break_even(_trade(), "base", 252)
    assert be["break_even_annual_return"] == pytest.approx(be["break_even_return_per_round_trip"] * 252)
    cap = economics.capacity("US_EQUITY_LARGE", "ALPACA_US_EQUITY", edge_bps=20, adv_dollars=1e7, sigma_daily=0.02,
                             price=50.0)
    assert cap["binding"] == "impact cost"
    at = economics.round_trip_cost(_trade(notional=cap["capacity_usd"], price=50.0, adv_dollars=1e7), "base")["total_bps"]
    assert at == pytest.approx(10, rel=1e-3)
    tiny = economics.capacity("CRYPTO_ALT", "KRAKEN_PRO", edge_bps=5, adv_dollars=1e6, sigma_daily=0.05, price=1.0)
    assert tiny["capacity_usd"] == 0.0
    assert all(v["status"] == "assumption" for v in economics.contract()["assumed"].values())


# ---------------------------------------------------------------- sufficiency
def test_ewc_nu_matches_d2_rule():
    for n, nu in ((252, 15), (504, 25), (1000, 40)):
        assert sp.ewc_nu(n) == nu
    for n in (300, 2012, 26280):
        nu = sp.ewc_nu(n)
        assert 1000 * nu ** 3 <= 64 * n * n < 1000 * (nu + 1) ** 3


def test_mde_power_consistency_and_n_required():
    n = 1000
    m = sp.mde_standardized(n, lrv_ratio=1.5, power=0.8)
    assert sp.power_at(m, n, lrv_ratio=1.5) == pytest.approx(0.8, abs=0.02)
    nreq = sp.n_required(m, lrv_ratio=1.5)
    assert abs(nreq - n) <= 3
    assert sp.effective_n(1000, sp.lrv_ratio_ar1(0.5)) == pytest.approx(1000 / 3)
    assert sp.effective_cross_section(100, 0.0) == 100 and sp.effective_cross_section(100, 1.0) == 1
    assert sp.mde_alpha(1000, 0.01, (0.0,)) == pytest.approx(0.01 * sp.mde_standardized(1000))
    with pytest.raises(ValueError):
        sp.lrv_ratio_ar1(1.0)


def test_feasibility_matrix_never_reports_acquired_data():
    doc = sp.feasibility_matrix()
    assert all(r["acquired_observations"] == 0 and r["status"].startswith("blocked") for r in doc["cohorts"])
    klass = {r["cohort"]: r["prospective_class"] for r in doc["cohorts"]}
    assert klass["Macro monthly (BLS, BEA)"] == "diagnostic-only"
    assert klass["Treasury par yields daily"] == "diagnostic-only"
    assert "not qualified" in doc["statistical_status"]


# ---------------------------------------------------------------- snapshots
def _tree(root: Path, end="2022-12-30"):
    cat = root / "crypto/spot_bars/daily"
    files = {}
    for year in (2021, 2022):
        ts = pd.date_range(f"{year}-01-01", f"{year}-12-30" if year == 2022 else f"{year}-12-31", freq="D", tz="UTC")
        if year == 2022:
            ts = pd.date_range("2022-01-01", end, freq="D", tz="UTC")
        df = pd.DataFrame({"instrument_id": "CRYPTO_SPOT:BTC/USD@ALPACA", "timeframe": "1Day", "ts": ts,
                           "close": np.linspace(1, 2, len(ts))})
        rel = f"year={year}/part-0.parquet"
        (cat / rel).parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(cat / rel)
        files[rel] = {"sha256": hashlib.sha256((cat / rel).read_bytes()).hexdigest(), "rows": len(df)}
    (cat / "dataset.json").write_text(json.dumps({"dataset_id": "crypto/spot_bars/daily", "files": files,
                                                  "eligibility": "development_diagnostic_only", "sources": [],
                                                  "batch_manifest_sha256": ["synthetic"]}))
    return root


def test_snapshot_freeze_verify_and_refusals(tmp_path):
    root = _tree(tmp_path / "hist")
    out = tmp_path / "snaps"
    m = research_snapshot.freeze(root, out, {"crypto/spot_bars/daily": ["year=2021"]}, purpose="synthetic")
    snap = out / m["snapshot_sha256"]
    assert research_snapshot.verify(snap)["observations"] == 365
    again = research_snapshot.freeze(root, out, {"crypto/spot_bars/daily": ["year=2021"]}, purpose="synthetic")
    assert again["snapshot_sha256"] == m["snapshot_sha256"]  # idempotent, never overwritten
    df = research_snapshot.load_snapshot(snap, m["snapshot_sha256"], "crypto/spot_bars/daily")
    assert len(df) == 365
    with pytest.raises(research_snapshot.SnapshotError, match="not the one registered"):
        research_snapshot.load_snapshot(snap, "0" * 64, "crypto/spot_bars/daily")
    with pytest.raises(research_snapshot.SnapshotError, match="not in the registered"):
        research_snapshot.load_snapshot(snap, m["snapshot_sha256"], "equities/daily")
    # refreshing the live tree does not change the snapshot
    full = research_snapshot.freeze(root, out, {"crypto/spot_bars/daily": None}, purpose="synthetic")
    assert full["snapshot_sha256"] != m["snapshot_sha256"] and research_snapshot.verify(snap)
    assert len(research_snapshot.registry(out)) == 2
    # tampering
    target = next((snap / "files").rglob("*.parquet"))
    os.chmod(target, 0o644)
    target.write_bytes(target.read_bytes() + b"x")
    with pytest.raises(research_snapshot.SnapshotError):
        research_snapshot.verify(snap)
    manifest = out / full["snapshot_sha256"] / "snapshot.json"
    os.chmod(manifest, 0o644)
    manifest.write_text(manifest.read_text().replace('"synthetic"', '"edited"'))
    with pytest.raises(research_snapshot.SnapshotError, match="identity"):
        research_snapshot.verify(out / full["snapshot_sha256"])


def test_snapshot_refuses_post_cutoff_and_ineligible(tmp_path):
    root = _tree(tmp_path / "hist", end="2024-01-02")
    with pytest.raises(research_snapshot.SnapshotError, match="boundary"):
        research_snapshot.freeze(root, tmp_path / "s", {"crypto/spot_bars/daily": None}, purpose="x")
    root2 = _tree(tmp_path / "hist2")
    meta = root2 / "crypto/spot_bars/daily/dataset.json"
    meta.write_text(meta.read_text().replace("development_diagnostic_only", "protected_holdout"))
    with pytest.raises(research_snapshot.SnapshotError, match="eligibility"):
        research_snapshot.freeze(root2, tmp_path / "s", {"crypto/spot_bars/daily": None}, purpose="x")


# ---------------------------------------------------------------- model requirements and status
def test_model_requirements_fail_closed():
    eq = model_requirements.PLANNED["alpaca_equities_daily"]
    assert model_requirements.check("classical_return_forecast", eq)["compatible"]
    cross = model_requirements.check("momentum_reversal", eq)
    assert not cross["compatible"] and any("survivorship" in r for r in cross["reasons"])
    assert not model_requirements.check("factor_models", eq)["compatible"]
    vol = model_requirements.check("volatility_estimators", model_requirements.PLANNED["alpaca_crypto_daily"])
    assert any("mid-quote" in r for r in vol["reasons"])
    with pytest.raises(model_requirements.DataRequirementRefusal):
        model_requirements.check("astrology", eq)


def test_status_document_is_measured_and_closed_false(tmp_path, monkeypatch):
    monkeypatch.setattr(phase2a_status, "PUBLISHED", tmp_path / "none")
    monkeypatch.setenv("VIBE_HISTORICAL_ROOT", str(tmp_path / "empty-root"))
    doc = phase2a_status.build()
    assert doc["acquisition"]["raw_observations"] == 0 and doc["acquisition"]["cash_expenditure_usd"] == 0
    assert doc["coverage"]["observations"] == 0 and doc["phase2a_closed"] is False
    assert doc["completion"][0]["status"] == "blocked"
    text = json.dumps(doc, default=str)
    for name in ("DATABENTO_API_KEY", "APCA_API_SECRET_KEY", "BEA_API_KEY"):
        value = os.environ.get(name)
        assert not value or value not in text


def test_factor_alpha_mde_known_answer():
    """Corrected handoff figure: 0.089%/day (n=1000, nu=40, one-sided .05, power .8, AR(1)=.1, sd 1%/day)."""
    m = sp.mde_alpha(1000, 0.01, (0.03, 0.01, 0.01), lrv_ratio=sp.lrv_ratio_ar1(0.1))
    assert m == pytest.approx(0.000886574, rel=1e-6)
    assert sp.ewc_nu(1000) == 40
    rec = phase2a_status._alpha_record()
    assert rec["value_per_day"] == pytest.approx(m) and 0.79 < rec["power_at_mde"] < 0.83
    assert "NOT evidence of alpha" in rec["interpretation"]


def test_custody_gate_closed_only_with_independent_review_and_nothing_qualified():
    gate = phase2a_status.CUSTODY_GATE
    assert gate["status"].startswith("CLOSED")
    review = gate["independent_review"]
    assert review["reviewer"] != gate["remediation"]["author"]
    assert set(review["criteria"]) == {"matching_runtime_receipt_only_completion", "mismatched_runtime_denied_before_reservation",
                                       "zero_unauthorized_grants", "no_unauthorized_outcome"}
    assert all(v.startswith("pass") for v in review["criteria"].values())
    assert "custodian" in gate["still_required_for_holdout_custody"]
    assert not any(q["qualified"] for q in phase2a_status.QUALIFICATION)
    assert "NOT implemented" in phase2a_status.ROADMAP_ADDENDUM_001["status"]


# ---------------------------------------------------------------- Databento reference schemas (synthetic CSV)
def _db_object(schema, symbols="AAPL,SPY", day="2023-03-15", nxt="2023-03-16"):
    from autotrader import acquisition_batch as ab
    url = (f"https://hist.databento.com/v0/timeseries.get_range?dataset=XNAS.ITCH&schema={schema}&symbols={symbols}"
           f"&stype_in=raw_symbol&start={day}T00:00:00Z&end={nxt}T00:00:00Z"
           "&encoding=csv&compression=none&pretty_px=true&pretty_ts=true&map_symbols=true")
    inst = ["ALL_SYMBOLS"] if symbols == "ALL_SYMBOLS" else ["EQUITY:AAPL", "ETF:SPY"]
    return ab.BatchObject.model_validate({
        "object_id": f"db-xnas-itch-{schema}-{day}", "adapter": "databento-range-csv-v1", "method": "GET", "url": url,
        "body": None, "credential": "databento", "quoted_cost_usd": 0.03,
        "window": {"start": f"{day}T00:00:00Z", "end": f"{nxt}T00:00:00Z"}, "instruments": inst, "fields": [schema],
        "identity": {}, "max_bytes": 1 << 20, "max_rows": 1000})


BBO = ("ts_recv,ts_event,rtype,publisher_id,instrument_id,side,price,size,flags,sequence,bid_px_00,ask_px_00,"
       "bid_sz_00,ask_sz_00,bid_ct_00,ask_ct_00,symbol\n"
       "2023-03-15T14:31:00.000000000Z,2023-03-15T14:30:59.1Z,196,2,101,B,152.10,100,0,9,152.09,152.11,300,200,3,2,AAPL\n"
       "2023-03-15T14:32:00.000000000Z,,196,2,102,N,,0,0,10,390.00,390.02,500,400,4,4,SPY\n")


def test_databento_bbo_parse_and_route():
    from autotrader import acquisition_batch as ab, acquisition_processing as ap
    obj = _db_object("bbo-1m")
    ab.ADAPTERS["databento-range-csv-v1"].check(obj)
    rows = ab.ADAPTERS["databento-range-csv-v1"].parse(BBO.encode(), obj)
    assert list(rows["instrument_id"]) == ["LISTED:AAPL@XNAS", "LISTED:SPY@XNAS"]
    assert rows["ts"].iloc[0] == pd.Timestamp("2023-03-15T14:31:00Z") and pd.isna(rows["ts_event"].iloc[1])
    assert rows["ask_px_00"].iloc[0] - rows["bid_px_00"].iloc[0] == pytest.approx(0.02)
    (category, part, _), = ap._routes("databento", obj, rows)
    assert category == "market_microstructure/quotes_bbo/1min" and part == "year=2023"
    with pytest.raises(ValueError, match="lacks"):
        ab.ADAPTERS["databento-range-csv-v1"].parse(BBO.replace("bid_px_00", "bid_px").encode(), obj)
    late = BBO.replace("2023-03-15T14:32:00.000000000Z", "2023-03-16T00:00:00.000000000Z")
    with pytest.raises(ValueError, match="outside the signed window"):
        ab.ADAPTERS["databento-range-csv-v1"].parse(late.encode(), obj)


def test_databento_definition_parse_and_conflict_refusal():
    from autotrader import acquisition_batch as ab, acquisition_processing as ap
    obj = _db_object("definition", symbols="ALL_SYMBOLS", day="2023-04-03", nxt="2023-04-04")
    csv = ("ts_recv,ts_event,rtype,publisher_id,instrument_id,raw_symbol,security_update_action,instrument_class,"
           "security_type,activation,expiration,currency,exchange,min_price_increment,symbol\n"
           "2023-04-03T10:00:00Z,2023-04-03T10:00:00Z,19,2,7,ZZZZ,A,K,EQUITY,,,USD,XNAS,0.01,ZZZZ\n")
    rows = ab.ADAPTERS["databento-range-csv-v1"].parse(csv.encode(), obj)
    assert rows["security_update_action"].iloc[0] == "A" and pd.isna(rows["expiration"].iloc[0])
    (category, _, _), = ap._routes("databento", obj, rows)
    assert category == "reference/instrument_definitions/events"
    conflict = csv + "2023-04-03T10:00:00Z,2023-04-03T10:00:00Z,19,2,7,ZZZZ,A,K,EQUITY,,,USD,XNAS,0.05,ZZZZ\n"
    with pytest.raises(ValueError, match="Conflicting"):
        ab.ADAPTERS["databento-range-csv-v1"].parse(conflict.encode(), obj)
    assert len(ab.ADAPTERS["databento-range-csv-v1"].parse((csv + csv.splitlines()[1] + "\n").encode(), obj)) == 1


def test_databento_plan_priorities_in_builder():
    text = (REPO / "ops/acquisition/build_proposals.py").read_text()
    order = [text.index(f'"{s}"', text.index("groups = [(")) for s in ("definition", "bbo-1m", "ohlcv-1d")]
    assert order == sorted(order) and '"ohlcv-1h"' not in text.split("groups = [(")[1].split("]")[0]
    assert 'max_attempts_per_object"] = 1' in text
