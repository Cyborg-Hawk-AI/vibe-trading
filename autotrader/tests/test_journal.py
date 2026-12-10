"""Offline journal, worker-crash, migration and integrity checks."""

import json
import multiprocessing
import os
import random
import sqlite3
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool

import pytest

from autotrader import llm, optimize_loop
from autotrader.config import PipelineConfig
from autotrader.journal import digest, verify_checkpoint
from autotrader.registry import Registry
from autotrader.simulator import SimulationResult
from autotrader.tests.managed_fixture import bind, managed_metadata
from autotrader.strategy_space import random_genome


def result(genome=None, gid="fixture"):
    return SimulationResult(genome if genome is not None else {}, gid, "equities", True).to_dict()


def intents(registry, experiment, proposals=None):
    if proposals is None:
        proposals = [({}, "seed", None, "1D"), ({}, "exploration", None, "1D")]
    return registry.journal.prepare_generation(experiment, 0, proposals, 2)


def test_duplicate_hypotheses_have_distinct_attempts_and_keep_unselected_proposals(tmp_path):
    registry = Registry(tmp_path / "journal.db")
    experiment = registry.start_experiment("equities", "train", {})
    first, second = intents(registry, experiment, [
        ({"a": 1, "b": 2}, "seed", None, "1D"),
        ({"b": 2.0, "a": 1}, "elite", "parent", "1D"),
        ({"a": 2}, "exploration", None, "1D"),
    ])
    with pytest.raises(ValueError, match="already"):
        intents(registry, experiment)
    assert first != second
    journal = registry.journal.events()
    proposals = [row["payload"] for row in journal if row["kind"] == "proposal"]
    assert len(proposals) == 3 and not proposals[-1]["selected"]
    assert proposals[0]["hypothesis_id"] == proposals[1]["hypothesis_id"]
    assert proposals[0]["hypothesis_id"] != proposals[2]["hypothesis_id"]
    with pytest.raises(ValueError, match="Invalid outcome"):
        registry.record_attempt_result(first, result({"a": 1, "b": 2}))
    for attempt in (first, second):
        registry.journal.dispatch(attempt)
        registry.journal.submitted(attempt)
        registry.record_attempt_result(attempt, result({"a": 1, "b": 2}))
    registry.journal.finish(experiment, "completed")
    events = registry.journal.events()
    assert {e["attempt_id"] for e in events if e["kind"] == "dispatch_requested"} == {first, second}
    terminal = [e["payload"] for e in events if e["kind"] == "outcome"]
    assert len({row["trial_id"] for row in terminal}) == 2
    assert all(row["status"] == "successful" for row in terminal)
    assert events[-1]["payload"]["status"] == "completed"
    assert registry.journal.accounting(experiment) == {
        "proposal_slots": 3, "generated_proposals": 2, "unique_hypotheses": 2,
        "intents": 2, "dispatch_requests": 2, "submitted": 2, "completed_evaluations": 2,
        "successful": 2, "failed": 0, "interrupted": 0, "abandoned": 0,
        "retries": 0, "unresolved": 0,
    }
    registry.close()


def evaluation_context():
    fields = ("capital", "friction", "gate", "daytrade_gate", "risk", "data")
    config = PipelineConfig().to_dict()
    metadata = {"config": {field: config[field] for field in fields}, "requested_symbols": ["SYNTH.US"]}
    dataset = {"1D": {"SYNTH.US": {
        "bars": 30, "first_bar": "2025-01-02", "last_bar": "2025-02-14",
        "sha256": digest({"fixture": "synthetic frames"}),
    }}}
    return metadata, dataset


