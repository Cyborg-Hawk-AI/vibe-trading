import io
import json
import os
import zipfile

import pytest

from autotrader import acquisition_batch as ab
from autotrader import acquisition_processing as ap
from autotrader.acquisition_policy import sha
from autotrader.tests.test_acquisition_batch import Batch, bls_object
from autotrader.tests.test_acquisition_processing import monthly_bls
from marketdata_live.reader import load_historical

SEC = "https://www.sec.gov/files/dera/data/financial-statement-data-sets/2023q4.zip"
SUB = ["adsh\tcik\tname\tsic\tcountryba\tform\tperiod\tfy\tfp\tfiled\taccepted\tprevrpt\tnciks",
       "0000320193-23-000106\t320193\tAPPLE INC\t3571\tUS\t10-K\t20230930\t2023\tFY\t20231103\t2023-11-02 18:08:00.0\t0\t1",
       "0000789019-23-000103\t789019\tMICROSOFT CORP\t7372\tUS\t10-Q\t20230930\t2024\tQ1\t20231024\t2023-10-24 16:06:00.0\t0\t1"]
NUM = ["adsh\ttag\tversion\tddate\tqtrs\tuom\tsegments\tcoreg\tvalue\tfootnote",
       "0000320193-23-000106\tRevenues\tus-gaap/2023\t20230930\t4\tUSD\t\t\t383285000000\t",
       "0000320193-23-000106\tAssets\tus-gaap/2023\t20230930\t0\tUSD\t\t\t352583000000\t",
       "0000789019-23-000103\tRevenues\tus-gaap/2023\t20230930\t1\tUSD\t\t\t56517000000\t",
       "0000789019-23-000103\tNetIncomeLoss\tus-gaap/2023\t20230930\t1\tUSD\t\t\t\t"]


def fsds(sub=SUB, num=NUM):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("sub.txt", "\n".join(sub) + "\n")
        archive.writestr("num.txt", "\n".join(num) + "\n")
    return buffer.getvalue()


def sec_object(payload, **change):
    value = dict(object_id="fsds-2023q4", adapter="sec-fsds-zip-v1", method="GET", url=SEC,
                 window=dict(start="2023-10-01T00:00:00Z", end="2024-01-01T00:00:00Z"),
                 instruments=["SEC_FSDS_ALL_FILERS"], fields=["sub", "num"],
                 identity=dict(sha256=sha(payload), size=len(payload)), max_bytes=1 << 20, max_rows=1000,
                 user_agent="Research Desk ops@example.com")
    return dict(value, **change)


def sec_batch(tmp_path, payload):
    batch = Batch(tmp_path, [sec_object(payload)], provider="us_sec", asset_class="fundamentals",
                  window=("2023-10-01", "2024-01-01"), destinations={"www.sec.gov": ("23.1.2.3",)})
    batch.responses = {"fsds-2023q4": payload}
    return batch


def test_sec_facts_keep_filing_and_acceptance_times_and_missing_values():
    payload = fsds()
    rows = ab._sec_fsds_rows(payload, ab.BatchObject.model_validate(sec_object(payload)))
    assert len(rows) == 4 and rows["value"].isna().sum() == 1
    apple = rows[rows["cik"] == 320193].iloc[0]
    assert str(apple["filed"]) == "2023-11-03" and str(apple["accepted_utc"]) == "2023-11-02 22:08:00+00:00"
    assert apple["form"] == "10-K" and apple["name"] == "APPLE INC"


@pytest.mark.parametrize("change", [
    dict(url=SEC.replace("2023q4", "2024q1")), dict(user_agent=None), dict(user_agent="no contact here"),
    dict(window=dict(start="2023-07-01T00:00:00Z", end="2024-01-01T00:00:00Z")), dict(method="POST"),
])
def test_sec_contract_binds_exact_quarter_and_declared_contact(change):
    with pytest.raises(ValueError):
        ab._check_sec_fsds(ab.BatchObject.model_validate(sec_object(fsds(), **change)))


@pytest.mark.parametrize("sub", [
    SUB[:2] + [SUB[2].replace("20231024", "20240102")],                 # filed after the signed quarter
    SUB[:2] + [SUB[2].replace("2023-10-24 16:06", "2024-01-02 09:00")],  # accepted in the protected future
])
def test_sec_rows_outside_the_signed_quarter_are_refused(sub):
    payload = fsds(sub=sub)
    with pytest.raises(ValueError, match="outside"):
        ab._sec_fsds_rows(payload, ab.BatchObject.model_validate(sec_object(payload)))


