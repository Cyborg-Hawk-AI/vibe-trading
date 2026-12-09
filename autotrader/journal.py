"""Append-only research accounting and independently checkable checkpoints."""

from __future__ import annotations

import argparse
import hashlib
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


class ResearchJournal:
    def __init__(self, connection: sqlite3.Connection):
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
        return row[0]

    def prepare_generation(self, experiment_id, generation, proposals, limit) -> list[str]:
        """Record every offered proposal and the intent for each selected evaluation."""
        with self.transaction():
            sleeve = self.running_sleeve_locked(experiment_id)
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

    def outcome_locked(self, attempt_id, status, *, trial_id=None, error=None, result_sha256=None) -> None:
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
            row = self._conn.execute(
                "SELECT payload_json FROM research_journal WHERE attempt_id = ? AND kind = 'outcome'",
                (earlier_attempt,),
            ).fetchone()
            if row is None or json.loads(row[0])["status"] not in TERMINAL_FAILURES or payload["sleeve"] != sleeve:
                raise ValueError("Retry requires an earlier unsuccessful attempt in the same sleeve")
            contexts = []
            for identifier in (previous_experiment, experiment_id):
                raw, = self._conn.execute(
                    "SELECT metadata_json FROM research_experiments WHERE id = ?", (identifier,),
                ).fetchone()
                metadata = json.loads(raw)
                contexts.append(digest({
                    "config": metadata.get("config"), "dataset": metadata.get("dataset"),
                }))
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

    def export(self, events_path: Path, checkpoint_path: Path) -> None:
        self._conn.execute("BEGIN")
        try:
            events = self.events()
            checkpoint = {"version": VERSION, "event_count": len(events),
                          "head_sha256": events[-1]["sha256"] if events else GENESIS}
            verify_checkpoint(events, checkpoint)
            for event in events:
                if event["kind"] != "outcome" or event["payload"].get("trial_id") is None:
                    continue
                row = self._conn.execute(
                    "SELECT result_json FROM research_trials WHERE id = ?", (event["payload"]["trial_id"],),
                ).fetchone()
                if row is None or digest(json.loads(row[0])) != event["payload"]["result_sha256"]:
                    raise ValueError(f"Trial projection does not match journal event {event['seq']}")
        finally:
            self._conn.rollback()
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
