"""Predeclared training snapshot manifests and verification."""

import hashlib
import json
import os
import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictInt, ValidationError, model_validator

from autotrader.data import read_unprotected_parquet, require_unprotected_range, restrict_snapshot, snapshot_dir
from autotrader.instrument_sessions import INSTRUMENT_SESSION_VERSION, instrument_session
from autotrader.session_calendar import CALENDAR_VERSION, RESEARCH_CALENDARS, expected_bar_index

_TEXT = r"\S"
_SYMBOL = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
_SHA256 = r"^[0-9a-f]{64}$"


class ManifestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Coverage(ManifestModel):
    start_date: date
    end_date: date
    min_bars: StrictInt = Field(gt=0)
    min_fraction: float = Field(gt=0, le=1)
    sha256: str = Field(pattern=_SHA256)


class PointInTimeEvidence(ManifestModel):
    reviewer: str = Field(pattern=_TEXT)
    reference: str = Field(pattern=_TEXT)
    reviewed_at: AwareDatetime


class ManifestApproval(PointInTimeEvidence):
    manifest_sha256: str = Field(pattern=_SHA256)
    purpose: Literal["training_manifest", "point_in_time"]


class ApprovalRegister(ManifestModel):
    version: Literal[1]
    approvals: list[ManifestApproval]


class DatasetManifest(ManifestModel):
    version: Literal[1]
    source: str = Field(pattern=_TEXT)
    vendor: str = Field(pattern=_TEXT)
    ingested_at: AwareDatetime
    adjustment_policy: str = Field(pattern=_TEXT)
    revision_policy: str = Field(pattern=_TEXT)
    corporate_action_policy: str = Field(pattern=_TEXT)
    interval: Literal["1D", "1H", "4H", "5m", "15m"]
    timezone: str
    session_timezone: str | None = None
    timestamp_convention: Literal["session_date", "bar_start"]
    calendar: str = Field(pattern=_TEXT)
    calendar_version: str
    required_symbols: list[str] = Field(min_length=1)
    coverage: dict[str, Coverage]
    duplicate_policy: Literal["reject"]
    missing_policy: Literal["reject", "allow_within_coverage"]
    classification: Literal["diagnostic", "verified_point_in_time"]
    point_in_time_evidence: PointInTimeEvidence | None = None

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        try:
            ZoneInfo(self.timezone)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Expected an IANA timezone") from exc
        expected = "session_date" if self.interval == "1D" else "bar_start"
        if self.timestamp_convention != expected:
            raise ValueError(f"{self.interval} requires {expected} timestamps")
        if self.calendar_version != CALENDAR_VERSION:
            raise ValueError(f"Calendar version must be {CALENDAR_VERSION}")
        if self.calendar not in RESEARCH_CALENDARS:
            raise ValueError("Expected a supported exchange calendar or 24/7")
        if self.calendar == "24/7" and self.timezone != "UTC":
            raise ValueError("24/7 sessions require UTC")
        if (set(self.required_symbols) != self.coverage.keys()
                or len(self.required_symbols) != len(self.coverage)
                or any(not re.fullmatch(_SYMBOL, symbol) for symbol in self.required_symbols)):
            raise ValueError("Each required symbol must have one coverage entry and a safe filename")
        venue, session_timezone = instrument_session(self.required_symbols)
        if self.calendar != venue or self.session_timezone not in {None, session_timezone}:
            raise ValueError("Instrument calendar or session timezone does not match approved mapping")
        if self.timezone not in {"UTC", session_timezone}:
            raise ValueError("Storage timezone must be UTC or the approved session timezone")
        now = datetime.now(UTC)
        evidence = self.point_in_time_evidence
        if self.ingested_at > now or (evidence and not self.ingested_at <= evidence.reviewed_at <= now):
            raise ValueError("Manifest ingestion or operator review timestamp is impossible")
        return self