def test_sec_duplicate_fact_keys_are_refused():
    payload = fsds(num=NUM + [NUM[1]])
    with pytest.raises(ValueError, match="Duplicate"):
        ab._sec_fsds_rows(payload, ab.BatchObject.model_validate(sec_object(payload)))


def published(batch, tmp_path, name):
    batch.run()
    batch.promote()
    destination = tmp_path / name
    ab.publish(batch.root, "batch-1", destination, batch.key.public_key())
    return destination


def test_sec_batch_builds_quarter_partition_and_integrates_into_fundamentals(tmp_path):
    batch = sec_batch(tmp_path, fsds())
    destination = published(batch, tmp_path, "published")
    report = ap.build_dataset(destination, batch.key.public_key(), tmp_path / "dataset")
    assert report["observations"] == 4 and report["filers"] == 2 and list(report["files"]) == ["filed_quarter=2023q4/part-0.parquet"]
    root = tmp_path / "historical"
    result = ap.integrate(tmp_path / "dataset", root)
    assert result["fundamentals/financial_statements/filings"]["net_new"] == 4
    frame, meta = load_historical(root / "fundamentals/financial_statements/filings", partitions=["filed_quarter=2023q4"],
                                  filters=[("form", "==", "10-K")])
    assert set(frame["tag"]) == {"Revenues", "Assets"} and meta["sources"][0]["dataset_id"] == "batch-1"
    assert ap.integrate(tmp_path / "dataset", root)["fundamentals/financial_statements/filings"]["status"] == "already integrated"


def test_series_batches_route_by_category_append_deduplicate_and_refuse_conflicts(tmp_path):
    batch = Batch(tmp_path / "a", [bls_object()], provider="us_bls", window=("1990-01-01", "2024-01-01"))
    batch.responses = {"bls-2010-2019": monthly_bls()}
    (tmp_path / "a").mkdir()
    ap.build_dataset(published(batch, tmp_path, "pub-a"), batch.key.public_key(), tmp_path / "ds-a")
    root = tmp_path / "historical"
    first = ap.integrate(tmp_path / "ds-a", root)
    assert first["macroeconomics/inflation/monthly"]["net_new"] == 130
    assert first["macroeconomics/employment/monthly"]["net_new"] == 130
    cpi, _ = load_historical(root / "macroeconomics/inflation/monthly", series=["CUUR0000SA0"])
    assert len(cpi) == 130 and set(cpi["provider"]) == {"us_bls"}

    # A second, overlapping batch (different signature, same values) adds nothing.
    again = Batch(tmp_path / "b", [bls_object()], provider="us_bls", window=("1990-01-01", "2024-01-01"))
    again.responses = {"bls-2010-2019": monthly_bls()}
    (tmp_path / "b").mkdir()
    ap.build_dataset(published(again, tmp_path, "pub-b"), again.key.public_key(), tmp_path / "ds-b")
    second = ap.integrate(tmp_path / "ds-b", root)
    assert second["macroeconomics/inflation/monthly"]["net_new"] == 0
    meta = json.loads((root / "macroeconomics/inflation/monthly/dataset.json").read_text())
    assert meta["observations"] == 130 and len(meta["sources"]) == 2

    # A revised value for an existing observation is refused, not silently overwritten.
    revised = Batch(tmp_path / "c", [bls_object()], provider="us_bls", window=("1990-01-01", "2024-01-01"))
    revised.responses = {"bls-2010-2019": monthly_bls().replace(b'"value": "1', b'"value": "7', 1)}
    (tmp_path / "c").mkdir()
    ap.build_dataset(published(revised, tmp_path, "pub-c"), revised.key.public_key(), tmp_path / "ds-c")
    with pytest.raises(ValueError, match="Conflicting"):
        ap.integrate(tmp_path / "ds-c", root)
    frame, _ = load_historical(root / "macroeconomics/inflation/monthly")
    assert len(frame) == 130


def test_tampered_historical_partition_is_refused(tmp_path):
    batch = sec_batch(tmp_path, fsds())
    ap.build_dataset(published(batch, tmp_path, "published"), batch.key.public_key(), tmp_path / "dataset")
    ap.integrate(tmp_path / "dataset", tmp_path / "historical")
    part = tmp_path / "historical/fundamentals/financial_statements/filings/filed_quarter=2023q4/part-0.parquet"
    os.chmod(part, 0o644)
    part.write_bytes(part.read_bytes() + b"x")
    with pytest.raises(ValueError):
        load_historical(part.parent.parent)


def test_unknown_series_has_no_silent_category():
    with pytest.raises(ValueError):
        ap.category("SOMETHING_ELSE")