def test_parent_exit_recovers_committed_intents_and_preserves_retry_lineage(tmp_path):
    db = tmp_path / "abrupt.db"
    metadata, dataset = evaluation_context()
    fixture = """
import json
import os
from pathlib import Path
from autotrader.registry import Registry
from autotrader.simulator import SimulationResult
registry = Registry(os.environ['TEST_JOURNAL_PATH'])
metadata, dataset = json.loads(os.environ['TEST_CONTEXT'])
experiment = registry.start_experiment('equities', 'train', metadata)
registry.record_experiment_inputs(experiment, dataset)
proposals = [({}, 'seed', None, '1D')] * 3
first, second, third = registry.journal.prepare_generation(experiment, 0, proposals, 3)
registry.journal.dispatch(first)
registry.journal.submitted(first)
registry.record_attempt_result(first, SimulationResult({}, 'done', 'equities', True).to_dict())
registry.journal.dispatch(second)
os._exit(42)
"""
    process = subprocess.run(
        [sys.executable, "-c", fixture],
        env={"PATH": "/usr/bin:/bin", "AUTOTRADER_LLM_DISABLE": "1", "TEST_JOURNAL_PATH": str(db),
             "TEST_CONTEXT": json.dumps((metadata, dataset))},
        check=False,
    )
    assert process.returncode == 42
    registry = Registry(db)
    before = registry.journal.events()
    experiment = before[0]["experiment_id"]
    first, second, third = [event["attempt_id"] for event in before if event["kind"] == "intent"]
    assert registry.journal.recover(experiment)
    assert not registry.journal.recover(experiment)
    after = registry.journal.events()
    assert after[:len(before)] == before
    outcomes = {e["attempt_id"]: e["payload"]["status"] for e in after if e["kind"] == "outcome"}
    assert outcomes == {first: "successful", second: "interrupted", third: "abandoned"}
    counts = registry.journal.accounting(experiment)
    assert counts["dispatch_requests"] == 2
    assert counts["submitted"] == counts["completed_evaluations"] == 1
    assert counts["unresolved"] == 0
    followup = registry.start_experiment("equities", "train", metadata)
    registry.record_experiment_inputs(followup, dataset)
    retry = registry.journal.retry(second, followup)
    assert retry not in outcomes
    event = registry.journal.events()[-1]
    assert event["payload"]["retry_of"] == second
    assert event["payload"]["hypothesis_id"] == next(
        e["payload"]["hypothesis_id"] for e in before if e["attempt_id"] == second
    )
    with pytest.raises(ValueError, match="unsuccessful"):
        registry.journal.retry(first, followup)
    registry.journal.dispatch(retry)
    registry.journal.submitted(retry)
    registry.record_attempt_result(retry, result())
    registry.journal.finish(followup, "completed")
    registry.close()


_RELEASE = None


def init_worker(release):
    global _RELEASE
    _RELEASE = release


def worker_crash_fixture(genome):
    if genome.get("crash"):
        if not _RELEASE.wait(10):
            raise RuntimeError("parent did not persist first result")
        os._exit(19)
    return result(genome)


def test_worker_crash_preserves_an_outcome_before_generation_finishes(tmp_path, monkeypatch):
    registry = Registry(tmp_path / "worker.db")
    experiment = registry.start_experiment("equities", "train", {})
    ctx = multiprocessing.get_context("spawn")
    release = ctx.Event()
    original = registry.record_attempt_result

    def commit_then_release(attempt, value):
        original(attempt, value)
        release.set()

    monkeypatch.setattr(registry, "record_attempt_result", commit_then_release)
    monkeypatch.setattr(optimize_loop, "_eval_worker", worker_crash_fixture)
    cfg = PipelineConfig()
    cfg.evolution.population_size = 2
    population = [({}, "seed", None), ({"crash": True}, "exploration", None)]
    with ProcessPoolExecutor(max_workers=2, mp_context=ctx, initializer=init_worker, initargs=(release,)) as pool:
        with pytest.raises(BrokenProcessPool):
            optimize_loop._evaluate_population(registry, experiment, 0, population, {}, cfg, "equities", pool)
    registry.journal.finish(experiment, "interrupted")
    events = registry.journal.events()
    assert [e["payload"]["status"] for e in events if e["kind"] == "outcome"] == [
        "successful", "interrupted",
    ]
    assert len([e for e in events if e["kind"] == "dispatch_requested"]) == 2
    registry.close()


