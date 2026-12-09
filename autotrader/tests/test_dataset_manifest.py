"""Synthetic calendar, provenance, and protected-ingestion checks."""

import hashlib
import json

import pandas as pd
import pytest

from autotrader.data import snapshot_dir, write_frames
from autotrader.dataset_manifest import load_manifested_snapshot
from autotrader.session_calendar import CALENDAR_VERSION, expected_bar_index

BOUNDS = ("2024-11-27", "2024-12-03")


def write_test_manifest(snapshot, codes, bounds, *, interval="1D"):
    directory = snapshot_dir(snapshot)
    manifest = {
        "version": 1, "source": "synthetic fixture", "vendor": "test generator",
        "ingested_at": "2025-09-01T00:00:00-04:00",
        "adjustment_policy": "Unadjusted synthetic bars",
        "revision_policy": "Frozen fixture",
        "corporate_action_policy": "No corporate actions",
        "interval": interval, "timezone": "America/New_York",
        "timestamp_convention": "session_date" if interval == "1D" else "bar_start",
        "calendar": "XNYS", "calendar_version": CALENDAR_VERSION,
        "classification": "diagnostic", "required_symbols": list(codes),
        "duplicate_policy": "reject", "missing_policy": "reject",
        "coverage": {
            code: {
                "start_date": bounds[0], "end_date": bounds[1],
                "min_bars": 1, "min_fraction": 1.0,
                "sha256": hashlib.sha256((directory / f"{code}.parquet").read_bytes()).hexdigest(),
            }
            for code in codes
        },
    }
    path = directory / "research-manifest.equities.json"
    path.write_text(json.dumps(manifest))
    return path, manifest


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr("autotrader.bootstrap.STATE_ROOT", tmp_path)
    dates = expected_bar_index("XNYS", "1D", *BOUNDS, "America/New_York")
    frame = pd.DataFrame(
        {"open": 1., "high": 2., "low": .5, "close": 1., "volume": 20.}, index=dates,
    )
    write_frames({"AAPL.US": frame}, snapshot="synthetic")
    path, manifest = write_test_manifest("synthetic", ["AAPL.US"], BOUNDS)
    return path, manifest, frame


def load():
    return load_manifested_snapshot("synthetic", "equities", "1D", ["AAPL.US"], BOUNDS)


def test_venue_calendar_handles_holiday_early_close_and_dst():
    dates = expected_bar_index("XNYS", "1D", *BOUNDS, "America/New_York")
    assert dates.strftime("%Y-%m-%d").tolist() == ["2024-11-27", "2024-11-29", "2024-12-02"]
    bars = expected_bar_index("XNYS", "15m", "2024-11-29", "2024-11-30", "America/New_York")
    assert len(bars) == 14
    assert bars[-1].strftime("%H:%M") == "12:45"
    assert bars[-1].tz_convert("UTC").strftime("%H:%M") == "17:45"
    bars = expected_bar_index("XNYS", "15m", "2025-03-07", "2025-03-11", "America/New_York")
    assert bars[0].tz_convert("UTC").strftime("%H:%M") == "14:30"
    assert bars[26].tz_convert("UTC").strftime("%H:%M") == "13:30"
    hong_kong = expected_bar_index("XHKG", "1H", "2024-11-29", "2024-11-30", "Asia/Hong_Kong")
    assert hong_kong.strftime("%H:%M").tolist() == ["09:30", "10:30", "13:00", "14:00", "15:00"]


def test_crypto_has_full_utc_days_on_weekends_and_dst_transition():
    bars = expected_bar_index("24/7", "1H", "2025-03-08", "2025-03-10", "UTC")
    assert len(bars) == 48
    assert bars[24].isoformat() == "2025-03-09T00:00:00+00:00"
    assert bars[-1].isoformat() == "2025-03-09T23:00:00+00:00"


