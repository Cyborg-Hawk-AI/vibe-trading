"""Paper gate, live interlocks, and daemon state/amendment plumbing. Offline."""

from __future__ import annotations

import datetime as dt
import json
import random
import time

import pytest

import autotrader.paper_trader as paper_mod
from autotrader.config import PipelineConfig
from autotrader.daemon import apply_amendments, merge_amendments
from autotrader.live_connector import InterlockError, LiveConnector, OrderRequest, live_status
from autotrader.strategy_space import GENE_SPACE, random_genome, reset_gene_bounds


def _offline_cfg() -> PipelineConfig:
    cfg = PipelineConfig()
    cfg.llm.disabled = True
    return cfg


# ---------------------------------------------------------------------------
# Paper gate
# ---------------------------------------------------------------------------

def test_paper_validation_dry_run(tmp_path, monkeypatch, data_map):
    """Shadow run on the synthetic fixture, no network, verdict persisted."""
    monkeypatch.setattr(paper_mod, "paper_dir", lambda: tmp_path)
    class PaperDate(dt.date):
        @classmethod
        def today(cls):
            return cls(2028, 1, 1)

    monkeypatch.setattr(paper_mod.dt, "date", PaperDate)
    recent = {
        code: df.set_axis(df.index + (dt.date.today() - df.index[-1].date())
                          - dt.timedelta(days=1))
        for code, df in data_map.items()
    }
    monkeypatch.setattr(paper_mod, "load_snapshot", lambda snap, codes, **kwargs: recent)
    cfg = _offline_cfg()
    genome = random_genome(random.Random(42))
    genome["timeframe"] = 0
    record = paper_mod.run_paper_validation(
        genome, cfg, "equities", codes=list(data_map), refetch=False
    )
    assert record["ok"], record.get("error")
    assert isinstance(record["passed"], bool)
    on_disk = json.loads((tmp_path / f"{record['gid']}.json").read_text())
    assert on_disk["gid"] == record["gid"]
    assert not paper_mod.is_live_eligible(record["gid"])


def test_paper_records_never_establish_eligibility(tmp_path, monkeypatch):
    monkeypatch.setattr(paper_mod, "paper_dir", lambda: tmp_path)
    stale = {"gid": "old1", "passed": True, "ts": time.time() - 30 * 86400}
    (tmp_path / "old1.json").write_text(json.dumps(stale))
    assert not paper_mod.is_live_eligible("old1")
    (tmp_path / "fresh.json").write_text(json.dumps({"passed": True, "ts": time.time()}))
    assert not paper_mod.is_live_eligible("fresh")


# ---------------------------------------------------------------------------
# Live interlocks
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("sleeve", ["equities", "crypto"])
@pytest.mark.parametrize("armed", [False, True])
def test_live_interlock_refuses_forged_authorization(tmp_path, monkeypatch, sleeve, armed):
    import autotrader.live_connector as live_mod

    monkeypatch.setattr(paper_mod, "paper_dir", lambda: tmp_path)
    monkeypatch.setattr(live_mod, "_audit_path", lambda: tmp_path / "audit.jsonl")
    monkeypatch.setenv("AUTOTRADER_LIVE_ENABLE", "1" if armed else "0")
    (tmp_path / "g1.json").write_text(json.dumps({"gid": "g1", "passed": True, "ts": time.time()}))
    calls = []

    def unexpected(*args):
        calls.append(args)
        pytest.fail("Order path consulted paper eligibility or attempted to route")

    monkeypatch.setattr(live_mod, "is_live_eligible", unexpected, raising=False)
    monkeypatch.setattr(paper_mod, "paper_verdict", unexpected)
    monkeypatch.setattr(LiveConnector, "_place_equity", unexpected, raising=False)
    monkeypatch.setattr(LiveConnector, "_place_crypto", unexpected, raising=False)
    cfg = _offline_cfg()
    status = live_status(cfg, "g1", gate_passed=True)
    assert status["live_eligible"] is False
    assert status["blocked_by"]

    connector = LiveConnector(cfg, "g1", gate_passed=True)
    with pytest.raises(InterlockError):
        connector.place_order(OrderRequest("TEST", "buy", 10.0, sleeve))

    path = tmp_path / "audit.jsonl"
    audit = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    # An inner denial should be audited. The terminal refusal still denies
    # even if the inner check unexpectedly returns without an audit event.
    assert all(event.get("refused") and not event.get("accepted") for event in audit)
    assert not calls


def test_place_order_fails_closed_even_if_inner_check_returns(tmp_path, monkeypatch):
    import autotrader.live_connector as live_mod

    monkeypatch.setattr(LiveConnector, "check_interlocks", lambda *args: None)
    monkeypatch.setattr(live_mod, "_audit_path", lambda: tmp_path / "audit.jsonl")
    connector = LiveConnector(_offline_cfg(), "g1", gate_passed=True)
    with pytest.raises(InterlockError):
        connector.place_order(OrderRequest("TEST", "buy", 10.0, "equities"))


# ---------------------------------------------------------------------------
# Daemon state + amendments
# ---------------------------------------------------------------------------

def test_daemon_amendment_merge_and_apply():
    state = {
        "cycle": 0, "amendments": {}, "gene_bounds": {}, "cycle_history": [],
        "champion": None, "consecutive_paper_passes": 0, "funding_rung": 0,
        "hard_goal_reached": False,
    }
    merge_amendments(state, {
        "mutation_sigma": 0.4,
        "population_size": 16,
        "gene_bounds": {"atr_stop_mult": [2.0, 3.0]},
        "notes": "focus on wider stops",
        "focus_failures": ["premature_stop"],
    })
    assert state["amendments"] == {"mutation_sigma": 0.4, "population_size": 16}
    assert state["gene_bounds"] == {"atr_stop_mult": [2.0, 3.0]}
    assert state["last_llm_notes"] == "focus on wider stops"

    cfg = _offline_cfg()
    try:
        overrides = apply_amendments(cfg, state)
        assert cfg.evolution.mutation_sigma == 0.4
        assert cfg.evolution.population_size == 16
        assert overrides["evolution"]["population_size"] == 16
        assert GENE_SPACE["atr_stop_mult"] == (2.0, 3.0, "f")
    finally:
        reset_gene_bounds()
