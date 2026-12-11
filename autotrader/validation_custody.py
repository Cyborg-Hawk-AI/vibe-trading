"""External custodian entry point for signed, budgeted validation releases.

The private payload directory and this service's database belong to the
custodian. Research consumers receive an attempt receipt only.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sqlite3
import stat
import tempfile
import uuid
from contextlib import closing
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path

import pandas as pd
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from autotrader.candidate_identity import bind_evaluation_executable, verify_candidate
from autotrader.config import PipelineConfig
from autotrader.dataset_manifest import _unique_object
from autotrader.execution_evidence import VERSION as EVIDENCE_VERSION, completed, persist, read, reconstruct
from autotrader.journal import canonical, digest
from autotrader.scored_cohort import _build_scored_grid
from autotrader.simulator import SimulationResult, _build_config, _run_scored_execution
from autotrader.strategy_space import bars_per_year_for

SCHEMAS = {
    "validation_protocol": {"protocol_id", "attempt_limit", "lead_start", "scored_start", "scored_end",
                            "interval", "symbols", "cohort_sha256"},
    "candidate_approval": {"candidate_sha256", "protocol_id", "protocol_sha256"},
    "validation_release": {"protocol_sha256", "candidate_sha256", "dataset_id", "dataset_sha256", "release_id"},
    "holdout_seal": {"dataset_id", "dataset_sha256", "start", "end"},
    "paper_blackouts": {"ranges"},
}


#: Version 3 protocols sign the exact evaluation cohort (lead-in and scheduled exits).
#: Version 2 protocols are historical and cannot authorize an evaluation.
AUTHORIZATION_VERSION = {
    "validation_protocol": 3, "validation_release": 2, "candidate_approval": 2,
    "holdout_seal": 1, "paper_blackouts": 1,
}


def signed_record(key: Ed25519PublicKey, envelope: dict, kind: str, now: datetime) -> dict:
    payload = envelope["payload"]
    if set(envelope) != {"payload", "signature"} or set(payload) != SCHEMAS[kind] | {"kind", "version", "expires_at"}:
        raise ValueError("Unexpected custody approval schema")
    if payload["kind"] != kind or type(payload["version"]) is not int or payload["version"] != AUTHORIZATION_VERSION[kind]:
        raise ValueError("Wrong custody approval type")
    try:
        key.verify(bytes.fromhex(envelope["signature"]), canonical(payload).encode())
    except (InvalidSignature, TypeError, ValueError) as exc:
        raise ValueError("Invalid external custody signature") from exc
    expiry = payload["expires_at"]
    if not isinstance(expiry, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)", expiry):
        raise ValueError("Approval requires an unambiguous ISO 8601 expiry")
    expires = datetime.fromisoformat(expiry)
    if expires.tzinfo is None or expires <= now:
        raise ValueError("External custody approval expired")
    return payload


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", value):
        raise ValueError("Invalid custody identifier")
    return value


def _sha(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("Invalid custody digest")
    return value


class RepeatedRelease(ValueError):
    pass


class ValidationCustodian:
    """Run on the external validation host with its protected mount and ledger."""

    def __init__(self, database: Path, protected: Path, training_evidence: Path, authority: Ed25519PublicKey):
        self.database = database
        self.private_evidence = database.with_name(database.name + ".private-evidence")
        self.protected = protected.resolve(strict=True)
        self.training_evidence = training_evidence.resolve(strict=True)
        if self.protected == self.training_evidence or self.protected in self.training_evidence.parents:
            raise ValueError("Training evidence must be separate from the protected dataset directory")
        self.authority = authority
        with closing(self._connect()) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS protocols (
                    id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, budget INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS attempts (
                    id TEXT PRIMARY KEY, protocol_id TEXT, release_id TEXT,
                    candidate_sha256 TEXT, dataset_sha256 TEXT,
                    granted INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL,
                    created TEXT NOT NULL, finished TEXT, outcome_json TEXT
                );
                CREATE UNIQUE INDEX IF NOT EXISTS one_grant_per_release
                    ON attempts(release_id) WHERE granted = 1;
                CREATE INDEX IF NOT EXISTS attempts_budget ON attempts(protocol_id, granted);
                CREATE TABLE IF NOT EXISTS holdout_seals (
                    id TEXT PRIMARY KEY, dataset_sha256 TEXT NOT NULL, seal_sha256 TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS custody_events (
                    seq INTEGER PRIMARY KEY, attempt_id TEXT NOT NULL,
                    status TEXT NOT NULL, at TEXT NOT NULL, detail TEXT
                );
            """)

    def _connect(self):
        conn = sqlite3.connect(self.database, timeout=30)
        conn.execute("PRAGMA synchronous = FULL")
        return conn

    @staticmethod
    def _event(conn, attempt, status, detail=None):
        conn.execute("INSERT INTO custody_events(attempt_id,status,at,detail) VALUES (?,?,?,?)",
                     (attempt, status, datetime.now(UTC).isoformat(), detail))

    def _request(self):
        attempt = uuid.uuid4().hex
        at = datetime.now(UTC).isoformat()
        with closing(self._connect()) as conn, conn:
            conn.execute("INSERT INTO attempts(id,status,created) VALUES (?,?,?)", (attempt, "requested", at))
            self._event(conn, attempt, "requested")
        return attempt

    def _finish(self, attempt, status, *, detail=None, result=None):
        with closing(self._connect()) as conn, conn:
            previous = "reserved" if status in {"completed", "failed"} else "requested"
            updated = conn.execute(
                "UPDATE attempts SET status=?, finished=?, outcome_json=? WHERE id=? AND status=?",
                (status, datetime.now(UTC).isoformat(), canonical(result) if result is not None else None,
                 attempt, previous),
            )
            if updated.rowcount != 1:
                raise ValueError("Custody request already resolved")
            self._event(conn, attempt, status, detail)

    def _reserve(self, attempt, protocol, release, expires):
        protocol_id = _identifier(protocol["protocol_id"])
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM holdout_seals WHERE id=? OR dataset_sha256=?",
                            (release["dataset_id"], release["dataset_sha256"])).fetchone():
                raise ValueError("A sealed prospective holdout cannot enter validation")
            if expires <= datetime.now(UTC):
                raise ValueError("External custody approval expired before reservation")
            conn.execute("INSERT OR IGNORE INTO protocols VALUES (?,?,?)",
                         (protocol_id, digest(protocol), protocol["attempt_limit"]))
            stored, budget = conn.execute(
                "SELECT sha256,budget FROM protocols WHERE id=?", (protocol_id,),
            ).fetchone()
            if stored != digest(protocol):
                raise ValueError("Protocol identifier is bound to different approval")
            if conn.execute("SELECT 1 FROM attempts WHERE release_id=? AND granted=1",
                            (release["release_id"],)).fetchone():
                raise RepeatedRelease("Repeated release")
            used, = conn.execute(
                "SELECT COUNT(*) FROM attempts WHERE protocol_id=? AND granted=1", (protocol_id,),
            ).fetchone()
            if used >= budget:
                raise ValueError("Validation budget exhausted")
            conn.execute(
                """UPDATE attempts SET protocol_id=?,release_id=?,candidate_sha256=?,dataset_sha256=?,
                   granted=1,status='reserved' WHERE id=?""",
                (protocol_id, release["release_id"], release["candidate_sha256"], release["dataset_sha256"], attempt),
            )
            self._event(conn, attempt, "reserved")

    def _approved(self, request):
        now = datetime.now(UTC)
        protocol = signed_record(self.authority, request["protocol"], "validation_protocol", now)
        candidate = signed_record(self.authority, request["candidate_approval"], "candidate_approval", now)
        release = signed_record(self.authority, request["release"], "validation_release", now)
        if type(protocol["attempt_limit"]) is not int or not 1 <= protocol["attempt_limit"]:
            raise ValueError("Invalid validation attempt budget")
        if (release["protocol_sha256"] != digest(protocol)
                or candidate["protocol_sha256"] != release["protocol_sha256"]
                or candidate["protocol_id"] != protocol["protocol_id"]
                or release["candidate_sha256"] != candidate["candidate_sha256"]):
            raise ValueError("Custody approvals do not bind the same protocol and candidate")
        _identifier(release["release_id"])
        _identifier(release["dataset_id"])
        _sha(release["dataset_sha256"])
        identity = verify_candidate(request["candidate"], _sha(candidate["candidate_sha256"]), self.training_evidence)
        result = identity["result"]
        if protocol["interval"] != result["interval"] or protocol["symbols"] != list(identity["cohort"]["symbols"]):
            raise ValueError("Validation universe or interval differs from frozen candidate")
        cfg = PipelineConfig.from_overrides(identity["config"])
        train_start, protected_start = cfg.data.partition_bounds("train")
        _, protected_end = cfg.data.partition_bounds("validation")
        lower, scored, upper = (date.fromisoformat(protocol[key]).isoformat()
                                for key in ("lead_start", "scored_start", "scored_end"))
        if not train_start <= lower < scored or not protected_start <= scored < upper <= protected_end:
            raise ValueError("Requested dates exceed authorized validation or lead-in bounds")
        cohort = _build_scored_grid(result["interval"], protocol["symbols"], cfg, (lower, upper), scored_date=scored)
        if cohort.sha256 != _sha(protocol["cohort_sha256"]):
            raise ValueError("Evaluation cohort differs from the signed protocol clock")
        bind_evaluation_executable(identity, cohort)
        expiry = min(datetime.fromisoformat(item["expires_at"]) for item in (protocol, candidate, release))
        return protocol, release, identity, cfg, cohort, expiry

    def _payload(self, release, cohort):
        # No path resolution, stat, footer read, hash, or row read occurs before the reservation.
        path = self.protected / (release["dataset_id"] + ".json")
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise ValueError("Protected payload must be a regular file")
            raw = handle.read()
        if sha256(raw).hexdigest() != release["dataset_sha256"]:
            raise ValueError("Protected payload differs from external release")
        dataset = json.load(io.BytesIO(raw), object_pairs_hook=_unique_object)
        if set(dataset) != set(cohort.symbols):
            raise ValueError("Protected dataset does not match released universe")
        frames = {}
        for symbol, document in dataset.items():
            if set(document) != {"timestamps", "ohlcv"}:
                raise ValueError("Unexpected protected observation fields")
            raw_labels = document["timestamps"]
            if cohort.interval == "1D":
                if any(not isinstance(item, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT00:00:00", item)
                       for item in raw_labels):
                    raise ValueError("Daily observations require unambiguous midnight session labels")
            elif any(not isinstance(item, str) or not re.search(r"(Z|[+-]\d\d:\d\d)$", item)
                     for item in raw_labels):
                raise ValueError("Intraday observation timestamps require explicit UTC offsets")
            labels = pd.DatetimeIndex(pd.to_datetime(raw_labels, utc=True))
            labels = labels.tz_localize(None) if cohort.interval == "1D" else labels.tz_convert(cohort.timezone)
            frames[symbol] = pd.DataFrame(document["ohlcv"], columns=["open", "high", "low", "close", "volume"],
                                          index=labels, dtype=float)
        cohort.require_observations(frames)
        from backtest.runner import _sanitize_data_map

        clean = _sanitize_data_map(frames)
        cohort.require_observations(clean)
        return clean

    def evaluate(self, request: dict | bytes) -> dict:
        attempt = self._request()
        try:
            if isinstance(request, bytes):
                request = json.loads(request, object_pairs_hook=_unique_object)
            protocol, release, identity, cfg, cohort, expires = self._approved(request)
            # Link verified attempts to their scope, including replay/budget denials.
            with closing(self._connect()) as conn, conn:
                conn.execute("UPDATE attempts SET protocol_id=?,release_id=?,candidate_sha256=?,dataset_sha256=? WHERE id=?",
                             (protocol["protocol_id"], release["release_id"], release["candidate_sha256"],
                              release["dataset_sha256"], attempt))
            self._reserve(attempt, protocol, release, expires)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            status = "repeated" if isinstance(exc, RepeatedRelease) else "denied"
            self._finish(attempt, status, detail=type(exc).__name__ + ": " + str(exc)[:160])
            return {"attempt_id": attempt, "status": "denied"}

        try:
            frames = self._payload(release, cohort)
            execution, clock = self._evaluate_frozen(identity, cfg, cohort, frames)
            scope = {
                "attempt_id": attempt, "candidate_sha256": digest(identity), "evaluation_clock": clock,
                "approvals": {key: request[key] for key in ("protocol", "candidate_approval", "release")},
                "dataset_sha256": release["dataset_sha256"],
            }
            envelope = {
                "version": EVIDENCE_VERSION, "status": "completed", "scope": scope, "execution": execution,
            }
            ref = persist(self.private_evidence, envelope)
            saved = read(self.private_evidence, ref)
            if digest(saved) != digest(envelope):
                raise ValueError("Private validation evidence did not survive persistence")
            metrics = reconstruct(saved["execution"], partition="validation")
            if not metrics["ok"]:
                raise ValueError("Validation observations cannot support the predeclared scoring")
            diagnostics = self._private_diagnostics(saved, ref, identity["runtime"])
            outcome = {"evidence": ref, "diagnostics": diagnostics, "metrics": metrics}
            canonical(outcome)
        except Exception as exc:
            self._finish(attempt, "failed", detail=type(exc).__name__)
            return {"attempt_id": attempt, "status": "failed"}
        self._finish(attempt, "completed", result=outcome)
        return {"attempt_id": attempt, "status": "completed"}

    def _private_diagnostics(self, saved, ref, runtime):
        from backtest.diagnostic_schema import METHOD_CONFIG
        from backtest.models import TradeRecord
        from backtest.validation import run_validation, verify_diagnostic_run

        execution, scope = saved["execution"], saved["scope"]
        opens = {}
        trades = []
        for event in execution["events"]:
            if event["kind"] == "entry":
                opens[event["symbol"]] = event
            elif event["kind"] == "exit":
                entry = opens.pop(event["symbol"])
                trades.append(TradeRecord(
                    event["symbol"], event["direction"], entry["price"], event["price"],
                    pd.Timestamp(entry["timestamp"]), pd.Timestamp(event["timestamp"]), event["size"], 1.,
                    event["gross_pnl"], event["gross_pnl"] / entry["margin"] * 100, event["reason"],
                    event["bar"] - entry["bar"], entry["fee"] + event["fee"], entry["margin"],
                    event["price"] * event["size"],
                ))
        grid = execution["grid"][execution["cohort"]["lead_bars"]:]
        equity = pd.Series(
            [obs["equity"] for obs in execution["observations"]],
            index=pd.DatetimeIndex(pd.to_datetime([row[2] for row in grid], utc=True)),
        )
        binding = {
            "candidate_sha256": scope["candidate_sha256"], "attempt_id": scope["attempt_id"],
            "cohort_sha256": digest(execution["cohort"]), "evidence_sha256": ref["sha256"],
            "runtime_sha256": digest(runtime),
        }
        config = {"validation": METHOD_CONFIG}
        args = (config, equity, trades, execution["initial_equity"], execution["bars_per_year"])
        records = run_validation(*args, identity=binding)
        result = {"version": EVIDENCE_VERSION, "status": "completed", "diagnostic_records": records}
        diagnostics = persist(self.private_evidence, result)
        stored = read(self.private_evidence, diagnostics)
        verify_diagnostic_run(stored["diagnostic_records"], *args, binding)
        return diagnostics

    def _evaluate_frozen(self, identity, cfg, cohort, frames):
        from backtest.runner import _create_market_engine, _detect_primary_source
        from backtest.runner import _load_module_from_file, _validate_signal_engine_class

        sleeve = identity["result"]["sleeve"]
        codes = list(cohort.symbols)
        config = _build_config(codes, cfg, sleeve, cohort.interval, cohort.bounds)
        engine = _create_market_engine(_detect_primary_source(codes, "auto"), config, codes)
        engine.research_events = []
        engine.research_positions = []
        annualization = bars_per_year_for(cohort.interval, sleeve)
        # Scheduling is carried only by the bound executable bytes, never by runtime attributes.
        executable, clock = bind_evaluation_executable(identity, cohort)
        with tempfile.TemporaryDirectory(prefix="custody-run-", dir=self.database.parent) as root:
            source = Path(root) / "frozen_signal.py"
            source.write_text(executable, encoding="utf-8")
            if sha256(source.read_bytes()).hexdigest() != clock["executable_sha256"]:
                raise ValueError("Bound evaluation executable did not persist exactly")
            module = _load_module_from_file(source, f"frozen_{clock['executable_sha256']}")
            _validate_signal_engine_class(module.SignalEngine)
            signal = module.SignalEngine()
            _run_scored_execution(engine, cohort, frames, signal, Path(root), annualization)
        result = SimulationResult(
            genome=identity["result"]["genome"], gid=identity["result"]["gid"], sleeve=sleeve,
            partition="validation", interval=cohort.interval, ok=False,
        )
        return completed(engine, cohort, frames, identity["config"], {}, result, annualization), clock

    def recover(self, attempt: str, *, writer_confirmed_stopped: bool) -> None:
        if not writer_confirmed_stopped:
            raise ValueError("Confirm the custody worker is stopped before recovery")
        with closing(self._connect()) as conn, conn:
            updated = conn.execute(
                "UPDATE attempts SET status='interrupted',finished=? WHERE id=? AND status IN ('requested','reserved')",
                (datetime.now(UTC).isoformat(), attempt),
            )
            if updated.rowcount != 1:
                raise ValueError("No unresolved custody attempt")
            self._event(conn, attempt, "interrupted")

    def verify_holdout_seal(self, envelope: dict) -> dict:
        """Verify external inventory metadata. This entry point cannot open a holdout."""
        payload = signed_record(self.authority, envelope, "holdout_seal", datetime.now(UTC))
        _identifier(payload["dataset_id"])
        _sha(payload["dataset_sha256"])
        if not date(2026, 7, 1) <= date.fromisoformat(payload["start"]) < date.fromisoformat(payload["end"]):
            raise ValueError("Prospective holdout seal cannot describe historical data")
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM attempts WHERE granted=1 AND dataset_sha256=?", (payload["dataset_sha256"],),
            ).fetchone():
                raise ValueError("Previously released validation content cannot be sealed as prospective holdout")
            conn.execute("INSERT OR IGNORE INTO holdout_seals VALUES (?,?,?)",
                         (payload["dataset_id"], payload["dataset_sha256"], digest(payload)))
            saved, = conn.execute("SELECT seal_sha256 FROM holdout_seals WHERE id=?",
                                  (payload["dataset_id"],)).fetchone()
            if saved != digest(payload):
                raise ValueError("Holdout identity already committed")
        return {"dataset_id": payload["dataset_id"], "status": "sealed"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-key", type=Path, required=True, help="Authority's raw 32-byte Ed25519 public key")
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--protected-dir", type=Path, required=True)
    parser.add_argument("--training-evidence-dir", type=Path, required=True)
    parser.add_argument("request", type=Path, nargs="?")
    parser.add_argument("--recover")
    parser.add_argument("--writer-stopped", action="store_true")
    args = parser.parse_args()
    if (args.request is None) == (args.recover is None):
        parser.error("Specify one request file or one attempt to recover")
    service = ValidationCustodian(args.database, args.protected_dir, args.training_evidence_dir,
                                  Ed25519PublicKey.from_public_bytes(args.public_key.read_bytes()))
    if args.recover:
        service.recover(args.recover, writer_confirmed_stopped=args.writer_stopped)
    else:
        print(canonical(service.evaluate(args.request.read_bytes())))


if __name__ == "__main__":
    main()
