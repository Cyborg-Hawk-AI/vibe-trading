import json
import os

import pandas as pd
import pyarrow.parquet as pq
import pytest

from autotrader import acquisition_batch as ab
from autotrader import acquisition_processing as ap
from autotrader.tests.test_acquisition_batch import A1990, A2001, Batch, bls_object, treasury_object


def monthly_bls(first=2010, last=2019):
    series = []
    for sid, base, step in (("CUUR0000SA0", 200.0, 1.002), ("LNS14000000", 9.0, 0.995)):
        data, level = [], base
        for year in range(last, first - 1, -1):
            for month in range(12, 0, -1):
                level = level / step
                data.append({"year": str(year), "period": f"M{month:02d}", "value": f"{level:.3f}", "footnotes": [{}]})
            data.append({"year": str(year), "period": "M13", "value": f"{level:.3f}", "footnotes": []})
        series.append({"seriesID": sid, "data": data})
    return json.dumps({"status": "REQUEST_SUCCEEDED", "Results": {"series": series}}).encode()


@pytest.fixture
def published(tmp_path):
    batch = Batch(tmp_path, [bls_object()], provider="us_bls", window=("1990-01-01", "2024-01-01"))
    batch.responses = {"bls-2010-2019": monthly_bls()}
    batch.run()
    batch.promote()
    destination = tmp_path / "published"
    ab.publish(batch.root, "batch-1", destination, batch.key.public_key())
    return batch, destination


def test_build_writes_verified_partitioned_parquet_and_sufficiency(published, tmp_path):
    batch, destination = published
    report = ap.build_dataset(destination, batch.key.public_key(), tmp_path / "dataset")
    assert report["observations"] == 2 * 10 * 13 and report["series"] == 2 and report["exact_duplicates_removed"] == 0
    assert len(report["files"]) == 10
    for name, entry in report["files"].items():
        path = tmp_path / "dataset" / name
        assert ap.sha(path.read_bytes()) == entry["sha256"] and pq.read_table(path).num_rows == entry["rows"]
    cpi = report["quality"]["CUUR0000SA0"]
    assert cpi["observations"] == 120 and cpi["missing_on_grid"] == 0 and cpi["annual_average_rows"] == 10
    stats = report["sufficiency"]["CUUR0000SA0"]
    assert stats["scored_observations"] == 119 and stats["grid_coverage"]["complete"]
    assert set(stats["effective_n_by_bandwidth"]) <= {"0", "5", "10", "20"}
    assert stats["qualification"] == "diagnostic_only"


@pytest.mark.parametrize("tamper", ["raw", "extra", "manifest"])
def test_any_change_to_published_bytes_is_refused(published, tmp_path, tamper):
    batch, destination = published
    os.chmod(destination, 0o755)
    if tamper == "extra":
        (destination / "unlisted.csv").write_text("x")
    else:
        target = next((destination / "raw").iterdir()) if tamper == "raw" else destination / "manifest.json"
        os.chmod(target, 0o644)
        target.write_bytes(target.read_bytes().replace(b"1", b"2", 1))
    with pytest.raises(ValueError):
        ap.build_dataset(destination, batch.key.public_key(), tmp_path / "dataset")
    assert not (tmp_path / "dataset").exists()


def test_exact_duplicates_collapse_and_conflicts_are_refused():
    frame = pd.DataFrame({"series": ["S", "S", "S"], "period": ["2000-M01", "2000-M01", "2000-M02"],
                          "value": [1.0, 1.0, 2.0], "object_id": ["a", "b", "a"],
                          "observation_date": pd.to_datetime(["2000-01-01", "2000-01-01", "2000-02-01"])})
    unique, removed = ap.deduplicate(frame)
    assert removed == 1 and len(unique) == 2
    frame.loc[1, "value"] = 1.5
    with pytest.raises(ValueError, match="Conflicting"):
        ap.deduplicate(frame)


def test_treasury_batch_processes_daily_curve(tmp_path):
    batch = Batch(tmp_path, [treasury_object(A1990), treasury_object(A2001)])
    batch.run()
    batch.promote()
    ab.publish(batch.root, "batch-1", tmp_path / "pub", batch.key.public_key())
    report = ap.build_dataset(tmp_path / "pub", batch.key.public_key(), tmp_path / "ds")
    assert report["observations"] == 6 and set(report["quality"]) == {"UST_PAR_1_YR", "UST_PAR_10_YR"}


def test_historical_reader_verifies_dataset_hashes(published, tmp_path):
    from marketdata_live.reader import load_historical

    batch, destination = published
    ap.build_dataset(destination, batch.key.public_key(), tmp_path / "dataset")
    frame, meta = load_historical(tmp_path / "dataset", series=["CUUR0000SA0"])
    assert len(frame) == 130 and meta["eligibility"] == "development_diagnostic_only"
    part = next((tmp_path / "dataset").rglob("*.parquet"))
    os.chmod(part.parent, 0o755)
    os.chmod(part, 0o644)
    part.write_bytes(part.read_bytes() + b"x")
    with pytest.raises(ValueError):
        load_historical(tmp_path / "dataset")
