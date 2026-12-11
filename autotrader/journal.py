"""Append-only research accounting and independently checkable checkpoints."""

from __future__ import annotations

import argparse
import hashlib
import re
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS research_journal (
    seq INTEGER PRIMARY KEY,
    experiment_id TEXT REFERENCES research_experiments(id),
    attempt_id TEXT,
    kind TEXT NOT NULL,
    time_ns INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    previous_sha256 TEXT NOT NULL,
    sha256 TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS journal_experiment ON research_journal(experiment_id, seq);
CREATE INDEX IF NOT EXISTS journal_attempt ON research_journal(attempt_id, seq);
CREATE UNIQUE INDEX IF NOT EXISTS journal_attempt_transitions ON research_journal(attempt_id, kind)
    WHERE attempt_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS journal_experiment_finished ON research_journal(experiment_id)
    WHERE kind = 'experiment_finished';
"""

GENESIS = "0" * 64
VERSION = 1
TERMINAL_FAILURES = {"failed", "interrupted", "abandoned"}


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(value) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def hypothesis_fingerprint(sleeve: str, interval: str, genome: dict) -> str:
    # Integral numeric alleles can arrive as floats in serialized proposals.
    normalized = {
        key: int(value) if isinstance(value, float) and value.is_integer() else value
        for key, value in genome.items()
    }
    return digest({"sleeve": sleeve, "interval": interval, "genome": normalized})


def verify_checkpoint(events: list[dict], checkpoint: dict) -> None:
    """Verify full event history against the checkpoint retained by a reviewer."""
    previous = GENESIS
    for seq, event in enumerate(events, 1):
        record = dict(event)
        sha = record.pop("sha256", None)
        if (record.get("seq"), record.get("previous_sha256"), record.get("version")) != (
            seq, previous, VERSION
        ) or digest(record) != sha:
            raise ValueError(f"Journal integrity check failed at sequence {seq}")
        previous = sha
    if checkpoint != {"version": VERSION, "event_count": len(events), "head_sha256": previous}:
        raise ValueError("Journal does not match the independently retained checkpoint")


def trial_scores(result: dict) -> tuple:
    """Derive ranking fields from the authenticated result."""
    if result["partition"] == "train":
        return tuple(result["fitness"]) if result["fitness"] is not None else (-1.0, -1.0, -1.0)
    return int(result["gate_passed"]), result["oos_pass_rate"], result["oos_mean_window_ret"]


def retry_context(metadata: dict, interval: str) -> str:
    from dataclasses import fields
    from datetime import datetime

    from autotrader.config import (
        CapitalConfig, DataConfig, DaytradeGateConfig, FrictionConfig, GateConfig, PipelineConfig, RiskConfig,
    )

    sections = {
        "capital": CapitalConfig, "friction": FrictionConfig, "gate": GateConfig,
        "daytrade_gate": DaytradeGateConfig, "risk": RiskConfig, "data": DataConfig,
    }
    config = metadata.get("config")
    dataset = metadata.get("dataset")
    symbols = metadata.get("requested_symbols")
    if (not isinstance(config, dict) or config.keys() != sections.keys()
            or not isinstance(dataset, dict) or not isinstance(symbols, list)
            or not symbols or any(not isinstance(code, str) or not code for code in symbols)
            or len(set(symbols)) != len(symbols)):
        raise ValueError("Retry requires complete evaluation context")
    for section, cls in sections.items():
        values = config[section]
        if not isinstance(values, dict) or values.keys() != {field.name for field in fields(cls)}:
            raise ValueError("Retry requires complete evaluation configuration")
    try:
        dates = PipelineConfig.from_overrides(config).data
    except (TypeError, ValueError) as exc:
        raise ValueError("Retry requires valid evaluation configuration") from exc
    coverage = dataset.get(interval)
    if (interval not in dates.intervals or not isinstance(coverage, dict)
            or set(coverage) != set(symbols)):
        raise ValueError("Retry requires complete dataset fingerprints")
    for entry in coverage.values():
        if (not isinstance(entry, dict) or type(entry.get("bars")) is not int or entry["bars"] <= 0
                or not re.fullmatch(r"[0-9a-f]{64}", str(entry.get("sha256", "")))):
            raise ValueError("Retry requires valid dataset fingerprints")
        try:
            first = datetime.fromisoformat(entry["first_bar"])
            last = datetime.fromisoformat(entry["last_bar"])
            if (first > last or not dates.start_date <= first.date().isoformat()
                    or not last.date().isoformat() < dates.train_end_date):
                raise ValueError
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Retry requires valid dataset coverage") from exc
    return digest({"config": config, "dataset": dataset, "requested_symbols": symbols})


class ResearchJournal:
    def __init__(self, connection: sqlite3.Connection, evidence_root: Path | None = None):
        self._evidence_root = evidence_root
        self._conn = connection

    @contextmanager
    def transaction(self):
        """Serialize chain writers and roll back the event and its projection together."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._conn.commit()
        except BaseException:
            self._conn.rollback()
            raise

    @contextmanager
    def read_snapshot(self):
        """Read projections and evidence in the same SQLite snapshot."""
        self._conn.execute("BEGIN")
        try:
            yield
        finally:
            self._conn.rollback()

    def _verify_experiment(self, experiment_id, started, inputs) -> dict:
        row = self._conn.execute(
            "SELECT sleeve, partition, metadata_json FROM research_experiments WHERE id = ?",
            (experiment_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Missing experiment projection {experiment_id}")
        sleeve, partition, raw = row
        metadata = json.loads(raw)
        original = dict(metadata)
        if inputs is not None:
            if ("dataset" not in original or digest(metadata) != inputs["metadata_sha256"]
                    or digest(original.pop("dataset")) != inputs["dataset_sha256"]):
                raise ValueError(f"Experiment input projection does not match journal for {experiment_id}")
        if (sleeve != started["sleeve"] or partition != started["partition"]
                or digest(original) != started["metadata_sha256"]):
            raise ValueError(f"Experiment projection does not match journal for {experiment_id}")
        return metadata

    def experiment_metadata_locked(self, experiment_id: str, *, require_inputs=False) -> dict:
        records = {
            kind: json.loads(raw) for kind, raw in self._conn.execute(
                "SELECT kind, payload_json FROM research_journal WHERE experiment_id = ? "
                "AND kind IN ('experiment_started', 'experiment_inputs') ORDER BY seq",
                (experiment_id,),
            )
        }
        if "experiment_started" not in records or (require_inputs and "experiment_inputs" not in records):
            raise ValueError("Expected journaled experiment with complete input evidence")
        return self._verify_experiment(
            experiment_id, records["experiment_started"], records.get("experiment_inputs"),
        )

    def append_locked(self, experiment_id, kind, payload, attempt_id=None) -> None:
        if not self._conn.in_transaction:
            raise RuntimeError("Journal append requires a writer transaction")
        head = self._conn.execute(
            "SELECT seq, sha256 FROM research_journal ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        seq, previous = head or (0, GENESIS)
        now = time.time_ns()
        event = {
            "version": VERSION, "seq": seq + 1, "experiment_id": experiment_id,
            "attempt_id": attempt_id, "kind": kind, "time_ns": now,
            "payload": payload, "previous_sha256": previous,
        }
        self._conn.execute(
            "INSERT INTO research_journal VALUES (?,?,?,?,?,?,?,?)",
            (seq + 1, experiment_id, attempt_id, kind, now, canonical(payload), previous, digest(event)),
        )

    def append(self, experiment_id, kind, payload) -> None:
        """Append ancillary evidence without changing an experiment's lifecycle."""
        with self.transaction():
            self.append_locked(experiment_id, kind, payload)

    def running_sleeve_locked(self, experiment_id: str) -> str:
        row = self._conn.execute(
            """SELECT sleeve FROM research_experiments WHERE id = ? AND partition = 'train'
               AND EXISTS (SELECT 1 FROM research_journal
                           WHERE experiment_id = ? AND kind = 'experiment_started')
               AND NOT EXISTS (SELECT 1 FROM research_journal
                               WHERE experiment_id = ? AND kind = 'experiment_finished')""",
            (experiment_id, experiment_id, experiment_id),
        ).fetchone()
        if row is None:
            raise ValueError("Expected a running, journaled training experiment")
        self.experiment_metadata_locked(experiment_id)
        return row[0]

    def registration_budget_locked(self, experiment_id, additional):
        from autotrader.research_registration import managed_registration

        metadata = self.experiment_metadata_locked(experiment_id)
        registration = managed_registration(metadata)
        if registration is None:
            return None
        envelope = metadata["phase2_registration"]
        used = 0
        starts = self._conn.execute(
            "SELECT experiment_id FROM research_journal WHERE kind='experiment_started'"
        ).fetchall()
        for (other_id,) in starts:
            other = self.experiment_metadata_locked(other_id)
            registered = managed_registration(other)
            if registered is None or registered.multiplicity_family != registration.multiplicity_family:
                continue
            if other["phase2_registration"] != envelope:
                raise PermissionError("Phase 2 family registration cannot change")
            used += self._conn.execute(
                "SELECT count(*) FROM research_journal WHERE experiment_id=? AND kind='intent'", (other_id,)
            ).fetchone()[0]
        if used + additional > registration.max_evaluations:
            raise PermissionError("Registered evaluation budget exhausted")
        return envelope["sha256"]

    def prepare_generation(self, experiment_id, generation, proposals, limit) -> list[str]:
        """Record every offered proposal and the intent for each selected evaluation."""
        with self.transaction():
            sleeve = self.running_sleeve_locked(experiment_id)
            if type(limit) is not int or limit < 0:
                raise ValueError("Invalid evaluation count")
            self.registration_budget_locked(experiment_id, min(limit, len(proposals)))
            if self._conn.execute(
                "SELECT 1 FROM research_journal WHERE experiment_id = ? AND kind = 'generation_prepared' "
                "AND json_extract(payload_json, '$.generation') = ?",
                (experiment_id, generation),
            ).fetchone():
                raise ValueError("Generation already has recorded intents")
            self.append_locked(experiment_id, "generation_prepared", {
                "generation": generation, "proposal_slots": len(proposals),
            })
            attempts = []
            for slot, (genome, origin, parent_gid, interval) in enumerate(proposals):
                payload = {
                    "proposal_id": uuid.uuid4().hex, "generation": generation, "slot": slot,
                    "genome": genome, "origin": origin, "parent_gid": parent_gid,
                    "sleeve": sleeve, "interval": interval, "selected": slot < limit,
                    "hypothesis_id": hypothesis_fingerprint(sleeve, interval, genome),
                }
                self.append_locked(experiment_id, "proposal", payload)
                if slot < limit:
                    attempt_id = uuid.uuid4().hex
                    self.append_locked(experiment_id, "intent", dict(payload, retry_of=None), attempt_id)
                    attempts.append(attempt_id)
            return attempts

    def attempt_locked(self, attempt_id: str) -> tuple[str, dict, set[str]]:
        rows = self._conn.execute(
            "SELECT experiment_id, kind, payload_json FROM research_journal WHERE attempt_id = ? ORDER BY seq",
            (attempt_id,),
        ).fetchall()
        if not rows or rows[0][1] != "intent":
            raise ValueError("Unknown attempt")
        experiment_id, _, raw = rows[0]
        return experiment_id, json.loads(raw), {row[1] for row in rows}

    def dispatch(self, attempt_id: str) -> None:
        """Record the dispatch request before an evaluator can begin."""
        with self.transaction():
            experiment_id, _, kinds = self.attempt_locked(attempt_id)
            self.running_sleeve_locked(experiment_id)
            self.registration_budget_locked(experiment_id, 0)
            if kinds != {"intent"}:
                raise ValueError("Attempt is not awaiting dispatch")
            self.append_locked(experiment_id, "dispatch_requested", {}, attempt_id)

    def submitted(self, attempt_id: str) -> None:
        """Confirm the parent submitted the request or entered its inline evaluator."""
        with self.transaction():
            experiment_id, _, kinds = self.attempt_locked(attempt_id)
            self.running_sleeve_locked(experiment_id)
            if kinds != {"intent", "dispatch_requested"}:
                raise ValueError("Attempt is not awaiting submission confirmation")
            self.append_locked(experiment_id, "submitted", {}, attempt_id)

    def outcome_locked(self, attempt_id, status, *, trial_id=None, error=None, result_sha256=None, evidence=None) -> None:
        experiment_id, _, kinds = self.attempt_locked(attempt_id)
        self.running_sleeve_locked(experiment_id)
        if "outcome" in kinds:
            raise ValueError("Attempt already has an outcome")
        if status == "successful" and trial_id is None:
            raise ValueError("A successful attempt requires a persisted trial")
        if trial_id is not None and "submitted" not in kinds:
            raise ValueError("Invalid outcome without a confirmed submission")
        if status == "abandoned":
            if "dispatch_requested" in kinds:
                raise ValueError("Dispatched attempts cannot be abandoned")
        elif status not in {"successful", "failed", "interrupted"} or "dispatch_requested" not in kinds:
            raise ValueError("Invalid outcome for attempt")
        self.append_locked(experiment_id, "outcome", {
            "status": status, "trial_id": trial_id, "error": error, "result_sha256": result_sha256,
            **({"execution_evidence": evidence} if evidence is not None else {}),
        }, attempt_id)

    def outcome(self, attempt_id: str, status: str, *, error: str | None = None) -> None:
        if status not in TERMINAL_FAILURES:
            raise ValueError("A successful attempt requires a persisted trial")
        with self.transaction():
            self.outcome_locked(attempt_id, status, error=error)

    def retry(self, earlier_attempt: str, experiment_id: str) -> str:
        """Create a new intent referencing a terminal failed or unresolved attempt."""
        with self.transaction():
            sleeve = self.running_sleeve_locked(experiment_id)
            previous_experiment, payload, _ = self.attempt_locked(earlier_attempt)
            if self.registration_budget_locked(experiment_id, 1) != self.registration_budget_locked(previous_experiment, 0):
                raise PermissionError("Retry changes the Phase 2 registration")
            row = self._conn.execute(
                "SELECT payload_json FROM research_journal WHERE attempt_id = ? AND kind = 'outcome'",
                (earlier_attempt,),
            ).fetchone()
            if row is None or json.loads(row[0])["status"] not in TERMINAL_FAILURES or payload["sleeve"] != sleeve:
                raise ValueError("Retry requires an earlier unsuccessful attempt in the same sleeve")
            self.verify_projections_locked()
            contexts = [
                retry_context(self.experiment_metadata_locked(identifier, require_inputs=True), payload["interval"])
                for identifier in (previous_experiment, experiment_id)
            ]
            if contexts[0] != contexts[1]:
                raise ValueError("Retry requires the earlier attempt's evaluation context")
            attempt_id = uuid.uuid4().hex
            self.append_locked(experiment_id, "intent", dict(payload, retry_of=earlier_attempt), attempt_id)
            return attempt_id

    def finish(self, experiment_id: str, status: str, *, reason: str | None = None) -> None:
        if status not in {"completed", "failed", "interrupted"}:
            raise ValueError("Unknown experiment completion status")
        with self.transaction():
            self.running_sleeve_locked(experiment_id)
            pending = self._conn.execute(
                """SELECT i.attempt_id, EXISTS (
                      SELECT 1 FROM research_journal d WHERE d.attempt_id = i.attempt_id
                        AND d.kind = 'dispatch_requested')
                   FROM research_journal i WHERE i.experiment_id = ? AND i.kind = 'intent'
                   AND NOT EXISTS (SELECT 1 FROM research_journal o WHERE o.attempt_id = i.attempt_id
                                   AND o.kind = 'outcome') ORDER BY i.seq""",
                (experiment_id,),
            ).fetchall()
            if pending and status == "completed":
                raise ValueError("Cannot complete an experiment with unresolved attempts")
            for attempt_id, dispatched in pending:
                self.outcome_locked(attempt_id, "interrupted" if dispatched else "abandoned", error=reason)
            self.append_locked(experiment_id, "experiment_finished", {"status": status, "reason": reason})

    def recover(self, experiment_id: str) -> bool:
        """Resolve pending intents in sequence order after the original writer has stopped."""
        try:
            self.finish(experiment_id, "interrupted", reason="explicit recovery; evaluator state unconfirmed")
        except ValueError:
            if not self._conn.execute(
                "SELECT 1 FROM research_journal WHERE experiment_id = ? AND kind = 'experiment_finished'",
                (experiment_id,),
            ).fetchone():
                raise
            return False
        return True

    def accounting(self, experiment_id: str) -> dict:
        """Summarize separate proposal, hypothesis, attempt and outcome counts."""
        counts = {
            "proposal_slots": 0, "generated_proposals": 0, "intents": 0,
            "dispatch_requests": 0, "submitted": 0, "completed_evaluations": 0,
            "successful": 0, "failed": 0,
            "interrupted": 0, "abandoned": 0, "retries": 0,
        }
        hypotheses = set()
        rows = self._conn.execute(
            "SELECT kind, payload_json FROM research_journal WHERE experiment_id = ?", (experiment_id,),
        )
        for kind, raw in rows:
            payload = json.loads(raw)
            if kind == "proposal":
                counts["proposal_slots"] += 1
                counts["generated_proposals"] += payload["origin"] != "elite"
                hypotheses.add(payload["hypothesis_id"])
            elif kind == "intent":
                counts["intents"] += 1
                counts["retries"] += payload["retry_of"] is not None
                hypotheses.add(payload["hypothesis_id"])
            elif kind == "dispatch_requested":
                counts["dispatch_requests"] += 1
            elif kind == "submitted":
                counts["submitted"] += 1
            elif kind == "outcome":
                counts[payload["status"]] += 1
                counts["completed_evaluations"] += payload["trial_id"] is not None
        counts["unique_hypotheses"] = len(hypotheses)
        counts["unresolved"] = counts["intents"] - (
            counts["successful"] + counts["failed"] + counts["interrupted"] + counts["abandoned"]
        )
        return counts

    def events(self) -> list[dict]:
        rows = self._conn.execute(
            """SELECT seq, experiment_id, attempt_id, kind, time_ns, payload_json, previous_sha256, sha256
               FROM research_journal ORDER BY seq"""
        )
        return [
            {"version": VERSION, "seq": seq, "experiment_id": experiment_id, "attempt_id": attempt_id,
             "kind": kind, "time_ns": now, "payload": json.loads(raw), "previous_sha256": previous, "sha256": sha}
            for seq, experiment_id, attempt_id, kind, now, raw, previous, sha in rows
        ]

    def verify_projections_locked(self, *, evidence_partition=None) -> tuple[list[dict], dict]:
        """Check the complete managed projection, including rows excluded by ranking filters."""
        events = self.events()
        checkpoint = {"version": VERSION, "event_count": len(events),
                      "head_sha256": events[-1]["sha256"] if events else GENESIS}
        verify_checkpoint(events, checkpoint)
        starts, inputs, intents, outcomes, generations = {}, {}, {}, {}, {}
        for event in events:
            experiment_id, kind, payload = event["experiment_id"], event["kind"], event["payload"]
            attempt_id = event["attempt_id"]
            if kind == "experiment_started":
                starts[experiment_id] = payload
            elif kind == "experiment_inputs":
                inputs[experiment_id] = payload
            elif kind == "intent":
                intents[attempt_id] = (experiment_id, payload)
            elif kind == "outcome" and payload.get("trial_id") is not None:
                trial_id = payload["trial_id"]
                if trial_id in outcomes:
                    raise ValueError(f"Duplicate trial evidence {trial_id}")
                outcomes[trial_id] = (experiment_id, attempt_id, payload)
            elif kind == "generation_recorded":
                generations[experiment_id, payload["generation"]] = payload["sha256"]
        metadata = {
            experiment_id: self._verify_experiment(experiment_id, started, inputs.get(experiment_id))
            for experiment_id, started in starts.items()
        }
        from autotrader.execution_evidence import verify_result

        seen = set()
        rows = self._conn.execute(
            """SELECT id, experiment_id, generation, gid, origin, parent_gid,
                      ok, score_a, score_b, score_c, result_json FROM research_trials"""
        )
        for trial_id, experiment_id, generation, gid, origin, parent, ok, a, b, c, raw in rows:
            if trial_id not in outcomes:
                if experiment_id in starts:
                    raise ValueError(f"Managed trial {trial_id} lacks journal evidence")
                continue
            recorded_experiment, attempt_id, outcome = outcomes[trial_id]
            intent_experiment, intent = intents.get(attempt_id, (None, {}))
            result = json.loads(raw)
            if (
                not intent or experiment_id != recorded_experiment or experiment_id != intent_experiment
                or digest(result) != outcome["result_sha256"]
                or (result.get("execution_evidence") or None) != outcome.get("execution_evidence")
                or (generation, origin, parent) != (intent["generation"], intent["origin"], intent["parent_gid"])
                or gid != result["gid"] or ok != int(result["ok"])
                or (a, b, c) != trial_scores(result)
                or any(result[key] != intent[key] for key in ("sleeve", "interval", "genome"))
                or result["partition"] != starts[experiment_id]["partition"]
                or outcome["status"] != ("successful" if ok else "failed")
            ):
                raise ValueError(f"Trial projection does not match journal for trial {trial_id}")
            context = metadata[experiment_id]
            if (context.get("return_evidence_version") is not None
                    and evidence_partition in (None, starts[experiment_id]["partition"])):
                if self._evidence_root is None:
                    raise ValueError("Execution evidence store required")
                verify_result(self._evidence_root, context, result)
            seen.add(trial_id)
        if set(outcomes) != seen:
            raise ValueError("Missing journaled trial projection")
        for (experiment_id, generation), expected in generations.items():
            row = self._conn.execute(
                """SELECT best_gid, diagnostics_json, llm_memo FROM research_generations
                   WHERE experiment_id = ? AND generation = ?""",
                (experiment_id, generation),
            ).fetchone()
            if row is None or digest([row[0], json.loads(row[1]), row[2]]) != expected:
                raise ValueError("Generation projection does not match journal")
        return events, checkpoint

    def export(self, events_path: Path, checkpoint_path: Path) -> None:
        with self.read_snapshot():
            events, checkpoint = self.verify_projections_locked()
        for path, value in ((events_path, events), (checkpoint_path, checkpoint)):
            with path.open("x", encoding="utf-8") as handle:
                handle.write(canonical(value) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("export", "verify"):
        sub = commands.add_parser(command)
        sub.add_argument("events", type=Path)
        sub.add_argument("checkpoint", type=Path)
    recover = commands.add_parser("recover", help="Resolve an experiment after its original writer has stopped")
    recover.add_argument("experiment_id")
    recover.add_argument("--writer-stopped", action="store_true", required=True)
    args = parser.parse_args()
    if args.command == "verify":
        verify_checkpoint(json.loads(args.events.read_text()), json.loads(args.checkpoint.read_text()))
        print("Journal matches checkpoint.")
        return
    from autotrader.registry import Registry

    registry = Registry(args.registry)
    try:
        if args.command == "export":
            registry.journal.export(args.events, args.checkpoint)
        else:
            print("Recovered" if registry.journal.recover(args.experiment_id) else "Already finalized")
    finally:
        registry.close()


if __name__ == "__main__":
    main()
