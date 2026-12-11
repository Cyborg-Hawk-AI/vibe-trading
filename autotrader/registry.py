"""SQLite registry for append-only training trials and frozen validation.

Legacy results and generations remain readable through the legacy methods.
Research experiments, their trial lineage, and their partition-specific
leaderboards use the research tables.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from autotrader.bootstrap import state_dir
from autotrader.journal import SCHEMA as JOURNAL_SCHEMA, ResearchJournal, digest, trial_scores
from autotrader.llm import redact_text

_SCHEMA = """
CREATE TABLE IF NOT EXISTS strategies (
    gid TEXT NOT NULL,
    sleeve TEXT NOT NULL,
    generation INTEGER NOT NULL,
    parent_gid TEXT,
    genome_json TEXT NOT NULL,
    origin TEXT NOT NULL,            -- seed | mutation | biased_mutation | crossover | llm_proposal
    created_at REAL NOT NULL,
    PRIMARY KEY (gid, sleeve)
);
CREATE TABLE IF NOT EXISTS results (
    gid TEXT NOT NULL,
    sleeve TEXT NOT NULL,
    generation INTEGER NOT NULL,
    ok INTEGER NOT NULL,
    error TEXT,
    total_return REAL,
    max_drawdown REAL,
    sharpe REAL,
    trade_count INTEGER,
    win_rate REAL,
    train_pass_rate REAL,
    oos_pass_rate REAL,
    train_mean_window_ret REAL,
    train_sharpe REAL,
    oos_mean_window_ret REAL,
    gate_passed INTEGER,
    windows_json TEXT,
    diagnostics_json TEXT,
    created_at REAL NOT NULL,
    PRIMARY KEY (gid, sleeve)
);
CREATE TABLE IF NOT EXISTS generations (
    sleeve TEXT NOT NULL,
    generation INTEGER NOT NULL,
    best_gid TEXT,
    best_fitness_json TEXT,
    failure_counts_json TEXT,
    llm_memo TEXT,
    created_at REAL NOT NULL,
    PRIMARY KEY (sleeve, generation)
);
CREATE TABLE IF NOT EXISTS committee_reviews (
    gid TEXT NOT NULL,
    sleeve TEXT NOT NULL,
    ticker TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    decision TEXT,
    report_json TEXT,
    created_at REAL NOT NULL,
    PRIMARY KEY (gid, sleeve, ticker, trade_date)
);
CREATE TABLE IF NOT EXISTS research_experiments (
    id TEXT PRIMARY KEY,
    sleeve TEXT NOT NULL,
    partition TEXT NOT NULL CHECK (partition IN ('train', 'validation')),
    metadata_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS research_trials (
    id INTEGER PRIMARY KEY,
    experiment_id TEXT NOT NULL REFERENCES research_experiments(id),
    generation INTEGER NOT NULL,
    gid TEXT NOT NULL,
    origin TEXT NOT NULL,
    parent_gid TEXT,
    ok INTEGER NOT NULL,
    score_a REAL,
    score_b REAL,
    score_c REAL,
    result_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS research_trials_experiment ON research_trials(experiment_id);
CREATE TABLE IF NOT EXISTS research_generations (
    experiment_id TEXT NOT NULL REFERENCES research_experiments(id),
    generation INTEGER NOT NULL,
    best_gid TEXT NOT NULL,
    diagnostics_json TEXT NOT NULL,
    llm_memo TEXT NOT NULL,
    PRIMARY KEY (experiment_id, generation)
);
CREATE TABLE IF NOT EXISTS frozen_candidates (
    id TEXT PRIMARY KEY,
    trial_id INTEGER NOT NULL UNIQUE REFERENCES research_trials(id),
    created_at REAL NOT NULL
);
"""


class Registry:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else state_dir() / "registry.db"
        self._conn = sqlite3.connect(str(self.path), timeout=30)
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA synchronous = FULL")
        self._conn.executescript(_SCHEMA + JOURNAL_SCHEMA)
        self.evidence_root = self.path.with_name(self.path.name + ".evidence")
        self.journal = ResearchJournal(self._conn, self.evidence_root)
        with self.journal.transaction():
            columns = {row[1] for row in self._conn.execute("PRAGMA table_info(results)")}
            if "train_sharpe" not in columns:
                self._conn.execute("ALTER TABLE results ADD COLUMN train_sharpe REAL")

    def close(self) -> None:
        self._conn.close()

    # -- strategies ---------------------------------------------------------

    def record_strategy(
        self,
        gid: str,
        sleeve: str,
        generation: int,
        genome: dict[str, Any],
        origin: str,
        parent_gid: str | None = None,
    ) -> None:
        self._conn.execute(
            "INSERT OR IGNORE INTO strategies VALUES (?,?,?,?,?,?,?)",
            (gid, sleeve, generation, parent_gid, json.dumps(genome, sort_keys=True),
             origin, time.time()),
        )
        self._conn.commit()

    # -- results ------------------------------------------------------------
    def record_result(
        self,
        sim_result: Any,
        generation: int,
        diagnostics: dict[str, Any] | None = None,
    ) -> None:
        r = sim_result
        self._conn.execute(
            """
            INSERT OR REPLACE INTO results (
                gid, sleeve, generation, ok, error,
                total_return, max_drawdown, sharpe,
                trade_count, win_rate,
                train_pass_rate, oos_pass_rate,
                train_mean_window_ret, train_sharpe,
                oos_mean_window_ret, gate_passed,
                windows_json, diagnostics_json,
                created_at
            ) VALUES (
                ?, ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?,
                ?, ?,
                ?, ?,
                ?, ?,
                ?, ?,
                ?
            )
            """,
            (
                r.gid, r.sleeve, generation,
                int(r.ok), r.error,
                r.total_return, r.max_drawdown,
                r.sharpe, r.trade_count, r.win_rate,
                r.train_pass_rate, r.oos_pass_rate,
                r.train_mean_window_ret,
                r.train_sharpe,
                r.oos_mean_window_ret,
                int(r.gate_passed),
                json.dumps([vars(w) for w in r.windows]),
                json.dumps(diagnostics or {}),
                time.time(),
            ),
        )
        self._conn.commit()

    def record_generation(
        self,
        sleeve: str,
        generation: int,
        best_gid: str,
        best_fitness: tuple,
        failure_counts: dict[str, int],
        llm_memo: str = "",
    ) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO generations VALUES (?,?,?,?,?,?,?)",
            (sleeve, generation, best_gid, json.dumps(list(best_fitness)),
             json.dumps(failure_counts), llm_memo, time.time()),
        )
        self._conn.commit()

    def record_committee_review(
        self, gid: str, sleeve: str, ticker: str, trade_date: str,
        decision: str, report: dict[str, Any],
    ) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO committee_reviews VALUES (?,?,?,?,?,?,?)",
            (gid, sleeve, ticker, trade_date, decision, json.dumps(report), time.time()),
        )
        self._conn.commit()

    # -- queries ------------------------------------------------------------

    def start_experiment(self, sleeve: str, partition: str, metadata: dict) -> str:
        from autotrader.research_registration import managed_registration

        registration = managed_registration(metadata)
        if registration is not None and partition != "train":
            raise PermissionError("Phase 2 registration is development-only")
        experiment_id = uuid.uuid4().hex
        with self.journal.transaction():
            self._conn.execute(
                "INSERT INTO research_experiments VALUES (?,?,?,?,?)",
                (experiment_id, sleeve, partition, json.dumps(metadata, allow_nan=False), time.time()),
            )
            self.journal.append_locked(experiment_id, "experiment_started", {
                "sleeve": sleeve, "partition": partition, "metadata_sha256": digest(metadata),
            })
            if registration is not None:
                self.journal.registration_budget_locked(experiment_id, 0)
        return experiment_id

    def record_experiment_inputs(self, experiment_id: str, dataset: dict) -> None:
        with self.journal.transaction():
            self.journal.running_sleeve_locked(experiment_id)
            metadata = self.journal.experiment_metadata_locked(experiment_id)
            if self._conn.execute(
                "SELECT 1 FROM research_journal WHERE experiment_id = ? AND kind = 'intent'",
                (experiment_id,),
            ).fetchone():
                raise ValueError("Experiment inputs must be recorded before evaluation intent")
            if "dataset" in metadata:
                raise ValueError("Experiment input fingerprint already exists")
            metadata["dataset"] = dataset
            self._conn.execute(
                "UPDATE research_experiments SET metadata_json = ? WHERE id = ?",
                (json.dumps(metadata, allow_nan=False), experiment_id),
            )
            self.journal.append_locked(experiment_id, "experiment_inputs", {
                "metadata_sha256": digest(metadata), "dataset_sha256": digest(dataset),
            })

    def record_attempt_result(self, attempt_id: str, result: dict) -> None:
        """Commit the trial projection and terminal attempt event atomically."""
        with self.journal.transaction():
            experiment_id, intent, _ = self.journal.attempt_locked(attempt_id)
            if any(result[key] != intent[key] for key in ("genome", "interval", "sleeve")):
                raise ValueError("Trial does not match evaluation intent")
            metadata = self.journal.experiment_metadata_locked(experiment_id)
            cohort = metadata.get("scored_cohort")
            if cohort is not None:
                expected = {key: cohort[key] for key in ("scored_start", "scored_end", "scored_bars")}
                expected["sha256"] = digest(cohort)
                if intent["interval"] != cohort["interval"] or result.get("scored_cohort") != expected:
                    raise ValueError("Trial does not match the predeclared scored cohort")
            result = dict(result, error=redact_text(result.get("error") or ""))
            if metadata.get("return_evidence_version") is not None:
                from autotrader.execution_evidence import persist, verify_result

                if not result.get("execution_evidence") and not result["ok"]:
                    result["execution_evidence"] = persist(self.evidence_root, {
                        "version": metadata["return_evidence_version"], "status": "failed", "error": result["error"],
                        "evaluation": {key: result[key] for key in ("gid", "genome", "sleeve", "interval", "partition")},
                        "cohort": metadata["scored_cohort"],
                        "config": metadata["config"], "dataset": metadata["dataset"],
                    })
                verify_result(self.evidence_root, metadata, result)

            trial_id = self._insert_trial(
                experiment_id, intent["generation"], result, intent["origin"], intent["parent_gid"],
            )
            self.journal.outcome_locked(
                attempt_id, "successful" if result["ok"] else "failed",
                trial_id=trial_id, error=redact_text(result.get("error") or "") or None,
                result_sha256=digest(result),
                evidence=result.get("execution_evidence") or None,
            )

    def record_trial(
        self, experiment_id: str, generation: int, result: dict,
        origin: str, parent_gid: str | None = None,
    ) -> None:
        """Compatibility API for recording historical or externally produced trial rows."""
        with self.journal.transaction():
            managed = self._conn.execute(
                "SELECT 1 FROM research_journal WHERE experiment_id = ? AND kind = 'experiment_started'",
                (experiment_id,),
            ).fetchone()
            if managed is not None:
                raise ValueError("Journaled experiments must record results against a dispatched attempt")
            self._insert_trial(experiment_id, generation, result, origin, parent_gid)

    def _insert_trial(self, experiment_id, generation, result, origin, parent_gid) -> int:
        sleeve, partition = self._conn.execute(
            "SELECT sleeve, partition FROM research_experiments WHERE id = ?",
            (experiment_id,),
        ).fetchone()
        if (result["sleeve"], result["partition"]) != (sleeve, partition):
            raise ValueError("Trial does not match experiment sleeve and partition")
        if partition == "train":
            if result["gate_passed"]:
                raise ValueError("Training cannot record a promotion pass")
        else:
            from autotrader.simulator import incomplete_validation_methods

            if result["ok"] and incomplete_validation_methods(result.get("validation", {})):
                raise ValueError("Successful validation requires all advanced methods")
        row = self._conn.execute(
            """INSERT INTO research_trials (
                experiment_id, generation, gid, origin, parent_gid, ok,
                score_a, score_b, score_c, result_json
            ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (experiment_id, generation, result["gid"], origin, parent_gid,
             int(result["ok"]), *trial_scores(result), json.dumps(result, allow_nan=False)),
        )
        return row.lastrowid

    def record_research_generation(
        self, experiment_id: str, generation: int, best_gid: str,
        diagnostics: dict, memo: str,
    ) -> None:
        with self.journal.transaction():
            self.journal.running_sleeve_locked(experiment_id)
            self._conn.execute(
                "INSERT INTO research_generations VALUES (?,?,?,?,?)",
                (experiment_id, generation, best_gid, json.dumps(diagnostics), memo),
            )
            self.journal.append_locked(experiment_id, "generation_recorded", {
                "generation": generation, "sha256": digest([best_gid, diagnostics, memo]),
            })

    def _partition_leaderboard(
        self, sleeve: str, partition: str, limit: int, experiment_id: str | None,
    ) -> list[dict]:
        managed_only = partition == "train" and experiment_id is None
        if managed_only:
            # The default ranking is managed-only: retained legacy (uncohorted) experiments
            # are never selected, even when no managed experiment exists. They remain
            # readable only by explicit experiment_id, flagged managed=False.
            row = self._conn.execute(
                """SELECT e.id FROM research_experiments e
                   WHERE e.sleeve = ? AND e.partition = 'train'
                     AND json_type(e.metadata_json, '$.scored_cohort') = 'object'
                     AND EXISTS (SELECT 1 FROM research_trials t WHERE t.experiment_id = e.id)
                   ORDER BY e.created_at DESC, e.id DESC LIMIT 1""",
                (sleeve,),
            ).fetchone()
            if row is None:
                return []
            experiment_id = row[0]
        if partition == "train":
            intervals, = self._conn.execute(
                """SELECT COUNT(DISTINCT json_extract(result_json, '$.interval'))
                   FROM research_trials WHERE experiment_id = ? AND ok = 1""",
                (experiment_id,),
            ).fetchone()
            if intervals > 1:
                # Retained pre-cohort results may contain mixed intervals.
                # There is no defensible single leaderboard for that experiment.
                return []
        cur = self._conn.execute(
            """SELECT t.id, t.experiment_id, t.generation, t.result_json, e.metadata_json
               FROM research_trials t JOIN research_experiments e ON e.id = t.experiment_id
               WHERE e.sleeve = ? AND e.partition = ? AND t.ok = 1
                 AND (? IS NULL OR e.id = ?)
               ORDER BY score_a DESC, score_b DESC, score_c DESC, t.generation, t.gid, t.id
               LIMIT ?""",
            (sleeve, partition, experiment_id, experiment_id, limit),
        )
        from autotrader.candidate_identity import is_managed_trial

        rows = []
        for trial, experiment, gen, result, metadata in cur:
            row = dict(json.loads(result), trial_id=trial, experiment_id=experiment, generation=gen)
            row["managed"] = is_managed_trial(row, json.loads(metadata))
            if row["managed"] or not managed_only:
                rows.append(row)
        return rows

    def research_leaderboard(
        self, sleeve: str, limit: int = 10, *, experiment_id: str | None = None,
    ) -> list[dict]:
        with self.journal.read_snapshot():
            self.journal.verify_projections_locked()
            return self._partition_leaderboard(sleeve, "train", limit, experiment_id)

    def training_trade_count(self) -> int:
        with self.journal.read_snapshot():
            self.journal.verify_projections_locked()
            return self._conn.execute(
                """SELECT COALESCE(SUM(json_extract(t.result_json, '$.trade_count')), 0)
                   FROM research_trials t JOIN research_experiments e ON e.id = t.experiment_id
                   WHERE e.partition = 'train'"""
            ).fetchone()[0]

    def validation_leaderboard(self, sleeve: str, limit: int = 10) -> list[dict]:
        with self.journal.read_snapshot():
            self.journal.verify_projections_locked()
            return self._partition_leaderboard(sleeve, "validation", limit, None)

    def research_trial_locked(self, trial_id: int) -> dict:
        row = self._conn.execute("SELECT result_json FROM research_trials WHERE id = ?", (trial_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown research trial")
        return json.loads(row[0])

    def freeze_candidate(self, trial_id: int) -> str:
        with self.journal.transaction():
            self.journal.verify_projections_locked()
            trial = self._conn.execute(
                """SELECT t.id, t.result_json, e.metadata_json FROM research_trials t
                   JOIN research_experiments e ON e.id = t.experiment_id
                   WHERE t.id = ? AND t.ok = 1 AND e.partition = 'train'""",
                (trial_id,),
            ).fetchone()
            if trial is None:
                raise ValueError("Candidate must come from a successful training trial")
            from autotrader.candidate_identity import is_managed_trial

            if not is_managed_trial(json.loads(trial[1]), json.loads(trial[2])):
                raise ValueError("Only cohort-bound managed training evidence can be frozen")
            self._conn.execute(
                "INSERT OR IGNORE INTO frozen_candidates VALUES (?,?,?)",
                (uuid.uuid4().hex, trial_id, time.time()),
            )
            return self._conn.execute(
                "SELECT id FROM frozen_candidates WHERE trial_id = ?", (trial_id,),
            ).fetchone()[0]

    def frozen_candidate(self, candidate_id: str) -> tuple[dict, dict]:
        with self.journal.read_snapshot():
            self.journal.verify_projections_locked()
            row = self._conn.execute(
                """SELECT t.result_json, e.metadata_json, e.id FROM frozen_candidates c
                   JOIN research_trials t ON t.id = c.trial_id
                   JOIN research_experiments e ON e.id = t.experiment_id
                   WHERE c.id = ?""",
                (candidate_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Unknown frozen candidate: {candidate_id}")
            return dict(json.loads(row[0]), experiment_id=row[2]), json.loads(row[1])

    def leaderboard(self, sleeve: str, limit: int = 10) -> list[dict[str, Any]]:
        cur = self._conn.execute(
            """
            SELECT r.gid, r.generation, r.oos_pass_rate, r.train_pass_rate,
                   r.oos_mean_window_ret, r.total_return, r.max_drawdown,
                   r.sharpe, r.gate_passed, s.genome_json
            FROM results r JOIN strategies s
              ON r.gid = s.gid AND r.sleeve = s.sleeve
            WHERE r.sleeve = ? AND r.ok = 1
            ORDER BY r.gate_passed DESC, r.oos_pass_rate DESC,
                     r.oos_mean_window_ret DESC, r.sharpe DESC
            LIMIT ?
            """,
            (sleeve, limit),
        )
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols, row)) for row in cur.fetchall()]
        for row in rows:
            row["genome"] = json.loads(row.pop("genome_json"))
        return rows

    def gate_passers(self, sleeve: str) -> list[dict[str, Any]]:
        """Quarantined: historical gate flags came from overlapping-window pass-rate heuristics.

        They cannot establish validation success, promotion or live eligibility.
        """
        return []

    def export_json(self, path: str | Path) -> None:
        """Share only Phase 1 training rankings and generation summaries."""
        fields = (
            "trial_id", "experiment_id", "generation", "gid", "sleeve", "interval",
            "partition", "genome", "fitness", "train_pass_rate", "train_mean_window_ret",
            "train_sharpe", "scored_cohort", "managed",
        )
        with self.journal.read_snapshot():
            self.journal.verify_projections_locked()
            training = {
                sleeve: [
                    {key: trial[key] for key in fields if key in trial}
                    for trial in self._partition_leaderboard(sleeve, "train", 20, None)
                ]
                for sleeve in ("equities", "equities_penny", "crypto")
            }
            cohorts = self._conn.execute(
                """WITH ranked AS (
                       SELECT e.id, e.sleeve, json_extract(e.metadata_json, '$.scored_cohort.interval') AS interval,
                              ROW_NUMBER() OVER (
                                  PARTITION BY e.sleeve, json_extract(e.metadata_json, '$.scored_cohort.interval')
                                  ORDER BY e.created_at DESC, e.id DESC
                              ) AS sequence
                       FROM research_experiments e WHERE e.partition = 'train'
                         AND json_type(e.metadata_json, '$.scored_cohort') = 'object'
                         AND EXISTS (SELECT 1 FROM research_trials t WHERE t.experiment_id = e.id)
                   )
                   SELECT id, sleeve, interval FROM ranked WHERE sequence = 1 ORDER BY sleeve, interval"""
            ).fetchall()
            cohort_training = [
                {
                    "experiment_id": experiment,
                    "sleeve": sleeve,
                    "interval": interval,
                    "leaderboard": [
                        {key: trial[key] for key in fields if key in trial}
                        for trial in self._partition_leaderboard(sleeve, "train", 20, experiment)
                    ],
                }
                for experiment, sleeve, interval in cohorts
            ]
            generations = self._conn.execute(
                """SELECT e.sleeve, g.experiment_id, g.generation, g.best_gid
                   FROM research_generations g JOIN research_experiments e ON e.id = g.experiment_id
                   WHERE e.partition = 'train'
                     AND EXISTS (SELECT 1 FROM research_journal j WHERE j.experiment_id = g.experiment_id
                                 AND j.kind = 'generation_recorded'
                                 AND json_extract(j.payload_json, '$.generation') = g.generation)
                   ORDER BY e.sleeve, g.experiment_id, g.generation"""
            )
            out = {
                "exported_at": time.time(),
                "leaderboards": training,
                "training_leaderboards": training,
                "training_cohort_leaderboards": cohort_training,
                "generations": [
                    {"sleeve": sleeve, "experiment_id": experiment_id, "generation": gen, "best_gid": gid}
                    for sleeve, experiment_id, gen, gid in generations
                ],
            }
        Path(path).write_text(json.dumps(out, indent=2, allow_nan=False), encoding="utf-8")
