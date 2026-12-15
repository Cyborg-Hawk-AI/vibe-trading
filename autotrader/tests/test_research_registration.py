import pytest

from autotrader.registry import Registry
from autotrader.research_registration import register_plan
from autotrader.tests.test_acquisition_policy import records as acquisition_records  # noqa: F401


def test_registered_family_consumes_budget_across_runs(tmp_path, records):
    _, _, registration, _ = records
    db = Registry(tmp_path/"research.db")
    metadata = {"phase2_dataset":"pilot","phase2_registration":registration}
    with pytest.raises(PermissionError):
        db.start_experiment("equities", "validation", metadata)
    with pytest.raises(ValueError, match="research registration"):
        db.start_experiment("equities", "train", {"phase2_dataset":"pilot"})
    first = db.start_experiment("equities", "train", metadata)
    second = db.start_experiment("equities", "train", metadata)
    proposals = [({"g":1}, "seed", None, "1D")]
    attempt, = db.journal.prepare_generation(first, 0, proposals, 1)
    db.journal.dispatch(attempt)
    with pytest.raises(PermissionError, match="budget"):
        db.journal.prepare_generation(second, 0, proposals, 1)
    changed = register_plan(dict(registration["registration"], benchmark="post-result substitute"))
    with pytest.raises(PermissionError, match="cannot change"):
        db.start_experiment("equities", "train", dict(metadata, phase2_registration=changed))
    assert db._conn.execute("SELECT count(*) FROM research_experiments").fetchone()[0] == 2
    db.close()