def _unique_object(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate manifest key {key!r}")
        result[key] = value
    return result


def _read_manifest(path: Path, interval: str, codes: list[str]) -> tuple[DatasetManifest, str]:
    try:
        raw = path.read_bytes()
    except FileNotFoundError as exc:
        raise ValueError(f"Predeclared research manifest required at {path}") from exc
    try:
        manifest = DatasetManifest.model_validate(json.loads(raw, object_pairs_hook=_unique_object))
    except ValidationError as exc:
        # Do not expose arbitrary malformed manifest values in experiment logs.
        raise ValueError(f"Invalid research manifest at {path}: {exc.error_count()} schema errors") from exc
    if manifest.interval != interval or set(manifest.required_symbols) != set(codes):
        raise ValueError("Research manifest does not match the requested interval and symbols")
    return manifest, hashlib.sha256(raw).hexdigest()


def _trusted_approval(manifest_sha256: str, ingested_at: datetime) -> ManifestApproval | None:
    """Resolve an exact digest against a register pinned by trusted deployment configuration."""
    path = os.environ.get("AUTOTRADER_APPROVAL_REGISTER")
    pin = os.environ.get("AUTOTRADER_APPROVAL_REGISTER_SHA256")
    if path is None and pin is None:
        return None
    if not path or not pin or not re.fullmatch(_SHA256, pin):
        raise ValueError("Approval register requires a path and an independently retained SHA-256 pin")
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError("Trusted approval register SHA-256 mismatch")
    register = ApprovalRegister.model_validate(json.loads(raw, object_pairs_hook=_unique_object))
    matches = [entry for entry in register.approvals if entry.manifest_sha256 == manifest_sha256]
    if len(matches) > 1:
        raise ValueError("Ambiguous approval for manifest digest")
    if not matches:
        return None
    approval, = matches
    if not ingested_at <= approval.reviewed_at <= datetime.now(UTC):
        raise ValueError("Trusted manifest approval timestamp is impossible")
    return approval


def load_manifested_snapshot(
    snapshot: str, sleeve: str, interval: str, codes: list[str], bounds: tuple[str, str],
) -> tuple[dict[str, pd.DataFrame], dict]:
    """Validate a predeclared manifest and verify each authorized file before decoding."""
    require_unprotected_range(*bounds)
    if sleeve not in {"equities", "equities_penny", "crypto"}:
        raise ValueError(f"Unknown research sleeve {sleeve!r}")
    directory = snapshot_dir(snapshot)
    manifest, manifest_hash = _read_manifest(directory / f"research-manifest.{sleeve}.json", interval, codes)
    if (sleeve == "crypto") != (manifest.calendar == "24/7"):
        raise ValueError("The 24/7 UTC calendar is reserved for crypto research sleeves")
    _, session_timezone = instrument_session(codes)
    lower, upper = map(date.fromisoformat, bounds)
    ingestion_date = manifest.ingested_at.astimezone(ZoneInfo(session_timezone)).date()
    for coverage in manifest.coverage.values():
        start, end = str(coverage.start_date), str(coverage.end_date)
        require_unprotected_range(start, end)
        if not lower <= coverage.start_date < coverage.end_date <= upper:
            raise ValueError("Manifest coverage must fall inside the requested training period")
        if ingestion_date < coverage.end_date:
            raise ValueError("Ingestion timestamp precedes the end of declared coverage")

    approval = _trusted_approval(manifest_hash, manifest.ingested_at)
    expected_by_range = {}
    frames = {}
    for code, coverage in manifest.coverage.items():
        span = str(coverage.start_date), str(coverage.end_date)
        if span not in expected_by_range:
            expected_by_range[span] = expected_bar_index(
                manifest.calendar, interval, *span, session_timezone,
            )
        expected = expected_by_range[span]
        frame = read_unprotected_parquet(
            directory / f"{code}.parquet", session_timezone=session_timezone,
            expected_sha256=coverage.sha256,
        )
        index = frame.index
        timezone = None if interval == "1D" else manifest.timezone
        if not isinstance(index, pd.DatetimeIndex) or (str(index.tz) if index.tz else None) != timezone:
            raise ValueError(f"Timestamp index does not match the declared convention for {code}")
        if index.has_duplicates:
            raise ValueError(f"Duplicate market timestamps for {code}")
        if not index.isin(expected).all():
            raise ValueError(f"Unexpected market timestamps for {code}")
        if (len(index) < coverage.min_bars or len(index) < len(expected) * coverage.min_fraction
                or (manifest.missing_policy == "reject" and len(index) != len(expected))):
            raise ValueError(f"Insufficient calendar coverage for {code}")
        if interval != "1D":
            frame.index = index.tz_convert(session_timezone)
        frames[code] = frame

    restricted = restrict_snapshot(frames, bounds)
    if any(code not in restricted or len(restricted[code]) != len(frame) for code, frame in frames.items()):
        raise ValueError("Manifested snapshot contains invalid or out-of-partition observations")
    identity = {
        "sha256": manifest_hash,
        "version": manifest.version,
        "classification": ("verified_point_in_time"
                           if approval and approval.purpose == "point_in_time" else "diagnostic"),
        "operator_classification": manifest.classification,
        "preapproved": approval is not None,
        "approval": approval.model_dump(mode="json") if approval else None,
        "instrument_session_version": INSTRUMENT_SESSION_VERSION,
        "session_timezone": session_timezone,
        "calendar": manifest.calendar,
        "calendar_version": manifest.calendar_version,
        "timezone": manifest.timezone,
        "timestamp_convention": manifest.timestamp_convention,
    }
    return restricted, identity