def test_manifest_verifies_predeclared_snapshot(snapshot):
    path, _, frame = snapshot
    frames, evidence = load()
    pd.testing.assert_frame_equal(frames["AAPL.US"], frame, check_freq=False)
    assert evidence["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert evidence["classification"] == "diagnostic"


@pytest.mark.parametrize("changes", [
    {"version": 2}, {"vendor": " "}, {"ingested_at": "2025-01-01T00:00:00"},
    {"timestamp_convention": "bar_end"}, {"timezone": "unrecognized/zone"},
    {"calendar_version": "wrong"}, {"calendar": "24/5"}, {"calendar": "unknown"},
    {"duplicate_policy": "keep_last"},
    {"calendar": "XHKG"}, {"session_timezone": "Asia/Hong_Kong"},
    {"timezone": "Asia/Hong_Kong"},
    {"required_symbols": ["AAPL.US", "MSFT.US"]},
])
def test_manifest_rejects_invalid_provenance_and_schema(snapshot, changes):
    path, manifest, _ = snapshot
    path.write_text(json.dumps({**manifest, **changes}))
    with pytest.raises(ValueError, match="schema errors"):
        load()


def approve(path, tmp_path, monkeypatch, *, reviewed_at="2025-09-01T12:00:00-04:00"):
    register = tmp_path / "independent.json"
    register.write_text(json.dumps({"version": 1, "approvals": [{
        "manifest_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "purpose": "point_in_time", "reviewer": "synthetic independent reviewer",
        "reference": "synthetic approval", "reviewed_at": reviewed_at,
    }]}))
    monkeypatch.setenv("AUTOTRADER_APPROVAL_REGISTER", str(register))
    monkeypatch.setenv("AUTOTRADER_APPROVAL_REGISTER_SHA256", hashlib.sha256(register.read_bytes()).hexdigest())
    return register


def test_local_claim_and_replaced_manifest_do_not_inherit_approval(snapshot, tmp_path, monkeypatch):
    path, manifest, frame = snapshot
    manifest.update(classification="verified_point_in_time", point_in_time_evidence={
        "reviewer": "operator", "reference": "self-attested",
        "reviewed_at": "2025-09-01T12:00:00-04:00",
    })
    path.write_text(json.dumps(manifest))
    assert load()[1]["classification"] == "diagnostic"
    assert load()[1]["preapproved"] is False
    register = approve(path, tmp_path, monkeypatch)
    assert load()[1]["classification"] == "verified_point_in_time"
    write_frames({"AAPL.US": frame.assign(volume=500.)}, snapshot="synthetic")
    manifest["coverage"]["AAPL.US"]["sha256"] = hashlib.sha256(
        (path.parent / "AAPL.US.parquet").read_bytes()
    ).hexdigest()
    path.write_text(json.dumps(manifest))
    assert load()[1]["classification"] == "diagnostic"
    assert load()[1]["preapproved"] is False
    register.write_text("{}")
    with pytest.raises(ValueError, match="register SHA-256 mismatch"):
        load()


def test_impossible_review_times_fail_closed(snapshot, tmp_path, monkeypatch):
    path, manifest, _ = snapshot
    approve(path, tmp_path, monkeypatch, reviewed_at="2999-01-01T00:00:00Z")
    with pytest.raises(ValueError, match="timestamp is impossible"):
        load()
    manifest["point_in_time_evidence"] = {
        "reviewer": "operator", "reference": "self-attested", "reviewed_at": "2999-01-01T00:00:00Z",
    }
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="schema errors"):
        load()


def test_mixed_venue_rejected(snapshot):
    from autotrader.instrument_sessions import instrument_session

    with pytest.raises(ValueError, match="Mixed"):
        instrument_session(["AAPL.US", "BTC-USDT"])


def test_hash_mismatch_blocks_parquet_decode(snapshot, monkeypatch):
    from pyarrow.parquet import ParquetFile

    _, _, frame = snapshot
    write_frames({"AAPL.US": frame.assign(volume=99.)}, snapshot="synthetic")
    monkeypatch.setattr(ParquetFile, "read", lambda *a, **kw: pytest.fail("unexpected row read"))
    with pytest.raises(ValueError, match="content hash mismatch"):
        load()