def test_outcome_and_trial_are_atomic(tmp_path, monkeypatch):
    registry = Registry(tmp_path / "rollback.db")
    experiment = registry.start_experiment("equities", "train", {})
    attempt, _ = intents(registry, experiment)
    registry.journal.dispatch(attempt)
    registry.journal.submitted(attempt)
    before = registry.journal.events()
    original = registry.journal.outcome_locked

    def fail_after_append(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("fixture abort")

    monkeypatch.setattr(registry.journal, "outcome_locked", fail_after_append)
    with pytest.raises(RuntimeError, match="fixture abort"):
        registry.record_attempt_result(attempt, result())
    assert registry.journal.events() == before
    assert registry.research_leaderboard("equities", experiment_id=experiment) == []
    monkeypatch.setattr(registry.journal, "outcome_locked", original)
    registry.record_attempt_result(attempt, result())
    assert len(registry.research_leaderboard("equities", experiment_id=experiment)) == 1
    registry.close()


def test_independent_checkpoint_detects_payload_mutation_deletion_and_rechain(tmp_path):
    db = tmp_path / "checkpoint.db"
    registry = Registry(db)
    experiment = registry.start_experiment("equities", "train", {})
    first, _ = intents(registry, experiment)
    registry.journal.dispatch(first)
    registry.journal.submitted(first)
    registry.record_attempt_result(first, result())
    registry.journal.finish(experiment, "interrupted")
    events_file, checkpoint_file = tmp_path / "events.json", tmp_path / "retained.json"
    registry.journal.export(events_file, checkpoint_file)
    events = json.loads(events_file.read_text())
    checkpoint = json.loads(checkpoint_file.read_text())
    verify_checkpoint(events, checkpoint)
    with pytest.raises(ValueError, match="independently retained"):
        verify_checkpoint(events[:-1], checkpoint)
    with pytest.raises(ValueError, match="integrity"):
        verify_checkpoint(events[1:], checkpoint)
    events[-1]["payload"]["status"] = "completed"
    with pytest.raises(ValueError, match="integrity"):
        verify_checkpoint(events, checkpoint)
    events[-1]["sha256"] = digest({key: value for key, value in events[-1].items() if key != "sha256"})
    with pytest.raises(ValueError, match="independently retained"):
        verify_checkpoint(events, checkpoint)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE research_trials SET result_json = '{}'")
    with pytest.raises(ValueError, match="Trial projection"):
        registry.journal.export(tmp_path / "tampered.json", tmp_path / "tampered.checkpoint")
    registry.close()


def test_concurrent_writers_and_additive_migration(tmp_path):
    path = tmp_path / "legacy.db"
    before = Registry(path)
    old = SimulationResult({}, "original", "equities", True)
    before.record_strategy(old.gid, old.sleeve, 0, {}, "seed")
    before.record_result(old, 0)
    before.close()
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TABLE research_journal")
        conn.execute("ALTER TABLE results DROP COLUMN train_sharpe")

    def writer(_number):
        registry = Registry(path)
        experiment = registry.start_experiment("equities", "train", {})
        attempt, _ = intents(registry, experiment)
        registry.journal.dispatch(attempt)
        registry.journal.submitted(attempt)
        registry.record_attempt_result(attempt, result())
        registry.journal.finish(experiment, "interrupted")
        registry.close()
        return experiment

    with ThreadPoolExecutor(max_workers=6) as pool:
        experiments = list(pool.map(writer, range(12)))
    registry = Registry(path)
    assert registry.leaderboard("equities")[0]["gid"] == "original"
    assert len(set(experiments)) == 12
    assert all(len(registry.research_leaderboard("equities", experiment_id=exp)) == 1 for exp in experiments)
    # Uncohorted experiments are never selected as the default managed ranking.
    assert registry.research_leaderboard("equities", limit=50) == []
    events_path, checkpoint_path = tmp_path / "events", tmp_path / "checkpoint"
    registry.journal.export(events_path, checkpoint_path)
    events = json.loads(events_path.read_text())
    assert len([event for event in events if event["kind"] == "experiment_finished"]) == 12
    verify_checkpoint(events, json.loads(checkpoint_path.read_text()))
    registry.close()


def test_llm_raw_response_redaction_and_fallback_origin(monkeypatch, tmp_path):
    registry = Registry(tmp_path / "llm.db")
    experiment = registry.start_experiment("equities", "train", {})
    cfg = PipelineConfig()
    cfg.llm.disabled = False
    cfg.llm.api_key = "synthetic-known-credential"
    cfg.llm.model = "synthetic-model"
    secret = cfg.llm.api_key
    monkeypatch.setattr(llm, "_PROVIDERS", {
        "kimi": lambda *args, **kwargs: f"malformed reply: Bearer {secret} api_key=synthetic-unlisted-secret",
    })
    with llm.capture_chat(lambda event: registry.journal.append(experiment, "llm_response", event)):
        proposals = optimize_loop.llm_propose_genomes(
            cfg, [{"fixture": secret}], {}, 3, random.Random(101),
        )
    assert len(proposals) == 3 and all(origin == "llm_random_fallback" for _, origin in proposals)
    event = registry.journal.events()[-1]["payload"]
    assert event["provider"] == "kimi" and event["model"] == "synthetic-model"
    assert event["settings"] == {"max_tokens": 1800, "reasoning_effort": "low"}
    assert "malformed reply" in event["response"]
    assert secret not in json.dumps(event) and "synthetic-unlisted-secret" not in json.dumps(event)
    reply = json.dumps([random_genome(random.Random(3)), {"invalid": True}])
    monkeypatch.setattr(llm, "_PROVIDERS", {"kimi": lambda *args, **kwargs: reply})
    proposals = optimize_loop.llm_propose_genomes(cfg, [], {}, 2, random.Random(101))
    assert [origin for _, origin in proposals] == ["llm_proposal", "llm_random_fallback"]
    registry.close()



def test_failed_trial_remains_recorded_and_excluded_from_leaderboard(tmp_path):
    registry = Registry(tmp_path / "failed.db")
    experiment = registry.start_experiment("equities", "train", {})
    attempt, = intents(registry, experiment, [({}, "seed", None, "1D")])
    registry.journal.dispatch(attempt)
    registry.journal.submitted(attempt)
    failure = SimulationResult({}, "failed", "equities", False, error="provider failed").to_dict()
    registry.record_attempt_result(attempt, failure)
    registry.journal.finish(experiment, "completed")
    assert registry.research_leaderboard("equities", experiment_id=experiment) == []
    state = registry.journal.accounting(experiment)
    assert state["failed"] == state["completed_evaluations"] == state["dispatch_requests"] == 1
    assert state["unresolved"] == state["successful"] == 0
    registry.close()



def test_managed_experiment_rejects_legacy_result_insertion(tmp_path):
    registry = Registry(tmp_path / "managed.db")
    experiment = registry.start_experiment("equities", "train", {})
    with pytest.raises(ValueError, match="dispatched attempt"):
        registry.record_trial(experiment, 0, result(), "seed")
    assert registry.research_leaderboard("equities", experiment_id=experiment) == []
    registry.close()


@pytest.mark.parametrize("change", [
    "UPDATE research_trials SET score_a = 7",
    "UPDATE research_trials SET score_b = 7",
    "UPDATE research_trials SET score_c = 7",
    "UPDATE research_trials SET origin = 'modified'",
    "UPDATE research_trials SET parent_gid = 'modified'",
    "UPDATE research_trials SET gid = 'modified'",
    "UPDATE research_trials SET generation = 900",
    "UPDATE research_trials SET ok = 0",
    "UPDATE research_experiments SET metadata_json = json_set(metadata_json, '$.config.capital.equities_usd', 5)",
    "UPDATE research_generations SET best_gid = 'modified'",
    "DELETE FROM research_trials",
])
def test_consumer_and_export_reject_inconsistent_projections(tmp_path, change):
    db = tmp_path / "tamper.db"
    registry = Registry(db)
    metadata, dataset = evaluation_context()
    exp = registry.start_experiment("equities", "train", managed_metadata(**metadata))
    registry.record_experiment_inputs(exp, dataset)
    attempt, = intents(registry, exp, [({}, "elite", "parent", "1D")])
    registry.journal.dispatch(attempt)
    registry.journal.submitted(attempt)
    registry.record_attempt_result(attempt, bind(result()))
    registry.record_research_generation(exp, 0, "fixture", {}, "")
    trial = registry.research_leaderboard("equities")[0]["trial_id"]
    candidate = registry.freeze_candidate(trial)
    with sqlite3.connect(db) as conn:
        conn.execute(change)
    for consume in (
        lambda: registry.research_leaderboard("equities", limit=1),
        lambda: registry.freeze_candidate(trial),
        lambda: registry.frozen_candidate(candidate),
        lambda: registry.export_json(tmp_path / "shared"),
        lambda: registry.journal.export(tmp_path / "events", tmp_path / "checkpoint"),
    ):
        with pytest.raises(ValueError, match="projection"):
            consume()
    assert not (tmp_path / "checkpoint").exists()
    registry.close()


@pytest.mark.parametrize("invalid", ["both_absent", "empty", "missing_symbol", "different_config", "different_hash"])
def test_retry_refuses_incomplete_or_changed_context(tmp_path, invalid):
    reg = Registry(tmp_path / "retry.db")
    metadata, dataset = evaluation_context()
    old = reg.start_experiment("equities", "train", {} if invalid == "both_absent" else metadata)
    if invalid != "both_absent":
        reg.record_experiment_inputs(old, {"1D": {}} if invalid == "missing_symbol" else dataset)
    attempt, = intents(reg, old, [({}, "seed", None, "1D")])
    reg.journal.finish(old, "interrupted")
    if invalid == "different_config":
        metadata["config"]["capital"]["equities_usd"] = 900.0
    if invalid == "different_hash":
        dataset["1D"]["SYNTH.US"]["sha256"] = digest("different fixture")
    new = reg.start_experiment("equities", "train", {} if invalid == "both_absent" else metadata)
    if invalid != "both_absent":
        reg.record_experiment_inputs(new, {} if invalid == "empty" else dataset)
    before = reg.journal.events()
    with pytest.raises(ValueError, match="complete|context|fingerprints"):
        reg.journal.retry(attempt, new)
    assert reg.journal.events() == before
    reg.close()
