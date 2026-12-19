"""Synthetic tests of frozen identity version 2 and signed evaluation clocks (Workstream A)."""

from copy import deepcopy
from hashlib import sha256
import json
from importlib.metadata import PathDistribution
from pathlib import Path

import pytest

from autotrader import candidate_identity as ci
from autotrader.config import PipelineConfig
from autotrader.journal import digest
from autotrader.scored_cohort import _build_scored_grid
from autotrader.tests.test_scored_cohort import CODES, frames_for
from autotrader.tests import test_validation_custody as custody
from backtest.runner import _load_module_from_file, _validate_signal_engine_class

VALIDATION_WINDOW = ("2024-07-01", "2025-11-04")
sign = custody.sign
training = custody.training  # shared synthetic training fixture
setup_custody = custody.setup_custody


def _validation_cohort(identity):
    cfg = PipelineConfig.from_overrides(identity["config"])
    return _build_scored_grid("1D", CODES, cfg, VALIDATION_WINDOW, scored_date="2025-09-02")


def _signals(source, frames, tmp_path, name, **attributes):
    path = tmp_path / f"{name}.py"
    path.write_text(source, encoding="utf-8")
    module = _load_module_from_file(path, name)
    _validate_signal_engine_class(module.SignalEngine)
    engine = module.SignalEngine()
    for key, value in attributes.items():
        setattr(engine, key, value)
    return engine.generate(frames)


def _with_params(source, **changes):
    body, params = ci._split_params(source)
    params.update(changes)
    return body.replace('PARAMS_JSON = """"""', 'PARAMS_JSON = """' + json.dumps(params, sort_keys=True, indent=4) + '"""')


def test_runtime_attribute_cannot_alter_scheduling(training, tmp_path):
    _, candidate = training
    identity = candidate["identity"]
    cohort = _validation_cohort(identity)
    source, clock = ci.bind_evaluation_executable(identity, cohort)
    frames = frames_for(cohort)
    baseline = _signals(source, frames, tmp_path, "baseline")
    injected = _signals(source, frames, tmp_path, "injected", approved_cohort_clock=(0, (cohort.lead,)),
                        cohort_exit_bars=[cohort.lead], params={"cohort_lead_bars": 0})
    assert set(baseline) == set(injected)
    for code in baseline:
        assert baseline[code].equals(injected[code])
    assert "approved_cohort_clock" not in source and "getattr(self" not in source
    assert clock["lead_bars"] == cohort.lead and clock["cohort_sha256"] == cohort.sha256
    assert clock["executable_sha256"] == sha256(source.encode()).hexdigest()


@pytest.mark.parametrize("exits", [[-1], [10 ** 6], [300, 299], [299, 299], [1.5]])
def test_template_refuses_unapproved_scheduled_exits(training, tmp_path, exits):
    _, candidate = training
    identity = candidate["identity"]
    cohort = _validation_cohort(identity)
    source, _ = ci.bind_evaluation_executable(identity, cohort)
    altered = _with_params(source, cohort_exit_bars=exits)
    with pytest.raises(ValueError, match="Scheduled exits"):
        _signals(altered, frames_for(cohort), tmp_path, "altered_exits")


def test_binding_refuses_changed_behavior_and_incompatible_context(training):
    _, candidate = training
    identity = candidate["identity"]
    cohort = _validation_cohort(identity)
    changed_param = deepcopy(identity)
    changed_param["executable"] = _with_params(identity["executable"], rsi_period=3)
    with pytest.raises(ValueError, match="beyond its approved clock"):
        ci.bind_evaluation_executable(changed_param, cohort)
    changed_body = deepcopy(identity)
    changed_body["executable"] = identity["executable"].replace("rolling_peak", "rolling_peak_altered")
    with pytest.raises(ValueError, match="beyond its approved clock"):
        ci.bind_evaluation_executable(changed_body, cohort)
    cfg = PipelineConfig.from_overrides(identity["config"])
    other_universe = _build_scored_grid("1D", CODES[:1], cfg, VALIDATION_WINDOW, scored_date="2025-09-02")
    with pytest.raises(ValueError, match="incompatible"):
        ci.bind_evaluation_executable(identity, other_universe)