def test_protected_footer_blocks_before_hash_or_decode(snapshot, monkeypatch):
    from pyarrow.parquet import ParquetFile

    _, _, frame = snapshot
    # Constructed data, never a real protected dataset.
    write_frames({"AAPL.US": frame.set_axis(pd.date_range("2025-09-01", periods=len(frame)))},
                 snapshot="synthetic")
    monkeypatch.setattr(ParquetFile, "read", lambda *a, **kw: pytest.fail("unexpected row read"))
    with pytest.raises(PermissionError, match="Protected validation"):
        load()


def test_protected_manifest_bounds_block_before_open(snapshot, monkeypatch):
    path, manifest, _ = snapshot
    manifest["coverage"]["AAPL.US"].update(start_date="2025-09-01", end_date="2025-09-02")
    path.write_text(json.dumps(manifest))
    monkeypatch.setattr("autotrader.dataset_manifest.read_unprotected_parquet",
                        lambda *a, **kw: pytest.fail("unexpected parquet open"))
    with pytest.raises(PermissionError, match="Protected validation"):
        load()


@pytest.mark.parametrize("condition, error", [
    ("gap", "Insufficient calendar coverage"), ("duplicate", "Duplicate market timestamps"),
    ("weekend", "Unexpected market timestamps"), ("timezone", "Timestamp index"),
    ("bad_ohlc", "invalid or out-of-partition observations"),
])
def test_calendar_rejects_invalid_observations(snapshot, condition, error):
    _, _, frame = snapshot
    if condition == "gap":
        frame = frame.iloc[1:]
    elif condition == "duplicate":
        frame = pd.concat([frame, frame.iloc[:1]])
    elif condition == "weekend":
        frame = pd.concat([frame, frame.iloc[:1].set_axis(pd.DatetimeIndex(["2024-11-30"]))])
    elif condition == "timezone":
        frame = frame.tz_localize("UTC")
    elif condition == "bad_ohlc":
        frame = frame.assign(high=.6)
    write_frames({"AAPL.US": frame}, snapshot="synthetic")
    write_test_manifest("synthetic", ["AAPL.US"], BOUNDS)
    with pytest.raises(ValueError, match=error):
        load()


def test_declared_missing_policy_still_enforces_symbol_threshold(snapshot):
    _, _, frame = snapshot
    write_frames({"AAPL.US": frame.iloc[1:]}, snapshot="synthetic")
    path, manifest = write_test_manifest("synthetic", ["AAPL.US"], BOUNDS)
    manifest["missing_policy"] = "allow_within_coverage"
    manifest["coverage"]["AAPL.US"].update(min_bars=2, min_fraction=.65)
    path.write_text(json.dumps(manifest))
    assert len(load()[0]["AAPL.US"]) == 2
    manifest["coverage"]["AAPL.US"]["min_fraction"] = .7
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="Insufficient calendar coverage"):
        load()


def test_missing_manifest_or_file_fails_closed(snapshot):
    path, manifest, _ = snapshot
    path.unlink()
    with pytest.raises(ValueError, match="Predeclared research manifest"):
        load()
    path.write_text(json.dumps(manifest))
    (path.parent / "AAPL.US.parquet").unlink()
    with pytest.raises(FileNotFoundError):
        load()


def test_intraday_manifest_enforces_exchange_grid(snapshot):
    _, _, frame = snapshot
    bars = expected_bar_index("XNYS", "15m", *BOUNDS, "America/New_York")
    write_frames({"AAPL.US": frame.iloc[[0] * len(bars)].set_axis(bars)}, snapshot="synthetic")
    write_test_manifest("synthetic", ["AAPL.US"], BOUNDS, interval="15m")
    frames, evidence = load_manifested_snapshot("synthetic", "equities", "15m", ["AAPL.US"], BOUNDS)
    assert frames["AAPL.US"].index.equals(bars)
    assert evidence["timestamp_convention"] == "bar_start"
    assert evidence["calendar"] == "XNYS"


def test_new_universe_member_requires_separate_instrument_approval(monkeypatch):
    from autotrader.instrument_sessions import instrument_session
    from autotrader.universe import _UNIVERSES

    monkeypatch.setitem(_UNIVERSES, "us_liquid", ["NEW.US"])
    with pytest.raises(ValueError, match="no approved"):
        instrument_session(["NEW.US"])
