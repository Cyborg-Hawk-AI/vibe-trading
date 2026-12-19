"""Exact Treasury archive contract. Observation dates are not release times."""
from __future__ import annotations

import csv
import io
import re
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

HOST = "home.treasury.gov"
ROOT = f"https://{HOST}/system/files/276/"
ARCHIVES = {
    ROOT + "yield-curve-rates-1990-2000.csv": ("1990-01-01", "2001-01-01"),
    ROOT + "yield-curve-rates-2001-2010.csv": ("2001-01-01", "2011-01-01"),
    ROOT + "yield-curve-rates-2011-2020.csv": ("2011-01-01", "2021-01-01"),
}
FIELD = "published_nominal_par_curve_percent"
TENORS = frozenset({"1 Mo", "1.5 Month", "1.5 Mo", "2 Mo", "3 Mo", "4 Mo", "6 Mo",
                    "1 Yr", "2 Yr", "3 Yr", "5 Yr", "7 Yr", "10 Yr", "20 Yr", "30 Yr"})


def exact_object(endpoint: str, start: datetime, end: datetime):
    bounds = ARCHIVES.get(endpoint)
    if bounds is None or (start, end) != tuple(
            datetime.fromisoformat(day).replace(tzinfo=UTC) for day in bounds):
        raise PermissionError("Only the full documented Treasury object window is allowed")


def parse_date(raw: str, start: datetime, end: datetime) -> date:
    """ISO, MM/DD/YYYY or the archive files' MM/DD/YY. A two-digit year is accepted only when exactly one century
    places it inside the object's window [start, end); otherwise it is refused, never guessed."""
    if "-" in raw:
        return date.fromisoformat(raw)
    if re.fullmatch(r"\d{2}/\d{2}/\d{4}", raw):
        return datetime.strptime(raw, "%m/%d/%Y").date()
    if not re.fullmatch(r"\d{2}/\d{2}/\d{2}", raw):
        raise ValueError(f"Unrecognised Treasury date {raw!r}")
    month, day, yy = (int(x) for x in raw.split("/"))
    fits = [d for d in (date(c + yy, month, day) for c in (1900, 2000)) if start.date() <= d < end.date()]
    if len(fits) != 1:
        raise ValueError(f"Two-digit Treasury year {raw!r} is outside or ambiguous for the object window")
    return fits[0]


def validate_csv(payload: bytes, start: datetime, end: datetime, max_rows: int) -> list:
    reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig")), strict=True)
    fields = reader.fieldnames
    if (not fields or fields[0] != "Date" or len(fields) < 2 or len(set(fields)) != len(fields)
            or not set(fields[1:]) <= TENORS):
        raise ValueError("Unexpected Treasury CSV header")
    rows = []
    seen = set()
    for row in reader:
        if len(rows) >= max_rows or None in row or None in row.values():
            raise ValueError("Too many observations or malformed Treasury CSV row")
        raw = row["Date"]
        observation = parse_date(raw, start, end)
        if observation in seen or not start.date() <= observation < end.date():
            raise ValueError("Duplicate or out-of-window Treasury observation")
        seen.add(observation)
        for name in fields[1:]:
            if row[name] in {"", "N/A"}:
                continue
            try:
                finite = Decimal(row[name]).is_finite()
            except InvalidOperation as exc:
                raise ValueError("Malformed Treasury yield") from exc
            if not finite:
                raise ValueError("Nonfinite Treasury yield")
        rows.append(row)
    if not rows:
        raise ValueError("Empty Treasury object")
    return rows


class TreasuryHTTPS:
    """Worker transport for independently configured, pinned Treasury HTTPS.

    The separate worker must deny egress except to the pinned IP, and the
    research runtime must lack access to this worker and its signing policy.
    """

    def __init__(self, approved_ip: str, source_object):
        from ipaddress import IPv4Address

        address = IPv4Address(approved_ip)
        if not address.is_global or address.is_multicast:
            raise ValueError("The approved Treasury destination must be a public IPv4 address")
        self.approved_ip = str(address)
        self.source_object = source_object

    def __call__(self, endpoint, params, *, max_bytes, allow_redirects, retries):
        import hashlib
        import http.client
        import socket
        import ssl
        from urllib.parse import urlsplit

        if (endpoint not in ARCHIVES or params != {} or allow_redirects is not False or retries != 0
                or type(max_bytes) is not int or not self.source_object.size <= max_bytes <= 4 * 1024 * 1024):
            raise PermissionError("Request is outside the fixed Treasury transport contract")

        approved_ip = self.approved_ip

        class PinnedHTTPS(http.client.HTTPSConnection):
            def connect(self):
                raw = socket.create_connection((approved_ip, 443), timeout=self.timeout)
                try:
                    self.sock = self._context.wrap_socket(raw, server_hostname=HOST)
                except BaseException:
                    raw.close()
                    raise

        connection = PinnedHTTPS(HOST, timeout=15, context=ssl.create_default_context())
        try:
            connection.request("GET", urlsplit(endpoint).path,
                               headers={"Accept": "text/csv", "Accept-Encoding": "identity",
                                        "If-Match": self.source_object.etag, "Connection": "close"})
            response = connection.getresponse()
            if (response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity"
                    or response.getheader("ETag") != self.source_object.etag
                    or response.getheader("Content-Range") is not None
                    or response.getheader("Transfer-Encoding") is not None):
                raise ValueError("Unexpected Treasury response status, version or encoding")
            lengths = [v for k, v in response.getheaders() if k.lower() == "content-length"]
            size = self.source_object.size
            if lengths != [str(size)]:
                raise ValueError("Treasury response length disagrees with the approved object")
            payload = response.read(size)
            if len(payload) != size or hashlib.sha256(payload).hexdigest() != self.source_object.sha256:
                raise ValueError("Treasury response body disagrees with the approved object")
            return response.status, endpoint, payload
        finally:
            connection.close()
