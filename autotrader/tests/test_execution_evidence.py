"""Offline return evidence, accounting and archive acceptance checks."""

import gzip
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from autotrader.config import PipelineConfig
from autotrader.execution_evidence import persist, read, reconstruct, reprice, unavailable_result, verify_result
from autotrader.journal import canonical
from autotrader.optimize_loop import evolve_sleeve
from autotrader.registry import Registry
from autotrader.scored_cohort import build_scored_cohort
from autotrader.tests.test_dataset_manifest import write_test_manifest
from autotrader.tests.test_scored_cohort import CODES, frames_for


def test_reconstruct_long_short_costs_and_compounding():
    events = [
        dict(bar=0, kind="entry", symbol="L", direction=1, size=2., margin=20., price=10., fee=.5),
        dict(bar=0, kind="entry", symbol="S", direction=-1, size=1., margin=10., price=10., fee=.25),
        dict(bar=1, kind="financing", symbol="L", cost=.25, timestamp="2025-01-01T08:00:00Z"),
        dict(bar=2, kind="exit", symbol="L", direction=1, size=2., margin=20., price=12., fee=.5, gross_pnl=4.),
    ]
    marks = [
        dict(cash=69.25, equity=99.25, marks={"L": 10., "S": 10.}),
        dict(cash=69., equity=105., marks={"L": 12., "S": 8.}),
        dict(cash=92.5, equity=105.5, marks={"S": 7.}),
        dict(cash=92.5, equity=105.5, marks={"S": 7.}),
    ]
    rows = reprice(100., marks, events, funding_rate=.25 / 24)
    assert rows[-1]["gross_realized_pnl"] == 4.
    assert rows[-1]["unrealized_pnl"] == 3.
    assert rows[-1]["fees"] == 1.25
    assert rows[-1]["financing"] == .25
    assert rows[-1]["net_realized_pnl"] == 2.5
    assert rows[-1]["period_return"] == rows[-1]["initial_capital_normalized_pnl"] == 0.
    assert rows[1]["period_return"] == pytest.approx(105 / 99.25 - 1)
    assert rows[1]["initial_capital_normalized_pnl"] == pytest.approx(.0575)
    assert sum(row["initial_capital_normalized_pnl"] for row in rows) == pytest.approx(.055)


def test_concurrent_writes_and_interrupted_install(tmp_path, monkeypatch):
    root = tmp_path / "evidence"
    payload = {"version": 1, "status": "failed", "error": "synthetic"}
    with ThreadPoolExecutor(max_workers=8) as pool:
        references = list(pool.map(lambda _: persist(root, payload), range(20)))
    assert references == [references[0]] * 20
    assert len(list(root.iterdir())) == 1 and read(root, references[0]) == payload

    def interrupt(*_):
        raise InterruptedError("synthetic interrupted install")

    monkeypatch.setattr("autotrader.execution_evidence.os.link", interrupt)
    with pytest.raises(InterruptedError):
        persist(root, dict(payload, error="second"))
    assert len(list(root.iterdir())) == 1


def test_result_and_export_require_intact_evidence(tmp_path, monkeypatch):
    from autotrader.data import write_frames

    monkeypatch.setattr("autotrader.bootstrap.STATE_ROOT", tmp_path / "state")
    monkeypatch.setattr("autotrader.bootstrap.RUNS_ROOT", tmp_path / "runs")
    cfg = PipelineConfig()
    cfg.llm.disabled = True
    cfg.data.equity_universe_size = 2
    cfg.evolution.generations = 1
    cfg.evolution.population_size = 3
    cohort = build_scored_cohort("1D", CODES, cfg)
    write_frames(frames_for(cohort), snapshot="evidence")
    write_test_manifest("evidence", CODES, cohort.bounds)
    registry = Registry(tmp_path / "registry.db")
    summary = evolve_sleeve("equities", cfg, registry, snapshot="evidence")
    result = summary["leaderboard"][0]
    ref = result["execution_evidence"]
    payload = read(registry.evidence_root, ref)
    assert reconstruct(payload)["fitness"] == result["fitness"]
    for altered in (
        dict(payload, initial_equity=payload["initial_equity"] + 2),
        dict(payload, bars_per_year=13),
        dict(payload, execution=dict(payload["execution"], slippage_rate=.02)),
        dict(payload, engine="AnythingElse"),
    ):
        with pytest.raises(ValueError):
            reconstruct(altered)
    with pytest.raises(ValueError, match="grid"):
        reconstruct(dict(payload, grid=payload["grid"][:-1]))
    altered = [dict(mark) for mark in payload["observations"]]
    altered[0]["cash"] -= 1
    with pytest.raises(ValueError):
        reconstruct(dict(payload, observations=altered))
    assert len(payload["observations"]) == cohort.specification["scored_bars"]
    assert len(payload["grid"]) == len(cohort.labels)
    journal = registry.journal
    assert any(e["payload"].get("execution_evidence") == ref for e in journal.events())
    registry.journal.export(tmp_path / "events.json", tmp_path / "checkpoint.json")

    metadata_raw, = registry._conn.execute(
        "SELECT metadata_json FROM research_experiments WHERE id=?", (summary["experiment_id"],)
    ).fetchone()
    metadata = json.loads(metadata_raw)
    dataset = metadata.pop("dataset")
    experiment = registry.start_experiment("equities", "train", metadata)
    registry.record_experiment_inputs(experiment, dataset)
    attempt, = journal.prepare_generation(experiment, 0, [(result["genome"], "seed", None, "1D")], 1)
    journal.dispatch(attempt)
    journal.submitted(attempt)
    with pytest.raises(ValueError, match="evidence reference"):
        registry.record_attempt_result(attempt, dict(result, execution_evidence={}))
    path = registry.evidence_root / (ref["sha256"] + ".json.gz")
    original = path.read_bytes()
    path.unlink()
    with pytest.raises(ValueError, match="Missing or corrupt"):
        registry.record_attempt_result(attempt, result)
    path.write_bytes(gzip.compress(canonical(dict(payload, unexpected=True)).encode()))
    with pytest.raises(ValueError):
        registry.research_leaderboard("equities")
    with pytest.raises(ValueError):
        registry.journal.export(tmp_path / "tampered-events", tmp_path / "tampered-checkpoint")
    path.write_bytes(original)
    journal.finish(experiment, "interrupted")
    retry_experiment = registry.start_experiment("equities", "train", metadata)
    registry.record_experiment_inputs(retry_experiment, dataset)
    retry = journal.retry(attempt, retry_experiment)
    assert retry != attempt
    journal.dispatch(retry)
    journal.submitted(retry)
    registry.record_attempt_result(retry, result)
    assert any(e["attempt_id"] == retry and e["payload"].get("execution_evidence") == ref for e in journal.events())
    failed_experiment = registry.start_experiment("equities", "train", metadata)
    registry.record_experiment_inputs(failed_experiment, dataset)
    failed, = journal.prepare_generation(failed_experiment, 0, [(result["genome"], "seed", None, "1D")], 1)
    journal.dispatch(failed)
    journal.submitted(failed)
    fabricated = dict(result, ok=False, error="Synthetic failed", execution_evidence={})
    with pytest.raises(ValueError, match="failed execution evidence"):
        registry.record_attempt_result(failed, fabricated)
    registry.record_attempt_result(failed, unavailable_result(fabricated))
    failure = next(e["payload"]["execution_evidence"] for e in journal.events()
                   if e["attempt_id"] == failed and e["kind"] == "outcome")
    assert "observations" not in read(registry.evidence_root, failure)
    registry.close()


