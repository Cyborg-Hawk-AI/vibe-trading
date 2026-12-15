"""Synthetic-only tests of the candidate and external custody interface."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
import json
import sqlite3

import pandas as pd
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from autotrader.candidate_identity import freeze_candidate, require_exact_replay, verify_candidate
from autotrader.config import PipelineConfig
from autotrader.data import write_frames
from autotrader.journal import canonical, digest
from autotrader.optimize_loop import evolve_sleeve
from autotrader.registry import Registry
from autotrader.scored_cohort import _build_scored_grid, build_scored_cohort
from autotrader.tests.test_dataset_manifest import approve, write_test_manifest
from autotrader.tests.test_scored_cohort import CODES, frames_for
from autotrader.validation_custody import AUTHORIZATION_VERSION, ValidationCustodian


def sign(key, kind, **fields):
    expires = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    payload = dict(version=AUTHORIZATION_VERSION[kind], kind=kind, expires_at=expires, **fields)
    return {"payload": payload, "signature": key.sign(canonical(payload).encode()).hex()}


@pytest.fixture(scope="module")
def training(tmp_path_factory):
    root = tmp_path_factory.mktemp("custody-training")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("autotrader.bootstrap.STATE_ROOT", root / "state")
        patch.setattr("autotrader.bootstrap.RUNS_ROOT", root / "runs")
        cfg = PipelineConfig()
        cfg.llm.disabled = True
        cfg.data.equity_universe_size = 2
        cfg.evolution.generations = 1
        cfg.evolution.population_size = 2
        cohort = build_scored_cohort("1D", CODES, cfg)
        write_frames(frames_for(cohort), snapshot="frozen")
        path, _ = write_test_manifest("frozen", CODES, cohort.bounds)
        approve(path, root, patch)
        registry = Registry(root / "training.db")
        result = evolve_sleeve("equities", cfg, registry, snapshot="frozen")
        frozen = freeze_candidate(registry, result["leaderboard"][0]["trial_id"])
        registry.close()
    return root, frozen


@pytest.fixture
def setup_custody(tmp_path, training):
    source, candidate = training
    authority = Ed25519PrivateKey.generate()
    private = tmp_path / "external-payloads"
    private.mkdir()
    service = ValidationCustodian(tmp_path / "external.db", private, source / "training.db.evidence",
                                  authority.public_key())
    cfg = PipelineConfig.from_overrides(candidate["identity"]["config"])
    cohort = _build_scored_grid("1D", CODES, cfg, ("2024-07-01", "2025-11-04"), scored_date="2025-09-02")
    protocol = sign(authority, "validation_protocol", protocol_id="demo", attempt_limit=2,
                    lead_start="2024-07-01", scored_start="2025-09-02", scored_end="2025-11-04",
                    interval="1D", symbols=CODES, cohort_sha256=cohort.sha256)
    approval = sign(authority, "candidate_approval", candidate_sha256=candidate["sha256"], protocol_id="demo",
                    protocol_sha256=digest(protocol["payload"]))
    dataset = {code: {"timestamps": [ts.isoformat() for ts in frame.index], "ohlcv": frame.to_numpy().tolist()}
               for code, frame in frames_for(cohort).items()}
    raw = canonical(dataset).encode()
    (private / "synthetic.json").write_bytes(raw)

    def request(nonce, dataset_sha256=sha256(raw).hexdigest(), candidate_request=candidate):
        return {
            "protocol": protocol, "candidate_approval": approval, "candidate": candidate_request,
            "release": sign(authority, "validation_release", protocol_sha256=digest(protocol["payload"]),
                            candidate_sha256=candidate["sha256"], dataset_id="synthetic",
                            dataset_sha256=dataset_sha256, release_id=nonce),
        }

    return service, request, authority


def test_freeze_and_independent_candidate_verification(training, monkeypatch):
    source, candidate = training
    evidence_root = source / "training.db.evidence"
    identity = verify_candidate(candidate, candidate["sha256"], evidence_root)
    require_exact_replay(identity, config=identity["config"], cohort=identity["cohort"], dataset=identity["dataset"])
    assert identity["lineage"]["genome"] == identity["result"]["genome"]
    altered = deepcopy(candidate)
    altered["identity"]["executable"] += "\n# changed\n"
    altered["sha256"] = digest(altered["identity"])
    with pytest.raises(ValueError, match="independent approval"):
        verify_candidate(altered, candidate["sha256"], evidence_root)
    with pytest.raises(ValueError, match="new experiment"):
        require_exact_replay(identity, config={}, cohort=identity["cohort"], dataset=identity["dataset"])
    real_runtime = identity["runtime"]
    changed_runtime = deepcopy(real_runtime)
    changed_runtime["dependencies"]["numpy"]["payload_sha256"] = "0" * 64
    monkeypatch.setattr("autotrader.candidate_identity.runtime_identity", lambda: changed_runtime)
    with pytest.raises(ValueError, match="dependency context"):
        verify_candidate(candidate, candidate["sha256"], evidence_root)


def test_corrupt_training_evidence_denies_before_any_protected_read(setup_custody, monkeypatch, tmp_path):
    service, request, _ = setup_custody
    empty = tmp_path / "empty"
    empty.mkdir()
    service.training_evidence = empty
    monkeypatch.setattr(service, "_payload", lambda *_: pytest.fail("unauthorized protected read"))
    assert service.evaluate(request("corrupt-evidence"))["status"] == "denied"


def test_signed_release_operates_without_exporting_validation(setup_custody, training, monkeypatch, tmp_path):
    service, request, authority = setup_custody
    original = service._payload

    def observe(release, cohort):
        with sqlite3.connect(service.database) as conn:
            assert conn.execute("SELECT granted,status FROM attempts WHERE release_id=?",
                                (release["release_id"],)).fetchone() == (1, "reserved")
        return original(release, cohort)

    monkeypatch.setattr(service, "_payload", observe)
    unauthorized = request("forged")
    unauthorized["release"]["payload"]["dataset_id"] = "wrong"
    assert service.evaluate(unauthorized)["status"] == "denied"
    receipt = service.evaluate(request("legitimate"))
    assert receipt["status"] == "completed" and set(receipt) == {"status", "attempt_id"}
    assert service.evaluate(request("legitimate"))["status"] == "denied"
    with sqlite3.connect(service.database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM attempts WHERE granted=1").fetchone() == (1,)
        assert conn.execute("SELECT COUNT(*) FROM custody_events WHERE status='repeated'").fetchone() == (1,)
        private = json.loads(conn.execute("SELECT outcome_json FROM attempts WHERE id=?", (receipt["attempt_id"],)).fetchone()[0])
        from autotrader.execution_evidence import read

        saved = read(service.private_evidence, private["evidence"])
        diagnostics = read(service.private_evidence, private["diagnostics"])["diagnostic_records"]
        assert set(diagnostics) == {"monte_carlo", "bootstrap", "walk_forward"}
        assert all(record["identity"]["evidence_sha256"] == private["evidence"]["sha256"]
                   for record in diagnostics.values())
        assert saved["scope"]["attempt_id"] == receipt["attempt_id"]
        assert saved["execution"]["evaluation"]["partition"] == "validation"
        assert len(saved["execution"]["observations"]) == saved["execution"]["cohort"]["scored_bars"]
    registry = Registry(training[0] / "training.db")
    registry.export_json(tmp_path / "shared.json")
    registry.close()
    assert receipt["attempt_id"] not in (tmp_path / "shared.json").read_text()
    seal = sign(authority, "holdout_seal", dataset_id="prospective", dataset_sha256="1" * 64,
                start="2026-07-01", end="2027-01-01")
    assert service.verify_holdout_seal(seal) == {"dataset_id": "prospective", "status": "sealed"}
    wrong_release = request("holdout")
    wrong_release["release"] = seal
    assert service.evaluate(wrong_release)["status"] == "denied"
    assert service.evaluate(request("sealed-alias", "1" * 64))["status"] == "denied"
    with sqlite3.connect(service.database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM attempts WHERE granted=1").fetchone() == (1,)


def test_concurrent_budget_exhaustion_and_failed_access(setup_custody, monkeypatch):
    service, request, _ = setup_custody
    reads = []

    def fail(release, cohort):
        reads.append(release["release_id"])
        raise OSError("synthetic custody failure")

    monkeypatch.setattr(service, "_payload", fail)
    with ThreadPoolExecutor(max_workers=4) as pool:
        receipts = list(pool.map(lambda i: service.evaluate(request(f"release-{i}")), range(4)))
    assert sorted(r["status"] for r in receipts) == ["denied", "denied", "failed", "failed"]
    assert len(reads) == 2
    with sqlite3.connect(service.database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM attempts WHERE granted=1").fetchone() == (2,)


def test_interrupted_reservation_and_failed_hash_are_charged(setup_custody, monkeypatch):
    service, request, _ = setup_custody
    original = service._payload

    def interrupt(*_):
        raise KeyboardInterrupt

    monkeypatch.setattr(service, "_payload", interrupt)
    with pytest.raises(KeyboardInterrupt):
        service.evaluate(request("interrupted"))
    with sqlite3.connect(service.database) as conn:
        attempt, = conn.execute("SELECT id FROM attempts WHERE status='reserved' AND granted=1").fetchone()
    service.recover(attempt, writer_confirmed_stopped=True)
    monkeypatch.setattr(service, "_payload", original)
    assert service.evaluate(request("wrong-hash", "0" * 64))["status"] == "failed"
    assert service.evaluate(request("exhausted"))["status"] == "denied"


def test_paper_lead_in_and_prospective_blackouts(tmp_path, monkeypatch):
    from autotrader.paper_boundary import require_paper_observations, require_paper_range
    from autotrader.paper_trader import load_paper_data_map
    from autotrader.tests.test_scored_cohort import genome

    with pytest.raises(PermissionError):
        require_paper_observations({"AAPL.US": pd.DataFrame({"close": [1.]},
                                                          index=pd.DatetimeIndex(["2026-06-30"]))})
    key = Ed25519PrivateKey.generate()
    key_path, record = tmp_path / "key.pub", tmp_path / "blackouts.json"
    key_path.write_bytes(key.public_key().public_bytes_raw())
    record.write_text(json.dumps(sign(key, "paper_blackouts", ranges=[["2026-09-01", "2026-09-30"]])))
    monkeypatch.setenv("AUTOTRADER_PAPER_BLACKOUT_PUBLIC_KEY", str(key_path))
    monkeypatch.setenv("AUTOTRADER_PAPER_BLACKOUT_RECORD", str(record))
    require_paper_range("2026-11-01", "2026-11-02")

    from autotrader.data import load_snapshot
    from pyarrow.parquet import ParquetFile

    monkeypatch.setattr("autotrader.bootstrap.STATE_ROOT", tmp_path / "paper-state")
    write_frames({"AAPL.US": pd.DataFrame({"close": [1., 2.]},
                                         index=pd.DatetimeIndex(["2026-09-01", "2026-11-01"]))},
                 snapshot="paper")
    with monkeypatch.context() as parquet:
        parquet.setattr(ParquetFile, "read", lambda *_a, **_k: pytest.fail("protected rows decoded"))
        with pytest.raises(PermissionError):
            load_snapshot("paper", ["AAPL.US"], bounds=("2026-11-01", "2026-11-02"), range_guard=require_paper_range)


    class PaperDate(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 1)

    monkeypatch.setattr("autotrader.paper_trader.dt.date", PaperDate)
    monkeypatch.setattr("autotrader.paper_trader.load_snapshot", lambda *_a, **_k: pytest.fail("paper lead-in read"))
    with pytest.raises(PermissionError):
        load_paper_data_map(genome(), PipelineConfig(), ["AAPL.US"], refetch=False)


@pytest.mark.parametrize("runtime_matches", [True, False], ids=["matching-runtime", "changed-runtime"])
def test_external_cli_returns_receipt_only(setup_custody, tmp_path, runtime_matches):
    import subprocess
    import sys

    service, request, authority = setup_custody
    request_path = tmp_path / "synthetic-request.json"
    signed_request = request("cli-release")
    request_path.write_text(canonical(signed_request), encoding="utf-8")
    runtime_env = signed_request["candidate"]["identity"]["runtime"]["environment"]
    # Reproduce only the bound, non-secret settings of this synthetic training run.
    child_env = {"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"}
    child_env.update({name: value for name, value in runtime_env.items() if value is not None})
    if not runtime_matches:
        original = runtime_env["OPENBLAS_NUM_THREADS"]
        child_env["OPENBLAS_NUM_THREADS"] = "2" if original == "1" else "1"
    public_path = tmp_path / "synthetic-authority.pub"
    public_path.write_bytes(authority.public_key().public_bytes_raw())
    completed = subprocess.run(
        [sys.executable, "-m", "autotrader.validation_custody",
         "--public-key", str(public_path), "--database", str(service.database),
         "--protected-dir", str(service.protected), "--training-evidence-dir", str(service.training_evidence),
         str(request_path)],
        check=True, capture_output=True, text=True,
        env=child_env,
    )
    receipt = json.loads(completed.stdout)
    assert set(receipt) == {"attempt_id", "status"}
    if not runtime_matches:
        assert receipt["status"] == "denied"
        with sqlite3.connect(service.database) as conn:
            events = conn.execute(
                "SELECT status,detail FROM custody_events WHERE attempt_id=? ORDER BY seq",
                (receipt["attempt_id"],),
            ).fetchall()
            attempt = conn.execute(
                "SELECT granted,outcome_json FROM attempts WHERE id=?", (receipt["attempt_id"],),
            ).fetchone()
        assert [status for status, _ in events] == ["requested", "denied"]
        assert "dependency context changed: environment" in events[-1][1]
        assert attempt == (0, None)
        return

    assert receipt["status"] == "completed"
    with sqlite3.connect(service.database) as conn:
        conn.row_factory = sqlite3.Row
        events = conn.execute("SELECT status,at FROM custody_events WHERE attempt_id=? ORDER BY seq",
                              (receipt["attempt_id"],)).fetchall()
    (tmp_path / "public-receipt.json").write_text(canonical(receipt) + "\n")
    (tmp_path / "synthetic-custody-events.json").write_text(canonical([dict(event) for event in events]) + "\n")
    assert [event["status"] for event in events] == ["requested", "reserved", "completed"]


@pytest.mark.parametrize("change", [
    {"attempt_limit": 30}, {"scored_start": "2025-09-03"}, {"protocol_id": "other"},
])
def test_old_candidate_approval_cannot_authorize_changed_protocol(setup_custody, monkeypatch, change):
    service, request, key = setup_custody
    proposal = request("stale")
    protocol = {k: v for k, v in proposal["protocol"]["payload"].items() if k not in {"kind", "version", "expires_at"}}
    proposal["protocol"] = sign(key, "validation_protocol", **dict(protocol, **change))
    release = {k: v for k, v in proposal["release"]["payload"].items() if k not in {"kind", "version", "expires_at"}}
    proposal["release"] = sign(key, "validation_release", **dict(release, protocol_sha256=digest(proposal["protocol"]["payload"])))
    monkeypatch.setattr("autotrader.validation_custody.verify_candidate", lambda *_: pytest.fail("stale scope accepted"))
    assert service.evaluate(proposal)["status"] == "denied"


def test_seal_rejects_conflicting_dates(setup_custody):
    service, _, key = setup_custody
    fields = dict(dataset_id="seal-identity", dataset_sha256="b" * 64, start="2026-08-01", end="2026-12-01")
    original = sign(key, "holdout_seal", **fields)
    assert service.verify_holdout_seal(original)["status"] == "sealed"
    assert service.verify_holdout_seal(original)["status"] == "sealed"
    with pytest.raises(ValueError, match="identity"):
        service.verify_holdout_seal(sign(key, "holdout_seal", **dict(fields, end="2026-12-02")))


def test_validation_cannot_commit_after_private_evidence_write_failure(setup_custody, monkeypatch):
    service, request, _ = setup_custody

    def unavailable(*_):
        raise OSError("fixture write failure")

    monkeypatch.setattr("autotrader.validation_custody.persist", unavailable)
    receipt = service.evaluate(request("no-durable-evidence"))
    assert receipt["status"] == "failed"
    with sqlite3.connect(service.database) as conn:
        assert conn.execute("SELECT granted,status,outcome_json FROM attempts WHERE id=?",
                            (receipt["attempt_id"],)).fetchone() == (1, "failed", None)


def test_signed_ambiguous_expiry_and_malformed_payload_fail_closed(setup_custody, monkeypatch):
    service, request, key = setup_custody
    monkeypatch.setattr(service, "_payload", lambda *_: pytest.fail("unauthorized read"))
    for changes in ({"expires_at": "2026-12-09T23:00:00"}, {"unrelated": 123}):
        proposal = request("bad-metadata")
        payload = dict(proposal["protocol"]["payload"], **changes)
        proposal["protocol"] = {"payload": payload, "signature": key.sign(canonical(payload).encode()).hex()}
        assert service.evaluate(proposal)["status"] == "denied"


def test_unapproved_observation_fails_after_reservation(setup_custody):
    service, request, _ = setup_custody
    target = service.protected / "synthetic.json"
    data = json.loads(target.read_bytes())
    data["AAPL.US"]["timestamps"][0] += "+00:00"
    raw = canonical(data).encode()
    target.write_bytes(raw)
    receipt = service.evaluate(request("unexpected-timestamp", sha256(raw).hexdigest()))
    assert receipt["status"] == "failed"
    with sqlite3.connect(service.database) as conn:
        assert conn.execute("SELECT granted,status FROM attempts WHERE id=?",
                            (receipt["attempt_id"],)).fetchone() == (1, "failed")