def test_frozen_training_clock_differs_only_in_clock_parameters(training):
    _, candidate = training
    identity = candidate["identity"]
    cohort = _validation_cohort(identity)
    source, clock = ci.bind_evaluation_executable(identity, cohort)
    _, frozen = ci._split_params(identity["executable"])
    _, bound = ci._split_params(source)
    assert {key for key in frozen if frozen[key] != bound.get(key)} <= {"cohort_lead_bars", "cohort_exit_bars"}
    assert (bound["cohort_lead_bars"], bound["cohort_exit_bars"]) == (clock["lead_bars"], clock["exit_bars"])


def _resign_protocol(request, key, **changes):
    payload = {k: v for k, v in request["protocol"]["payload"].items() if k not in {"kind", "version", "expires_at"}}
    request["protocol"] = sign(key, "validation_protocol", **dict(payload, **changes))
    release = {k: v for k, v in request["release"]["payload"].items() if k not in {"kind", "version", "expires_at"}}
    request["release"] = sign(key, "validation_release", **dict(release, protocol_sha256=digest(request["protocol"]["payload"])))
    approval = {k: v for k, v in request["candidate_approval"]["payload"].items() if k not in {"kind", "version", "expires_at"}}
    request["candidate_approval"] = sign(key, "candidate_approval", **dict(approval, protocol_sha256=digest(request["protocol"]["payload"])))
    return request


