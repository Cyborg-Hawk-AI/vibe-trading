"""Fail-closed acquisition boundary for explicitly modeled endpoint contracts.

Real contracts require independently signed scope and isolated egress. The
offline CLI validates plans without wiring an outbound transport.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from autotrader.journal import canonical


def explicit_timestamp(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)", value):
        return value
    raise ValueError("Use explicit RFC 3339 UTC timestamps")


class Scope(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    start: AwareDatetime
    end: AwareDatetime

    _explicit = field_validator("start", "end", mode="before")(explicit_timestamp)

    @model_validator(mode="after")
    def ordered_utc(self):
        if (self.start.utcoffset() != timedelta(0) or self.end.utcoffset() != timedelta(0)
                or self.start >= self.end):
            raise ValueError("Require a nonempty UTC half-open window")
        return self


class SourceObject(BaseModel):
    """Independently verified identity of the exact provider-side object."""
    model_config = ConfigDict(frozen=True, extra="forbid")
    etag: str = Field(pattern=r'^"[!#-~]+"$')
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    size: int = Field(gt=0, le=4 * 1024 * 1024, strict=True)
    scope_evidence_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class Permit(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    version: Literal[1]
    authorization_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    provider: Literal["synthetic", "us_treasury"]
    adapter_version: Literal["bounded-json-v1", "treasury-fixed-csv-v1"]
    endpoint: str
    venue: Literal["SYNTHETIC", "US_TREASURY"]
    product: Literal["spot", "equity", "nominal_par_curve"]
    instrument: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,80}$")
    vendor_symbol: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,80}$")
    fields: tuple[Literal["open", "high", "low", "close", "volume", "published_nominal_par_curve_percent"], ...] = Field(min_length=1)
    window: Scope
    source_object: SourceObject | None = None
    available_before: AwareDatetime | None
    expires: AwareDatetime
    caller: str = Field(min_length=1)
    purpose: Literal["synthetic_development", "historical_retrospective_diagnostic"]
    license_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    registration_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    max_requests: int = Field(gt=0, strict=True)
    max_rows: int = Field(gt=0, strict=True)
    max_bytes: int = Field(gt=0, strict=True)
    min_request_interval_ms: int = Field(gt=0, strict=True)

    _expiry = field_validator("expires", mode="before")(explicit_timestamp)

    @field_validator("available_before", mode="before")
    @classmethod
    def explicit_cutoff(cls, value):
        return None if value is None else explicit_timestamp(value)

    @model_validator(mode="after")
    def valid_scope(self):
        if len(set(self.fields)) != len(self.fields) or self.expires.utcoffset() != timedelta(0):
            raise ValueError("Invalid fields or expiry")
        if self.provider == "synthetic":
            if (self.adapter_version != "bounded-json-v1" or self.endpoint != "https://phase2a-fixture.invalid/v1/bars"
                    or self.venue != "SYNTHETIC" or self.product not in {"spot", "equity"}
                    or self.source_object is not None or self.purpose != "synthetic_development" or self.available_before is None
                    or self.available_before.utcoffset() != timedelta(0)
                    or not self.window.end <= self.available_before <= self.expires
                    or "published_nominal_par_curve_percent" in self.fields):
                raise ValueError("Invalid synthetic contract or availability cutoff")
            guard(Scope(start=self.window.start, end=self.available_before))
        else:
            from autotrader.treasury_archive import FIELD, exact_object

            if (self.adapter_version != "treasury-fixed-csv-v1" or self.venue != "US_TREASURY"
                    or self.instrument != "US_TREASURY_PAR_CURVE" or self.vendor_symbol != self.instrument
                    or self.product != "nominal_par_curve" or self.fields != (FIELD,)
                    or self.purpose != "historical_retrospective_diagnostic" or self.available_before is not None
                    or self.source_object is None or self.source_object.size > self.max_bytes):
                raise ValueError("Invalid retrospective Treasury archive contract")
            exact_object(self.endpoint, self.window.start, self.window.end)
            guard(self.window)
        return self


def guard(window: Scope):
    from autotrader.data import require_unprotected_range

    require_unprotected_range(window.start, window.end)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encoded(value) -> bytes:
    return canonical(value).encode()


def parse_json(data: bytes):
    def unique(items):
        obj = dict(items)
        if len(obj) != len(items):
            raise ValueError("Duplicate JSON fields")
        return obj

    return json.loads(data, object_pairs_hook=unique)


def verified_permit(document: dict, authority: Ed25519PublicKey) -> Permit:
    if set(document) != {"permit", "signature"}:
        raise ValueError("Unknown signed permit envelope")
    authority.verify(bytes.fromhex(document["signature"]), encoded(document["permit"]))
    return Permit.model_validate(document["permit"])


class Acquisition:
    """Persist attempt and budget before each exact request.

    Transport is trusted infrastructure. It must implement the primitive's
    no-redirect, no-retry and streaming byte-cap contract. This integration
    wires no production HTTP client. The independent worker owns the transport.
    """

    def __init__(self, database: Path, authority: Ed25519PublicKey, transport):
        self.database = database
        self.authority = authority
        self.transport = transport
        with closing(self.connect()) as conn, conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS permits (
                    id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, promoted TEXT
                );
                CREATE TABLE IF NOT EXISTS requests (
                    id INTEGER PRIMARY KEY, permit_id TEXT NOT NULL, scope TEXT NOT NULL,
                    started TEXT NOT NULL, reserved_bytes INTEGER NOT NULL, reserved_rows INTEGER NOT NULL,
                    status TEXT NOT NULL, payload BLOB, payload_sha256 TEXT
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, permit_id TEXT NOT NULL, status TEXT NOT NULL,
                    recorded_at TEXT NOT NULL
                );
            """)

    def connect(self):
        conn = sqlite3.connect(self.database)
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    @staticmethod
    def event(conn, permit_id, status):
        conn.execute("INSERT INTO events(permit_id,status,recorded_at) VALUES (?,?,?)",
                     (permit_id, status, datetime.now(UTC).isoformat()))

    @staticmethod
    def authorize(authority, document, caller, registration):
        from autotrader.research_registration import verify_registration

        permit = verified_permit(document, authority)
        verify_registration(registration)
        registration_window = Scope.model_validate(registration["registration"]["window"])
        if (caller != permit.caller or registration["sha256"] != permit.registration_sha256
                or not registration_window.start <= permit.window.start < permit.window.end <= registration_window.end
                or registration["registration"]["dataset_identity"] != permit.authorization_id
                or datetime.now(UTC) >= permit.expires):
            raise PermissionError("Caller, registration, window or expiry outside permit")
        return permit

    @staticmethod
    def bind(conn, permit):
        fingerprint = sha(encoded(permit.model_dump(mode="json", exclude={"source_object"} if permit.source_object is None else None)))
        conn.execute("INSERT OR IGNORE INTO permits(id,fingerprint) VALUES (?,?)",
                     (permit.authorization_id, fingerprint))
        observed, promoted = conn.execute("SELECT fingerprint,promoted FROM permits WHERE id=?",
                                          (permit.authorization_id,)).fetchone()
        if observed != fingerprint:
            raise PermissionError("Authorization identity reused with a different permit")
        return promoted

    @staticmethod
    def pending(conn, permit_id):
        return conn.execute("SELECT 1 FROM requests WHERE permit_id=? AND status='pending'", (permit_id,)).fetchone()

    def fetch(self, document, caller, registration, *, window: Scope, max_rows: int, max_bytes: int) -> str:
        """Build the exact outbound request and reserve bounded capacity before transport."""
        permit_id = "<unverified>"
        try:
            permit = self.authorize(self.authority, document, caller, registration)
            permit_id = permit.authorization_id
            guard(window)
            if (not permit.window.start <= window.start < window.end <= permit.window.end
                    or type(max_rows) is not int or not 0 < max_rows <= permit.max_rows
                    or type(max_bytes) is not int or not 0 < max_bytes <= permit.max_bytes):
                raise PermissionError("Request exceeds permit scope")
            if permit.provider == "us_treasury":
                from autotrader.treasury_archive import exact_object

                exact_object(permit.endpoint, window.start, window.end)
                outbound = {}
            else:
                outbound = {"symbol": permit.vendor_symbol, "venue": permit.venue, "product": permit.product,
                            "fields": ",".join(permit.fields), "start": window.start.isoformat(),
                            "end_exclusive": window.end.isoformat(), "limit": str(max_rows),
                            "availability_before": permit.available_before.isoformat()}
            params = {"start": window.start.isoformat(), "end_exclusive": window.end.isoformat(),
                      "limit": str(max_rows)}
            request = {"endpoint": permit.endpoint, "params": outbound, "max_bytes": max_bytes}
            if permit.provider == "us_treasury":
                request["window"] = params
            key = encoded(request).decode()
            with closing(self.connect()) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                if self.bind(conn, permit):
                    raise PermissionError("Dataset was already promoted")
                if self.pending(conn, permit_id):
                    raise PermissionError("Resolve the existing in-flight request before dispatch")
                cached = conn.execute(
                    "SELECT payload,payload_sha256 FROM requests WHERE permit_id=? AND scope=? AND status='complete'",
                    (permit_id, key)).fetchone()
                if cached:
                    if sha(cached[0]) != cached[1]:
                        raise ValueError("Cached raw payload integrity failure")
                    self.event(conn, permit_id, "cache_hit")
                    return sha(cached[0])
                count, byte_budget, row_budget, last = conn.execute(
                    """SELECT count(*),coalesce(sum(reserved_bytes),0),coalesce(sum(reserved_rows),0),max(started)
                       FROM requests WHERE permit_id=?""", (permit_id,)).fetchone()
                now = datetime.now(UTC)
                if (now >= permit.expires or count >= permit.max_requests
                        or byte_budget + max_bytes > permit.max_bytes or row_budget + max_rows > permit.max_rows
                        or (last is not None and now-datetime.fromisoformat(last)
                            < timedelta(milliseconds=permit.min_request_interval_ms))):
                    raise PermissionError("Request, byte, row, rate or expiry budget exceeded")
                attempt = conn.execute(
                    """INSERT INTO requests(permit_id,scope,started,reserved_bytes,reserved_rows,status)
                       VALUES (?,?,?,?,?,'pending')""", (permit_id, key, now.isoformat(), max_bytes, max_rows)).lastrowid
                self.event(conn, permit_id, "pending")
        except Exception:
            with closing(self.connect()) as conn, conn:
                self.event(conn, permit_id, "denied")
            raise
        try:
            if datetime.now(UTC) >= permit.expires:
                raise PermissionError("Permit expired before transport")
            status, destination, payload = self.transport(
                permit.endpoint, outbound, max_bytes=max_bytes, allow_redirects=False, retries=0)
            if status != 200 or destination != permit.endpoint or type(payload) is not bytes or len(payload) > max_bytes:
                raise ValueError("Unexpected destination, response status or payload size")
            validate_rows(payload, permit, window, max_rows)
        except Exception:
            with closing(self.connect()) as conn, conn:
                changed = conn.execute("UPDATE requests SET status='failed' WHERE id=? AND status='pending'", (attempt,))
                if changed.rowcount:
                    self.event(conn, permit_id, "failed")
            raise
        with closing(self.connect()) as conn, conn:
            changed = conn.execute("UPDATE requests SET payload=?, payload_sha256=?, status='complete' WHERE id=? AND status='pending'",
                                   (payload, sha(payload), attempt))
            if changed.rowcount != 1:
                raise RuntimeError("Attempt was recovered during delivery")
            self.event(conn, permit_id, "complete")
        return sha(payload)

    def recover(self, permit_id: str, *, worker_stopped: Literal[True]):
        if worker_stopped is not True:
            raise ValueError("Recovery requires a confirmed stopped worker")
        with closing(self.connect()) as conn, conn:
            conn.execute("UPDATE requests SET status='interrupted' WHERE permit_id=? AND status='pending'", (permit_id,))
            self.event(conn, permit_id, "recovery")

    def promote(self, document, caller, registration) -> dict:
        """Publish a complete, nonduplicated raw dataset in one SQLite transaction."""
        permit = self.authorize(self.authority, document, caller, registration)
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            manifest = self.bind(conn, permit)
            if manifest:
                published = json.loads(manifest)
                self.verify(published)
                return published
            rows = conn.execute("SELECT scope,payload,status,payload_sha256 FROM requests WHERE permit_id=?",
                                (permit.authorization_id,)).fetchall()
            if any(status == "pending" for _, _, status, _ in rows):
                raise ValueError("Pending requests prevent promotion")
            pages = []
            for key, payload, status, checksum in rows:
                if status != "complete":
                    continue
                if sha(payload) != checksum:
                    raise ValueError("Raw payload integrity failure")
                request = json.loads(key)
                params = request.get("window", request["params"])
                window = Scope(start=params["start"], end=params["end_exclusive"])
                records = validate_rows(payload, permit, window, int(params["limit"]))
                pages.append((window.start, window.end, len(records), sha(payload), sha(key.encode())))
            pages.sort()
            if (not pages or pages[0][0] != permit.window.start or pages[-1][1] != permit.window.end
                    or any(first[1] != second[0] for first, second in zip(pages, pages[1:]))):
                raise ValueError("Pages must tile the complete authorized window")
            manifest = {"schema": 1, "permit": permit.model_dump(mode="json"),
                        "authorized_window_covered_by_requests": True, "calendar_coverage_verified": False,
                        "promoted_at": datetime.now(UTC).isoformat(), "eligibility": ("synthetic_diagnostic_only" if permit.provider == "synthetic"
                                        else "historical_retrospective_diagnostic_only"),
                        "availability_verified": False,
                        "observations": sum(p[2] for p in pages),
                        "pages": [{"start": a.isoformat(), "end": b.isoformat(), "rows": n,
                                   "raw_sha256": raw, "request_sha256": request}
                                  for a,b,n,raw,request in pages]}
            manifest["sha256"] = sha(encoded(manifest))
            conn.execute("UPDATE permits SET promoted=? WHERE id=?",
                         (encoded(manifest).decode(), permit.authorization_id))
            self.event(conn, permit.authorization_id, "promoted")
            return manifest

    def verify(self, manifest: dict):
        """Verify manifest identity against the committed record and raw bytes."""
        permit_id = manifest["permit"]["authorization_id"]
        with closing(self.connect()) as conn:
            conn.execute("BEGIN")
            stored = conn.execute("SELECT promoted FROM permits WHERE id=?", (permit_id,)).fetchone()
            if not stored or stored[0] != encoded(manifest).decode():
                raise ValueError("Manifest disagrees with committed promotion")
            expected = [(page["request_sha256"], page["raw_sha256"]) for page in manifest["pages"]]
            actual = [(sha(scope.encode()), sha(payload)) for scope,payload in conn.execute(
                "SELECT scope,payload FROM requests WHERE permit_id=? AND status='complete'", (permit_id,))]
            if sorted(expected) != sorted(actual):
                raise ValueError("Raw payload integrity failure")


def validate_rows(payload, permit, window, max_rows):
    if permit.provider == "us_treasury":
        from autotrader.treasury_archive import validate_csv

        if len(payload) != permit.source_object.size or sha(payload) != permit.source_object.sha256:
            raise ValueError("Treasury bytes disagree with the independently approved object")
        return validate_csv(payload, window.start, window.end, max_rows)
    rows = parse_json(payload)
    if not isinstance(rows, list) or not 0 < len(rows) <= max_rows:
        raise ValueError("Invalid number of rows")
    previous = None
    for row in rows:
        if set(row) != {"symbol", "event_at", "available_at", *permit.fields} or row["symbol"] != permit.vendor_symbol:
            raise ValueError("Unexpected symbol or fields")
        times = Scope(start=row["event_at"], end=row["available_at"])
        if (not window.start <= times.start < window.end or times.end > permit.available_before
                or (previous is not None and previous >= times.start)):
            raise ValueError("Observation outside temporal scope, duplicate or unsorted")
        if any(type(row[field]) not in (int,float) or not math.isfinite(row[field]) or row[field] < 0
               for field in permit.fields):
            raise ValueError("Invalid numeric field")
        previous = times.start
    return rows