@pytest.mark.parametrize(("field", "value"), [
    ("size", -1.), ("price", -10.), ("fee", -5.), ("margin", -10.),
    ("direction", 2), ("size", float("nan")), ("margin", 110.),
])
def test_invalid_execution_legs_fail_before_accounting(field, value):
    event = dict(bar=0, symbol="A", kind="entry", size=1., price=10., direction=1, fee=0., margin=10.)
    event[field] = value
    with pytest.raises(ValueError):
        reprice(100., [{"cash": 90., "equity": 100., "marks": {"A": 10.}}], [event])


def test_negative_fee_cannot_manufacture_profit():
    events = [dict(bar=0, symbol="A", kind="entry", size=1., price=10., direction=1, fee=-5., margin=10.)]
    with pytest.raises(ValueError, match="economic"):
        reprice(100., [{"cash": 95., "equity": 105., "marks": {"A": 10.}}], events)


def test_failed_artifact_cannot_claim_ranked_performance(monkeypatch, tmp_path):
    from autotrader.execution_evidence import VERSION

    identity = dict(sleeve="equities", interval="1D", partition="train", genome={}, gid="fixture")
    context = dict(scored_cohort={}, config={}, dataset={}, return_evidence_version=VERSION)
    failed = dict(version=VERSION, status="failed", evaluation=identity, cohort={}, config={}, dataset={},
                  error="synthetic")
    monkeypatch.setattr("autotrader.execution_evidence.read", lambda *_: failed)
    result = dict(identity, ok=False, error="synthetic", total_return=2., fitness=[1., 2., 3.])
    with pytest.raises(ValueError, match="failed execution evidence"):
        verify_result(tmp_path, context, result)
    verify_result(tmp_path, context, unavailable_result(result))


def test_coherent_negative_position_and_margin_are_invalid():
    leg = dict(bar=0, symbol="A", kind="entry", size=-1., price=10., direction=1, fee=0., margin=-10.)
    with pytest.raises(ValueError, match="economic"):
        reprice(100., [{"cash": 110., "equity": 100., "marks": {"A": 10.}}], [leg])


@pytest.mark.parametrize("changed", [
    {"initial_equity": 999.},
    {"bars_per_year": 42.},
    {"execution": dict(mark_only_terminal=False, fees_already_in_equity=True, slippage_rate=.0005, funding_rate=None)},
])
def test_declared_cost_model_cannot_override_approved_context(changed):
    from autotrader.execution_evidence import EXECUTION_POLICY, _approved_model

    cfg = PipelineConfig()
    cfg.capital.equities_usd = 100.
    effective = cfg.to_dict()
    config = {key: effective[key] for key in ("risk", "gate", "daytrade_gate", "capital", "friction", "data")}
    evidence = dict(
        evaluation=dict(sleeve="equities", interval="1D", partition="train"),
        cohort=dict(calendar="XNYS", interval="1D", execution_policy=EXECUTION_POLICY, terminal_policy="mark_only"),
        config=config, initial_equity=100., bars_per_year=252., engine="GlobalEquityEngine",
        execution=dict(mark_only_terminal=True, fees_already_in_equity=True, slippage_rate=.0005, funding_rate=None),
    )
    _approved_model(evidence)
    with pytest.raises(ValueError):
        _approved_model(dict(evidence, **changed))