def test_custody_refuses_unsigned_or_altered_clock_before_protected_read(setup_custody, monkeypatch):
    service, request, key = setup_custody
    monkeypatch.setattr(service, "_payload", lambda *_: pytest.fail("protected read before clock verification"))
    assert service.evaluate(_resign_protocol(request("clock-a"), key, cohort_sha256="0" * 64))["status"] == "denied"
    historical = request("clock-b")
    payload = dict(historical["protocol"]["payload"], version=2)
    payload.pop("cohort_sha256")
    historical["protocol"] = {"payload": payload, "signature": key.sign(json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hex()}
    assert service.evaluate(historical)["status"] == "denied"


def test_custody_evidence_records_bound_clock(setup_custody):
    service, request, _ = setup_custody
    receipt = service.evaluate(request("clock-evidence"))
    assert receipt["status"] == "completed"
    import sqlite3

    from autotrader.execution_evidence import read

    with sqlite3.connect(service.database) as conn:
        outcome = json.loads(conn.execute("SELECT outcome_json FROM attempts WHERE id=?",
                                          (receipt["attempt_id"],)).fetchone()[0])
    scope = read(service.private_evidence, outcome["evidence"])["scope"]
    clock = scope["evaluation_clock"]
    assert clock["cohort_sha256"] == scope["approvals"]["protocol"]["payload"]["cohort_sha256"]
    assert set(clock) == {"cohort_sha256", "lead_bars", "exit_bars", "scheduled_exit_opens", "executable_sha256"}


def test_historical_identity_version_is_preserved_but_cannot_authorize(training):
    source, candidate = training
    legacy = deepcopy(candidate)
    legacy["identity"]["version"] = 1
    legacy["sha256"] = digest(legacy["identity"])
    with pytest.raises(ValueError, match="predates identity version 2"):
        ci.verify_candidate(legacy, legacy["sha256"], source / "training.db.evidence")
    assert callable(ci.runtime_identity_v1)


def test_runtime_environment_or_engine_changes_refuse_candidate(training, monkeypatch):
    source, candidate = training
    evidence = source / "training.db.evidence"
    assert ci.verify_candidate(candidate, candidate["sha256"], evidence)
    monkeypatch.setenv("OMP_NUM_THREADS", "3")
    with pytest.raises(ValueError, match="environment"):
        ci.verify_candidate(candidate, candidate["sha256"], evidence)
    monkeypatch.delenv("OMP_NUM_THREADS")
    actual = ci.runtime_identity()
    changed = deepcopy(actual)
    changed["engine"]["autotrader/journal.py"] = "0" * 64
    changed["engine_sha256"] = digest(changed["engine"])
    changed["declarations"]["requirements-lock.txt"] = "0" * 64
    assert ci.runtime_differences(changed, actual) == ["engine_sha256", "declarations"]


def test_engine_identity_covers_transitive_decision_code():
    covered = {str(path.relative_to(ci._ROOT)) for path in ci.engine_files()}
    for required in (
        "autotrader/journal.py", "autotrader/registry.py", "autotrader/optimize_loop.py",
        "autotrader/validation_custody.py", "autotrader/candidate_identity.py", "autotrader/diagnostics.py",
        "autotrader/config.py", "autotrader/llm.py", "agent/backtest/validation.py",
        "agent/backtest/diagnostic_schema.py", "agent/backtest/research_access.py", "agent/backtest/runner.py",
    ):
        assert required in covered
    assert not any("/tests/" in path or path.startswith("tests/") for path in covered)
    # Imports reached only transitively (runner -> src.tools.path_utils) are covered too.
    assert any(path.startswith("agent/src/") for path in covered)


def _fake_distribution(root: Path, *, installer="pip", requested=True, record_extra=""):
    package = root / "fakepkg"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text("VALUE = 1\n")
    info = root / "fakepkg-1.0.dist-info"
    info.mkdir(exist_ok=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: fakepkg\nVersion: 1.0\n")
    (info / "INSTALLER").write_text(installer + "\n")
    if requested:
        (info / "REQUESTED").write_text("")
    elif (info / "REQUESTED").exists():
        (info / "REQUESTED").unlink()
    lines = ["fakepkg/__init__.py,,", "fakepkg-1.0.dist-info/METADATA,,", "fakepkg-1.0.dist-info/INSTALLER,,",
             "fakepkg-1.0.dist-info/RECORD,,", "../../../bin/fake,sha256=" + record_extra + ",1"]
    if requested:
        lines.append("fakepkg-1.0.dist-info/REQUESTED,,")
    (info / "RECORD").write_text("\n".join(lines) + "\n")
    return PathDistribution(info)


def test_installer_metadata_is_incidental_but_payload_is_not(tmp_path):
    base = ci._distribution_payload("fakepkg", _fake_distribution(tmp_path / "a"))
    alternate = ci._distribution_payload("fakepkg", _fake_distribution(
        tmp_path / "b", installer="uv", requested=False, record_extra="venv-path-dependent"))
    assert base == alternate
    root = tmp_path / "c"
    dist = _fake_distribution(root)
    (root / "fakepkg" / "__init__.py").write_text("VALUE = 2\n")
    assert ci._distribution_payload("fakepkg", dist)["payload_sha256"] != base["payload_sha256"]
    root = tmp_path / "d"
    dist = _fake_distribution(root)
    (root / "fakepkg" / "unlisted.py").write_text("import os\n")
    assert ci._distribution_payload("fakepkg", dist)["payload_sha256"] != base["payload_sha256"]
    root = tmp_path / "e"
    dist = _fake_distribution(root)
    (root / "fakepkg-1.0.dist-info" / "METADATA").write_text("Metadata-Version: 2.1\nName: fakepkg\nVersion: 1.0\nRequires-Dist: other\n")
    assert ci._distribution_payload("fakepkg", dist)["metadata_sha256"] != base["metadata_sha256"]


def test_startup_hooks_are_measured(tmp_path, monkeypatch):
    monkeypatch.setattr(ci.site, "getsitepackages", lambda: [str(tmp_path)])
    monkeypatch.setattr(ci.site, "getusersitepackages", lambda: str(tmp_path / "user"))
    before = ci._startup_hooks()
    (tmp_path / "inject.pth").write_text("import os\n")
    assert ci._startup_hooks() != before


def test_freeze_refuses_row_without_cohort_binding_even_when_other_checks_pass(training, monkeypatch):
    """Defense in depth: recording already refuses uncohorted trials in managed experiments."""
    from autotrader.registry import Registry

    root, _ = training
    monkeypatch.setattr("autotrader.bootstrap.STATE_ROOT", root / "state")
    registry = Registry(root / "training.db")
    try:
        trial = registry.research_leaderboard("equities")[0]["trial_id"]
        assert ci.freeze_candidate(registry, trial)["sha256"]  # genuine managed trial freezes
        genuine = registry.research_trial_locked

        def stripped(trial_id):
            row = dict(genuine(trial_id))
            row.pop("scored_cohort", None)
            return row

        monkeypatch.setattr(registry, "research_trial_locked", stripped)
        with pytest.raises(ValueError, match="cohort-bound managed"):
            ci.freeze_candidate(registry, trial)
        monkeypatch.setattr(registry, "research_trial_locked",
                            lambda trial_id: dict(genuine(trial_id), execution_evidence=None))
        with pytest.raises(ValueError, match="cohort-bound managed"):
            ci.freeze_candidate(registry, trial)
    finally:
        registry.close()
