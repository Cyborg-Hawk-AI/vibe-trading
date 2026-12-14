"""Independently signed batch acquisition of bounded historical development data.

One Ed25519 signature authorises an explicit list of exact objects. For every
object the worker enforces the signed endpoint, request body, window, version
identity and byte/row caps per request. It reserves and charges each attempt
before dispatch, stores raw bytes content-addressed and immutable, resumes
without re-downloading, and promotes one manifest that carries the signed
authorization for downstream re-verification.

Scope limits: windows end on or before DEVELOPMENT_CUTOFF and never touch the
protected window. Eligibility is development diagnostics only. The worker's
network confinement is an OS responsibility (see ops/acquisition).
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import sqlite3
import stat
import sys
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable, Literal
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from autotrader.acquisition_policy import Scope, encoded, explicit_timestamp, guard, parse_json, sha

DEVELOPMENT_CUTOFF = datetime(2024, 1, 1, tzinfo=UTC)
HEX = r"^[a-f0-9]{64}$"
FROZEN = ConfigDict(frozen=True, extra="forbid")
USER_AGENT = "vibe-research-acquisition/1"


def _year_window(first: int, last: int) -> tuple[datetime, datetime]:
    return datetime(first, 1, 1, tzinfo=UTC), datetime(last + 1, 1, 1, tzinfo=UTC)


# ---------------------------------------------------------------- adapters

@dataclass(frozen=True)
class Adapter:
    provider: str
    check: Callable
    parse: Callable
    requires_identity: bool
    staged: Callable | None = None  # loader for a confined pre-cutoff extract; the full download is never stored
    credential: str | None = None  # injected at run time from the service manager, never signed or stored


def _treasury_rows(payload, obj):
    from autotrader.treasury_archive import validate_csv

    rows = validate_csv(payload, obj.window.start, obj.window.end, obj.max_rows)
    out = []
    for row in rows:
        raw = row["Date"]
        day = date.fromisoformat(raw) if "-" in raw else datetime.strptime(raw, "%m/%d/%Y").date()
        for tenor, value in row.items():
            if tenor != "Date" and value not in {"", "N/A"}:
                out.append({"series": f"UST_PAR_{tenor.replace(' ', '_').upper()}", "observation_date": day,
                            "period": day.isoformat(), "value": float(Decimal(value))})
    return out


def _treasury_common(obj):
    from autotrader.treasury_archive import FIELD

    if (obj.method != "GET" or obj.body is not None or obj.instruments != ("US_TREASURY_PAR_CURVE",)
            or obj.fields != (FIELD,) or obj.identity.etag is None or obj.identity.size is None):
        raise ValueError("Treasury objects are fixed GETs with an ETag and size")


def _check_treasury_archive(obj):
    from autotrader.treasury_archive import exact_object

    _treasury_common(obj)
    exact_object(obj.url, obj.window.start, obj.window.end)


TREASURY_YEAR = re.compile(
    r"https://home\.treasury\.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates\.csv/"
    r"(\d{4})/all\?type=daily_treasury_yield_curve&field_tdr_date_value=\1&page&_format=csv")


def _check_treasury_year(obj):
    _treasury_common(obj)
    match = TREASURY_YEAR.fullmatch(obj.url)
    if not match or (obj.window.start, obj.window.end) != _year_window(int(match[1]), int(match[1])):
        raise ValueError("Treasury year object must cover exactly its calendar year")


BLS_URL = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
BLS_PERIOD = re.compile(r"M(0[1-9]|1[0-3])|Q0[1-5]|S0[1-3]|A01")


def _check_bls(obj):
    body = obj.body or {}
    if (obj.method != "POST" or obj.url != BLS_URL or set(body) != {"seriesid", "startyear", "endyear"}
            or body["seriesid"] != list(obj.instruments) or not 1 <= len(obj.instruments) <= 25
            or len(set(obj.instruments)) != len(obj.instruments)
            or any(not re.fullmatch(r"[A-Z0-9]{4,30}", s) for s in obj.instruments)
            or obj.fields != ("value",) or not all(re.fullmatch(r"\d{4}", body[k]) for k in ("startyear", "endyear"))):
        raise ValueError("BLS v1 objects are exact series/year POSTs")
    first, last = int(body["startyear"]), int(body["endyear"])
    if not 0 <= last - first <= 9 or (obj.window.start, obj.window.end) != _year_window(first, last):
        raise ValueError("BLS v1 window must equal the requested years (at most 10)")


def _bls_period_start(year: int, period: str) -> date:
    kind, n = period[0], int(period[1:])
    month = {"M": min(n, 12), "Q": 3 * min(n, 4) - 2, "S": 1 if n == 1 else 7, "A": 1}[kind]
    return date(year, month, 1)


def _bls_rows(payload, obj):
    document = parse_json(payload)
    if document.get("status") != "REQUEST_SUCCEEDED":
        raise ValueError("BLS request did not succeed")
    series = document["Results"]["series"]
    if sorted(s["seriesID"] for s in series) != sorted(obj.instruments):
        raise ValueError("BLS response series differ from the signed request")
    first, last = int(obj.body["startyear"]), int(obj.body["endyear"])
    out, seen = [], set()
    for entry in series:
        for item in entry["data"]:
            year, period = int(item["year"]), item["period"]
            if not first <= year <= last or not BLS_PERIOD.fullmatch(period):
                raise ValueError("BLS observation outside the signed scope")
            key = (entry["seriesID"], year, period)
            if key in seen:
                raise ValueError("Duplicate BLS observation")
            seen.add(key)
            if item["value"].strip() == "-":
                continue
            try:
                value = Decimal(item["value"])
            except InvalidOperation as exc:
                raise ValueError("Malformed BLS value") from exc
            if not value.is_finite():
                raise ValueError("Nonfinite BLS value")
            out.append({"series": entry["seriesID"], "observation_date": _bls_period_start(year, period),
                        "period": f"{year}-{period}", "value": float(value)})
    if len(out) > obj.max_rows:
        raise ValueError("BLS response exceeds the row cap")
    return out


SEC_FSDS = re.compile(r"https://www\.sec\.gov/files/dera/data/financial-statement-data-sets/(\d{4})q([1-4])\.zip")
SEC_SUB = ("adsh", "cik", "name", "sic", "form", "period", "fy", "fp", "filed", "accepted", "prevrpt")
SEC_NUM = ("adsh", "tag", "version", "ddate", "qtrs", "uom", "coreg", "value")
SEC_KEY = ["adsh", "tag", "version", "ddate", "qtrs", "uom", "segments", "coreg"]
SEC_MAX_UNCOMPRESSED = 4 << 30


def _quarter_window(year: int, quarter: int) -> tuple[datetime, datetime]:
    start = datetime(year, 3 * quarter - 2, 1, tzinfo=UTC)
    return start, (datetime(year + 1, 1, 1, tzinfo=UTC) if quarter == 4 else datetime(year, 3 * quarter + 1, 1, tzinfo=UTC))


def _check_sec_fsds(obj):
    match = SEC_FSDS.fullmatch(obj.url)
    if (not match or obj.method != "GET" or obj.body is not None or obj.instruments != ("SEC_FSDS_ALL_FILERS",)
            or obj.fields != ("sub", "num") or obj.identity.size is None
            or not obj.user_agent or "@" not in obj.user_agent
            or (obj.window.start, obj.window.end) != _quarter_window(int(match[1]), int(match[2]))):
        raise ValueError("SEC financial statement objects are exact quarterly GETs with a declared contact")


def _sec_fsds_rows(payload, obj):
    """Primary-statement facts with SEC filing date and acceptance time, restricted to the signed quarter."""
    import csv
    import io
    import zipfile

    import pandas as pd

    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        if not {"sub.txt", "num.txt"} <= set(archive.namelist()):
            raise ValueError("SEC archive lacks sub.txt or num.txt")
        if sum(i.file_size for i in archive.infolist()) > SEC_MAX_UNCOMPRESSED:
            raise ValueError("SEC archive expands beyond its cap")

        def table(name, required):
            frame = pd.read_csv(archive.open(name), sep="\t", dtype=str, keep_default_na=False, na_values=[],
                                quoting=csv.QUOTE_NONE, encoding="utf-8", encoding_errors="replace")
            if missing := set(required) - set(frame.columns):
                raise ValueError(f"SEC {name} lacks {sorted(missing)}")
            return frame

        sub = table("sub.txt", SEC_SUB)
        num = table("num.txt", SEC_NUM)
    if sub["adsh"].duplicated().any() or not num["adsh"].isin(sub["adsh"]).all():
        raise ValueError("SEC submissions are not a unique cover for the numeric facts")
    filed = pd.to_datetime(sub["filed"], format="%Y%m%d").dt.tz_localize("UTC")
    accepted = (pd.to_datetime(sub["accepted"].str.slice(0, 19), format="%Y-%m-%d %H:%M:%S", errors="coerce")
                .dt.tz_localize("America/New_York", ambiguous="NaT", nonexistent="NaT").dt.tz_convert("UTC"))
    if ((filed < obj.window.start) | (filed >= obj.window.end)).any() or (accepted >= DEVELOPMENT_CUTOFF).any():
        raise ValueError("SEC submission filed outside the signed quarter")
    sub = pd.DataFrame({"adsh": sub["adsh"], "cik": sub["cik"].astype("int64"), "name": sub["name"],
                        "sic": sub["sic"].replace("", None), "form": sub["form"], "fy": sub["fy"].replace("", None),
                        "fp": sub["fp"].replace("", None),
                        "fiscal_period_end": pd.to_datetime(sub["period"], format="%Y%m%d", errors="coerce").dt.date,
                        "filed": filed.dt.date, "accepted_utc": accepted, "prevrpt": sub["prevrpt"] == "1"})
    out = pd.DataFrame({"adsh": num["adsh"], "tag": num["tag"], "version": num["version"],
                        "ddate": pd.to_datetime(num["ddate"], format="%Y%m%d").dt.date,
                        "qtrs": num["qtrs"].astype("int32"), "uom": num["uom"],
                        "segments": num["segments"] if "segments" in num else "", "coreg": num["coreg"],
                        "value": pd.to_numeric(num["value"].replace("", None), errors="raise").astype("float64")})
    if out.duplicated(SEC_KEY).any():
        raise ValueError("Duplicate SEC fact keys")
    out = out.merge(sub, on="adsh", how="left", validate="many_to_one")
    if len(out) > obj.max_rows:
        raise ValueError("SEC archive exceeds the row cap")
    return out


# ---------------------------------------------------------------- staged extracts (full-history sources)

def stage_bytes(frame) -> bytes:
    """Deterministic gzip CSV of an already window-restricted extract."""
    import gzip

    return gzip.compress(frame.to_csv(index=False, lineterminator="\n").encode(), compresslevel=6, mtime=0)


def _read_stage(payload, dates=(), text=()):
    import gzip
    import io

    import pandas as pd

    frame = pd.read_csv(io.BytesIO(gzip.decompress(payload)), dtype={c: str for c in text}, keep_default_na=True)
    for column in dates:
        frame[column] = pd.to_datetime(frame[column], utc=True, format="ISO8601")
    return frame


def _restrict(frame, column, obj):
    """Keep only rows inside the signed window; everything later is dropped inside the confined worker."""
    stamps = frame[column]
    keep = (stamps >= obj.window.start) & (stamps < obj.window.end)
    if stamps.isna().any():
        raise ValueError("Rows without a timestamp")
    return frame[keep].reset_index(drop=True)


FRENCH = re.compile(r"https://mba\.tuck\.dartmouth\.edu/pages/faculty/ken\.french/ftp/"
                    r"(F-F_Research_Data_Factors|F-F_Research_Data_5_Factors_2x3|F-F_Momentum_Factor)(_daily)?_CSV\.zip")
FRENCH_PREFIX = {"F-F_Research_Data_Factors": "FF3", "F-F_Research_Data_5_Factors_2x3": "FF5", "F-F_Momentum_Factor": "MOM"}


def _check_french(obj):
    match = FRENCH.fullmatch(obj.url)
    if (not match or obj.method != "GET" or obj.body is not None or obj.fields != ("factor_returns_pct",)
            or obj.instruments != (match[1] + (match[2] or ""),) or obj.identity != Identity()):
        raise ValueError("French library objects are fixed factor-file GETs")


def _french_rows(payload, obj):
    """First (daily or monthly) table of a Fama/French CSV: percent returns, -99.99/-999 are missing."""
    import io
    import zipfile

    import pandas as pd

    match = FRENCH.fullmatch(obj.url)
    daily = bool(match[2])
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = [n for n in archive.namelist() if n.lower().endswith(".csv")]
        if len(names) != 1 or archive.getinfo(names[0]).file_size > 64 << 20:
            raise ValueError("French archive must hold one bounded CSV")
        lines = archive.read(names[0]).decode("latin-1").splitlines()
    pattern = re.compile(r"^\s*(\d{8})\s*," if daily else r"^\s*(\d{6})\s*,")
    start = next((i for i, line in enumerate(lines) if pattern.match(line)), None)
    if start is None or not lines[start - 1].lstrip().startswith(","):
        raise ValueError("French table header not found")
    columns = [c.strip() for c in lines[start - 1].split(",")[1:]]
    if not columns or any(not re.fullmatch(r"[A-Za-z-]{2,8}", c) for c in columns):
        raise ValueError("Unexpected French columns")
    out = []
    for line in lines[start:]:
        if not pattern.match(line):
            break
        cells = [c.strip() for c in line.split(",")]
        if len(cells) != len(columns) + 1:
            raise ValueError("Ragged French row")
        stamp = cells[0]
        day = date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:]) if daily else 1)
        moment = datetime(day.year, day.month, day.day, tzinfo=UTC)
        if not obj.window.start <= moment < obj.window.end:
            continue
        for name, raw in zip(columns, cells[1:]):
            value = float(Decimal(raw))
            if value in (-99.99, -999.0):
                continue
            series = f"{FRENCH_PREFIX[match[1]]}_{name.upper().replace('-', '_')}_{'DAILY' if daily else 'MONTHLY'}"
            out.append({"series": series, "observation_date": day.isoformat(),
                        "period": day.isoformat() if daily else f"{day.year}-M{day.month:02d}", "value": value})
    if not out or len(out) > obj.max_rows:
        raise ValueError("French extract is empty or exceeds the row cap")
    return pd.DataFrame(out)


ALPACA_BARS = re.compile(r"https://data\.alpaca\.markets/v1beta3/crypto/us/bars\?symbols=([A-Z0-9]{2,10})%2FUSD"
                         r"&timeframe=(1Day|1Hour)&start=(\d{4}-\d\d-\d\dT00:00:00Z)&end=(\d{4}-\d\d-\d\dT23:59:59Z)"
                         r"&limit=10000&sort=asc")


def _check_alpaca(obj):
    match = ALPACA_BARS.fullmatch(obj.url)
    if (not match or obj.method != "GET" or obj.body is not None or obj.instruments != (f"{match[1]}/USD",)
            or obj.fields != ("ohlcv",) or obj.identity != Identity()
            or datetime.fromisoformat(match[3]) != obj.window.start
            or datetime.fromisoformat(match[4]) + timedelta(seconds=1) != obj.window.end):
        raise ValueError("Alpaca crypto objects are single-symbol, single-page bar GETs over their exact window")


def _alpaca_rows(payload, obj):
    import pandas as pd

    match = ALPACA_BARS.fullmatch(obj.url)
    document = parse_json(payload)
    if set(document) - {"bars", "next_page_token"} or document.get("next_page_token") is not None:
        raise ValueError("Alpaca response is paginated or malformed; the signed object must fit one page")
    bars = document.get("bars") or {}
    if set(bars) - set(obj.instruments):
        raise ValueError("Alpaca response has unrequested symbols")
    rows = pd.DataFrame(bars.get(obj.instruments[0], []), columns=["t", "o", "h", "l", "c", "v", "n", "vw"])
    rows = rows.rename(columns={"t": "ts", "o": "open", "h": "high", "l": "low", "c": "close", "v": "volume",
                                "n": "trades", "vw": "vwap"})
    rows["ts"] = pd.to_datetime(rows["ts"], utc=True, format="ISO8601")
    if len(rows) and ((rows["ts"] < obj.window.start) | (rows["ts"] >= obj.window.end)).any():
        raise ValueError("Alpaca bar outside the signed window")
    if rows["ts"].duplicated().any() or len(rows) > obj.max_rows:
        raise ValueError("Duplicate Alpaca bars or row cap exceeded")
    symbol = obj.instruments[0]
    rows.insert(0, "instrument_id", f"CRYPTO_SPOT:{symbol}@ALPACA")
    rows.insert(1, "symbol", symbol)
    rows.insert(2, "venue", "ALPACA")
    rows.insert(3, "timeframe", match[2])
    return rows


FOC = re.compile(r"https://files\.deepmining\.ch/api/raw/ethereum/prices/([a-z0-9_]{3,60})\.csv")
FOC_ORACLE = ["feed_description", "feed_proxy_address", "aggregator_address", "base_asset", "quote_asset",
              "global_round_id", "phase", "aggregator_round", "round_started_at_utc", "round_updated_at_utc",
              "answer_normalized", "answer_raw", "answered_in_round", "answer_status", "extraction_run_id"]
FOC_SWAP = ["timestamp", "block_number", "transaction_hash", "log_index", "transaction_index", "pool_address",
            "dex_protocol", "dex_version", "base_token_symbol", "quote_token_symbol", "base_token_address",
            "quote_token_address", "amount0_normalized", "amount1_normalized", "swap_direction", "pool_tvl_at_block",
            "slip_1k", "slip_10k", "quality_flags", "extraction_run_id"]
FOC_TEXT = ["global_round_id", "answer_raw", "answered_in_round", "transaction_hash", "pool_address",
            "base_token_address", "quote_token_address", "feed_proxy_address", "aggregator_address", "pool_fee_tier",
            "quality_flags", "extraction_run_id", "phase", "aggregator_round"]


def _check_foc(obj):
    match = FOC.fullmatch(obj.url)
    if (not match or obj.method != "GET" or obj.body is not None or obj.instruments != (match[1],)
            or obj.fields != ("chain_prices",) or obj.identity != Identity()):
        raise ValueError("FairOnChain objects are fixed price-file GETs")


def _foc_rows(payload, obj):
    """Ethereum-mainnet oracle rounds or DEX swaps, restricted to the signed window inside the worker."""
    import io

    import pandas as pd

    header = payload[:payload.find(b"\n")].decode().split(",")
    if "global_round_id" in header:
        wanted, stamp = FOC_ORACLE, "round_updated_at_utc"
    elif "transaction_hash" in header and len(header) > 5 and header[1].startswith("price_") and header[4].startswith("volume_"):
        wanted, stamp = FOC_SWAP + ["pool_fee_tier"] * ("pool_fee_tier" in header), "timestamp"
        wanted = wanted + header[1:2] + header[4:5]
    else:
        raise ValueError("Unknown FairOnChain file layout")
    if missing := set(wanted) - set(header):
        raise ValueError(f"FairOnChain file lacks {sorted(missing)}")
    frame = pd.read_csv(io.BytesIO(payload), usecols=wanted, dtype={c: str for c in FOC_TEXT if c in wanted})
    frame[stamp] = pd.to_datetime(frame[stamp], utc=True, format="ISO8601")
    for column in ("round_started_at_utc",):
        if column in frame:
            frame[column] = pd.to_datetime(frame[column], utc=True, format="ISO8601")
    frame = _restrict(frame, stamp, obj)
    if stamp == "timestamp":
        frame = frame.rename(columns={header[1]: "price", header[4]: "volume_quote"})
        frame.insert(1, "price_field", header[1])
        frame.insert(0, "instrument_id", "DEX_SWAP:" + frame["base_token_symbol"] + "/" + frame["quote_token_symbol"]
                     + "@" + frame["dex_protocol"].str.upper() + "_" + frame["dex_version"].str.upper() + ":" + frame["pool_address"])
        key = ["pool_address", "transaction_hash", "log_index"]
    else:
        frame.insert(0, "instrument_id", "ORACLE:" + frame["base_asset"] + "/" + frame["quote_asset"]
                     + "@CHAINLINK:" + frame["feed_proxy_address"])
        key = ["feed_proxy_address", "global_round_id"]
    if frame.duplicated(key).any() or len(frame) > obj.max_rows:
        raise ValueError("Duplicate FairOnChain keys or row cap exceeded")
    frame.insert(1, "file", obj.instruments[0])
    return frame


def _load_foc(payload, obj):
    frame = _read_stage(payload, text=FOC_TEXT)
    for column in ("timestamp", "round_updated_at_utc", "round_started_at_utc"):
        if column in frame:
            frame[column] = pd_utc(frame[column])
    return frame


def pd_utc(values):
    import pandas as pd

    return pd.to_datetime(values, utc=True, format="ISO8601")


def _load_french(payload, obj):
    return _read_stage(payload, text=["series", "observation_date", "period"])


# ---------------------------------------------------------------- credentialed providers

ALPACA_STOCKS = re.compile(r"https://data\.alpaca\.markets/v2/stocks/bars\?symbols=([A-Z]{1,6}(?:\.[A-Z])?)"
                           r"&timeframe=(1Day|1Hour)&start=(\d{4}-\d\d-\d\dT00:00:00Z)&end=(\d{4}-\d\d-\d\dT23:59:59Z)"
                           r"&limit=10000&adjustment=(raw|all)&feed=sip&sort=asc")


def _check_alpaca_stocks(obj):
    match = ALPACA_STOCKS.fullmatch(obj.url)
    if (not match or obj.method != "GET" or obj.body is not None or obj.fields != ("ohlcv",)
            or obj.instruments not in ((f"EQUITY:{match[1]}",), (f"ETF:{match[1]}",)) or obj.identity != Identity()
            or obj.credential != "alpaca" or datetime.fromisoformat(match[3]) != obj.window.start
            or datetime.fromisoformat(match[4]) + timedelta(seconds=1) != obj.window.end):
        raise ValueError("Alpaca stock objects are classified single-symbol, single-page SIP bar GETs over their exact window")


def _alpaca_stock_rows(payload, obj):
    import pandas as pd

    match = ALPACA_STOCKS.fullmatch(obj.url)
    document = parse_json(payload)
    if set(document) - {"bars", "next_page_token", "currency"} or document.get("next_page_token") is not None:
        raise ValueError("Alpaca response is paginated or malformed; the signed object must fit one page")
    bars = document.get("bars") or {}
    if set(bars) - {match[1]}:
        raise ValueError("Alpaca response has unrequested symbols")
    rows = pd.DataFrame(bars.get(match[1], []), columns=["t", "o", "h", "l", "c", "v", "n", "vw"]).rename(columns={
        "t": "ts", "o": "open", "h": "high", "l": "low", "c": "close", "v": "volume", "n": "trades", "vw": "vwap"})
    rows["ts"] = pd.to_datetime(rows["ts"], utc=True, format="ISO8601")
    if len(rows) and ((rows["ts"] < obj.window.start) | (rows["ts"] >= obj.window.end)).any():
        raise ValueError("Alpaca bar outside the signed window")
    if rows["ts"].duplicated().any() or len(rows) > obj.max_rows:
        raise ValueError("Duplicate Alpaca bars or row cap exceeded")
    kind = obj.instruments[0].split(":")[0]
    rows.insert(0, "instrument_id", f"{kind}:{match[1]}@ALPACA_SIP")
    rows.insert(1, "symbol", match[1])
    rows.insert(2, "security_type", kind)
    rows.insert(3, "venue", "SIP_CONSOLIDATED")
    rows.insert(4, "timeframe", match[2])
    rows.insert(5, "adjustment", match[5])
    return rows


DATABENTO = re.compile(r"https://hist\.databento\.com/v0/timeseries\.get_range\?dataset=(XNAS\.ITCH|XNYS\.PILLAR|ARCX\.PILLAR|"
                       r"EQUS\.SUMMARY|DBEQ\.BASIC)&schema=(ohlcv-1d|ohlcv-1h|bbo-1m|definition)&symbols=(ALL_SYMBOLS|[A-Z.,]{1,4000})"
                       r"&stype_in=raw_symbol&start=(\d{4}-\d\d-\d\dT00:00:00Z)&end=(\d{4}-\d\d-\d\dT00:00:00Z)"
                       r"&encoding=csv&compression=none&pretty_px=true&pretty_ts=true&map_symbols=true")
DATABENTO_VENUE = {"XNAS.ITCH": "XNAS", "XNYS.PILLAR": "XNYS", "ARCX.PILLAR": "ARCX", "EQUS.SUMMARY": "EQUS_CONSOLIDATED",
                   "DBEQ.BASIC": "DBEQ"}


def _check_databento(obj):
    match = DATABENTO.fullmatch(obj.url)
    if (not match or obj.method != "GET" or obj.body is not None or obj.fields != (match[2],) or obj.identity != Identity()
            or obj.credential != "databento" or obj.quoted_cost_usd is None
            or datetime.fromisoformat(match[4]) != obj.window.start or datetime.fromisoformat(match[5]) != obj.window.end):
        raise ValueError("Databento objects are priced, bounded CSV range GETs")
    symbols = match[3].split(",")
    if match[3] == "ALL_SYMBOLS":
        if obj.instruments != ("ALL_SYMBOLS",):
            raise ValueError("ALL_SYMBOLS objects declare ALL_SYMBOLS")
    elif sorted(i.split(":", 1)[1] for i in obj.instruments) != sorted(symbols) or any(
            i.split(":", 1)[0] not in ("EQUITY", "ETF") for i in obj.instruments):
        raise ValueError("Databento symbol objects declare each symbol's classification")


def _databento_rows(payload, obj):
    import io

    import pandas as pd

    match = DATABENTO.fullmatch(obj.url)
    if match[2] in ("bbo-1m", "definition"):
        return _databento_reference_rows(payload, obj, match)
    frame = pd.read_csv(io.BytesIO(payload), dtype={"symbol": str})
    required = {"ts_event", "instrument_id", "open", "high", "low", "close", "volume", "symbol"}
    if missing := required - set(frame.columns):
        raise ValueError(f"Databento CSV lacks {sorted(missing)}")
    frame["ts"] = pd.to_datetime(frame.pop("ts_event"), utc=True, format="ISO8601")
    if len(frame) and ((frame["ts"] < obj.window.start) | (frame["ts"] >= obj.window.end)).any():
        raise ValueError("Databento record outside the signed window")
    frame = frame.rename(columns={"instrument_id": "databento_instrument_id"})
    venue = DATABENTO_VENUE[match[1]]
    kinds = dict(i.split(":", 1)[::-1] for i in obj.instruments if ":" in i)
    frame.insert(0, "security_type", frame["symbol"].map(kinds).fillna("UNCLASSIFIED"))
    frame.insert(0, "instrument_id", frame["security_type"] + ":" + frame["symbol"] + "@" + venue)
    frame.insert(2, "venue", venue)
    frame.insert(3, "dataset", match[1])
    frame.insert(4, "timeframe", {"ohlcv-1d": "1Day", "ohlcv-1h": "1Hour"}[match[2]])
    if frame.duplicated(["databento_instrument_id", "ts"]).any() or len(frame) > obj.max_rows:
        raise ValueError("Duplicate Databento records or row cap exceeded")
    return frame



DATABENTO_BBO_COLUMNS = ["ts_recv", "ts_event", "instrument_id", "symbol", "bid_px_00", "ask_px_00", "bid_sz_00",
                         "ask_sz_00", "bid_ct_00", "ask_ct_00", "price", "size", "side"]
DATABENTO_DEFINITION_COLUMNS = ["ts_recv", "ts_event", "instrument_id", "raw_symbol", "security_update_action",
                                "instrument_class", "security_type", "activation", "expiration", "currency", "exchange",
                                "min_price_increment", "min_lot_size_round_lot", "symbol"]


def _databento_reference_rows(payload, obj, match):
    """bbo-1m quote samples and instrument definitions. Parsed by column name; anything missing fails closed.
    ts is ts_recv: the end of a bbo interval (when the quote was known) and the receipt time of a definition."""
    import io

    import pandas as pd

    schema = match[2]
    wanted = DATABENTO_BBO_COLUMNS if schema == "bbo-1m" else DATABENTO_DEFINITION_COLUMNS
    frame = pd.read_csv(io.BytesIO(payload), dtype=str, keep_default_na=False)
    optional = {"ask_ct_00", "bid_ct_00", "min_lot_size_round_lot", "exchange", "currency", "min_price_increment"}
    if missing := set(wanted) - optional - set(frame.columns):
        raise ValueError(f"Databento {schema} CSV lacks {sorted(missing)}")
    frame = frame[[c for c in wanted if c in frame.columns]].copy()
    frame["ts"] = pd.to_datetime(frame.pop("ts_recv"), utc=True, format="ISO8601")
    for col in ("ts_event", "activation", "expiration"):
        if col in frame:  # undefined timestamps become NaT rather than a guessed value
            frame[col] = pd.to_datetime(frame[col].replace("", None), utc=True, format="ISO8601", errors="coerce")
    numeric = [c for c in frame.columns if c.startswith(("bid_", "ask_")) or c in ("price", "size", "min_price_increment",
                                                                                   "min_lot_size_round_lot")]
    for col in numeric:
        frame[col] = pd.to_numeric(frame[col].replace("", None), errors="coerce")
    if len(frame) and ((frame["ts"] < obj.window.start) | (frame["ts"] >= obj.window.end)).any():
        raise ValueError("Databento record outside the signed window")
    frame = frame.rename(columns={"instrument_id": "databento_instrument_id"})
    venue = DATABENTO_VENUE[match[1]]
    frame.insert(0, "instrument_id", "LISTED:" + frame["symbol"].astype(str) + "@" + venue)
    frame.insert(1, "venue", venue)
    frame.insert(2, "dataset", match[1])
    frame.insert(3, "schema", schema)
    frame = frame.drop_duplicates()
    key = ["databento_instrument_id", "ts"] + (["security_update_action"] if schema == "definition" else [])
    if frame.duplicated(key).any() or len(frame) > obj.max_rows:
        raise ValueError("Conflicting Databento records or row cap exceeded")
    if schema == "bbo-1m":
        quoted = frame[["bid_px_00", "ask_px_00"]].notna().all(axis=1)
        if (frame.loc[quoted, "bid_px_00"] > frame.loc[quoted, "ask_px_00"]).any():
            frame["crossed"] = frame["bid_px_00"] > frame["ask_px_00"]  # kept and flagged, never dropped silently
    return frame

BEA = re.compile(r"https://apps\.bea\.gov/api/data\?method=GetData&datasetname=NIPA&TableName=(T\d{5})"
                 r"&Frequency=(A|Q|M)&Year=((?:\d{4},)*\d{4})&ResultFormat=JSON")


def _check_bea(obj):
    match = BEA.fullmatch(obj.url)
    years = [int(y) for y in match[3].split(",")] if match else []
    if (not match or "userid" in obj.url.lower() or obj.method != "GET" or obj.body is not None
            or obj.instruments != (match[1],) or obj.fields != ("value",) or obj.identity != Identity()
            or obj.credential != "bea" or years != list(range(years[0], years[-1] + 1))
            or (obj.window.start, obj.window.end) != _year_window(years[0], years[-1])):
        raise ValueError("BEA objects are keyless-signed NIPA table GETs over explicit consecutive years")


def _bea_rows(payload, obj):
    """NIPA observations only: the response echoes the request (including the UserID), so it is never stored."""
    import pandas as pd

    match = BEA.fullmatch(obj.url)
    try:
        results = parse_json(payload)["BEAAPI"]["Results"]
    except (KeyError, TypeError, ValueError):
        raise ValueError("Malformed BEA response") from None
    results = results[0] if isinstance(results, list) else results
    if "Error" in results or "Data" not in results:
        raise ValueError("BEA reported an error for the signed request")
    first, last = obj.window.start.year, obj.window.end.year - 1
    out = []
    for item in results["Data"]:
        if item.get("TableName") != match[1]:
            raise ValueError("BEA row from another table")
        period = item["TimePeriod"]
        year = int(period[:4])
        if not first <= year <= last:
            raise ValueError("BEA observation outside the signed years")
        if match[2] == "Q":
            quarter = int(period[5])
            day, label = date(year, 3 * quarter - 2, 1), f"{year}-Q{quarter}"
        elif match[2] == "M":
            month = int(period[5:7])
            day, label = date(year, month, 1), f"{year}-M{month:02d}"
        else:
            day, label = date(year, 1, 1), f"{year}-A"
        raw = str(item["DataValue"]).replace(",", "").strip()
        try:
            value = float(Decimal(raw))
        except InvalidOperation:
            continue  # "(NA)" and similar stay missing
        out.append({"series": f"BEA_{match[1]}_{item['SeriesCode']}_{match[2]}", "observation_date": day.isoformat(),
                    "period": label, "value": value})
    frame = pd.DataFrame(out, columns=["series", "observation_date", "period", "value"]).drop_duplicates()
    if frame.duplicated(["series", "period"]).any() or len(frame) > obj.max_rows:
        raise ValueError("Conflicting BEA rows or row cap exceeded")
    return frame


ADAPTERS = {
    "treasury-archive-csv-v1": Adapter("us_treasury", _check_treasury_archive, _treasury_rows, True),
    "treasury-year-csv-v1": Adapter("us_treasury", _check_treasury_year, _treasury_rows, True),
    "bls-v1-json": Adapter("us_bls", _check_bls, _bls_rows, False),
    "sec-fsds-zip-v1": Adapter("us_sec", _check_sec_fsds, _sec_fsds_rows, True),
    "french-factors-zip-v1": Adapter("french_library", _check_french, _french_rows, False, _load_french),
    "alpaca-crypto-bars-v1": Adapter("alpaca_crypto", _check_alpaca, _alpaca_rows, False),
    "foc-prices-csv-v1": Adapter("faironchain", _check_foc, _foc_rows, False, _load_foc),
    "alpaca-stock-bars-v1": Adapter("alpaca_stocks", _check_alpaca_stocks, _alpaca_stock_rows, False, credential="alpaca"),
    "databento-range-csv-v1": Adapter("databento", _check_databento, _databento_rows, False, credential="databento"),
    # staged: the BEA response echoes the UserID, so only the parsed observations are ever stored
    "bea-nipa-json-v1": Adapter("us_bea", _check_bea, _bea_rows, False, staged=_load_french, credential="bea"),
}


# ---------------------------------------------------------------- signed contract

class Identity(BaseModel):
    model_config = FROZEN
    etag: str | None = Field(default=None, pattern=r'^"[!#-~]+"$')
    sha256: str | None = Field(default=None, pattern=HEX)
    size: int | None = Field(default=None, gt=0, strict=True)


class BatchObject(BaseModel):
    model_config = FROZEN
    object_id: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,120}$")
    adapter: Literal["treasury-archive-csv-v1", "treasury-year-csv-v1", "bls-v1-json", "sec-fsds-zip-v1",
                     "french-factors-zip-v1", "alpaca-crypto-bars-v1", "foc-prices-csv-v1", "alpaca-stock-bars-v1",
                     "databento-range-csv-v1", "bea-nipa-json-v1"]
    method: Literal["GET", "POST"]
    url: str
    body: dict | None = None
    window: Scope
    instruments: tuple[str, ...] = Field(min_length=1)
    fields: tuple[str, ...] = Field(min_length=1)
    identity: Identity
    max_bytes: int = Field(gt=0, le=256 * 1024 * 1024, strict=True)
    user_agent: str | None = Field(default=None, pattern=r"^[ -~]{8,200}$")
    credential: Literal["alpaca", "databento", "bea"] | None = None  # a name only; the secret is injected at run time
    quoted_cost_usd: float | None = Field(default=None, ge=0)
    max_rows: int = Field(gt=0, le=10_000_000, strict=True)


class License(BaseModel):
    model_config = FROZEN
    license_id: str = Field(min_length=1)
    evidence_sha256: str = Field(pattern=HEX)
    permitted_use: Literal["internal_commercial_research"]
    attribution: str = Field(min_length=1)


class Budgets(BaseModel):
    model_config = FROZEN
    max_requests: int = Field(gt=0, strict=True)
    max_rows: int = Field(gt=0, strict=True)
    max_bytes: int = Field(gt=0, strict=True)
    max_storage_bytes: int = Field(gt=0, strict=True)
    max_cost_usd: float | None = Field(default=None, ge=0, le=125)


class Retry(BaseModel):
    model_config = FROZEN
    max_attempts_per_object: int = Field(ge=1, le=3, strict=True)
    min_request_interval_ms: int = Field(ge=500, strict=True)
    failures_charged: Literal[True]


class BatchPermit(BaseModel):
    model_config = FROZEN
    version: Literal[1]
    batch_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    provider: Literal["us_treasury", "us_bls", "us_sec", "french_library", "alpaca_crypto", "faironchain",
                      "alpaca_stocks", "databento", "us_bea"]
    asset_class: Literal["rates", "macro", "fundamentals", "factors", "crypto", "equities"]
    license: License
    purpose: Literal["historical_retrospective_diagnostic"]
    eligibility: Literal["development_diagnostic_only"]
    window: Scope
    destinations: dict[str, tuple[str, ...]]
    caller: str = Field(min_length=1)
    registration_sha256: str = Field(pattern=HEX)
    expires: AwareDatetime
    budgets: Budgets
    retry: Retry
    objects: tuple[BatchObject, ...] = Field(min_length=1, max_length=10_000)

    _expiry = field_validator("expires", mode="before")(explicit_timestamp)

    @model_validator(mode="after")
    def bounded(self):
        if self.expires.utcoffset() != timedelta(0) or self.window.end > DEVELOPMENT_CUTOFF:
            raise ValueError("Batch must end by the development cutoff and use a UTC expiry")
        guard(self.window)
        for host, addresses in self.destinations.items():
            if not re.fullmatch(r"[a-z0-9.-]{1,253}", host) or not 1 <= len(addresses) <= 8:
                raise ValueError("Invalid destination host")
            for address in addresses:
                ip = ipaddress.IPv4Address(address)
                if not ip.is_global or ip.is_multicast:
                    raise ValueError("Destinations must be public IPv4 addresses")
        if len({o.object_id for o in self.objects}) != len(self.objects):
            raise ValueError("Duplicate object identifiers")
        if (len(self.objects) > self.budgets.max_requests
                or sum(o.max_bytes for o in self.objects) > self.budgets.max_bytes
                or sum(o.max_rows for o in self.objects) > self.budgets.max_rows):
            raise ValueError("Budgets cannot cover one attempt per object")
        for obj in self.objects:
            adapter = ADAPTERS[obj.adapter]
            parts = urlsplit(obj.url)
            if (adapter.provider != self.provider or parts.scheme != "https" or parts.hostname not in self.destinations
                    or parts.port not in (None, 443) or parts.username or parts.fragment
                    or not self.window.start <= obj.window.start < obj.window.end <= self.window.end):
                raise ValueError(f"Object {obj.object_id} is outside the batch contract")
            adapter.check(obj)
            if adapter.requires_identity and obj.identity.sha256 is None:
                raise ValueError(f"Object {obj.object_id} needs an independently verified SHA-256")
            if obj.identity.size is not None and obj.identity.size > obj.max_bytes:
                raise ValueError("Object identity exceeds its byte cap")
            if obj.credential != adapter.credential:
                raise ValueError(f"Object {obj.object_id} names the wrong credential")
        quoted = [o.quoted_cost_usd for o in self.objects if o.quoted_cost_usd is not None]
        if self.provider == "databento":
            # Every attempt may be billed, so the signed cap covers all permitted attempts.
            if (len(quoted) != len(self.objects) or self.budgets.max_cost_usd is None
                    or sum(quoted) * self.retry.max_attempts_per_object > self.budgets.max_cost_usd):
                raise ValueError("Databento batches need quoted costs within the signed cost cap")
        elif quoted or self.budgets.max_cost_usd is not None:
            raise ValueError("Only Databento batches carry costs")
        return self


def verify_batch(document: dict, authority: Ed25519PublicKey) -> BatchPermit:
    if not isinstance(document, dict) or set(document) != {"permit", "signature"}:
        raise ValueError("Unknown signed batch envelope")
    authority.verify(bytes.fromhex(document["signature"]), encoded(document["permit"]))
    return BatchPermit.model_validate(document["permit"])


def authorize(authority, document, caller, registration) -> BatchPermit:
    from autotrader.research_registration import verify_registration

    permit = verify_batch(document, authority)
    window = verify_registration(registration).window
    if (caller != permit.caller or registration["sha256"] != permit.registration_sha256
            or registration["registration"]["dataset_identity"] != permit.batch_id
            or not window.start <= permit.window.start < permit.window.end <= window.end
            or datetime.now(UTC) >= permit.expires):
        raise PermissionError("Caller, registration, window or expiry outside the batch")
    return permit


# ---------------------------------------------------------------- transport

class PinnedHTTPS:
    """Exact-request HTTPS to independently approved IPv4 destinations.

    No DNS, proxies, redirects or retries. TLS verifies the signed hostname.
    The response is read under a hard byte cap and checked against the
    signed identity before it is returned.
    """

    def __init__(self, destinations: dict[str, tuple[str, ...]], timeout: float = 30):
        self.destinations = destinations
        self.timeout = timeout

    def __call__(self, obj: BatchObject) -> bytes:
        import http.client
        import socket
        import ssl

        parts = urlsplit(obj.url)
        host, addresses = parts.hostname, self.destinations[parts.hostname]
        timeout = self.timeout

        class Pinned(http.client.HTTPSConnection):
            def connect(self):
                last = None
                for address in addresses:
                    try:
                        raw = socket.create_connection((address, 443), timeout=timeout)
                    except OSError as exc:
                        last = exc
                        continue
                    try:
                        self.sock = self._context.wrap_socket(raw, server_hostname=host)
                        return
                    except BaseException:
                        raw.close()
                        raise
                raise ConnectionError("No approved destination accepted the connection") from last

        headers = {"Accept-Encoding": "identity", "Connection": "close", "User-Agent": obj.user_agent or USER_AGENT}
        body = None
        if obj.method == "POST":
            body = encoded(obj.body)
            headers["Content-Type"] = "application/json"
        if obj.identity.etag:
            headers["If-Match"] = obj.identity.etag
        target = parts.path + ("?" + parts.query if parts.query else "")
        if obj.credential == "databento":
            import base64

            headers["Authorization"] = "Basic " + base64.b64encode((_secret("databento") + ":").encode()).decode()
        elif obj.credential == "alpaca":
            headers["APCA-API-KEY-ID"], headers["APCA-API-SECRET-KEY"] = _secret("alpaca-key-id"), _secret("alpaca-secret")
        elif obj.credential == "bea":
            target += "&UserID=" + _secret("bea")
        if obj.adapter == "foc-prices-csv-v1":  # the files server issues an anonymous token; no account exists
            login = Pinned(host, timeout=timeout, context=ssl.create_default_context())
            try:
                login.request("POST", "/api/login", body=b"{}", headers={"Content-Type": "application/json",
                              "Accept-Encoding": "identity", "Connection": "close", "User-Agent": USER_AGENT})
                answer = login.getresponse()
                token = answer.read(8193).decode("ascii", "strict")
                if answer.status != 200 or not re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", token):
                    raise ValueError("FairOnChain anonymous login failed")
            finally:
                login.close()
            headers["X-Auth"] = token
        connection = Pinned(host, timeout=timeout, context=ssl.create_default_context())
        try:
            connection.request(obj.method, target, body=body, headers=headers)
            response = connection.getresponse()
            if (response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity"
                    or response.getheader("Content-Range") is not None):
                raise ValueError(f"Unexpected response status {response.status} or encoding")
            if obj.identity.etag is not None and response.getheader("ETag") != obj.identity.etag:
                raise ValueError("Response version differs from the signed ETag")
            lengths = [v for k, v in response.getheaders() if k.lower() == "content-length"]
            if len(lengths) > 1 or (lengths and int(lengths[0]) > obj.max_bytes):
                raise ValueError("Response length exceeds the signed cap")
            if obj.identity.size is not None and lengths != [str(obj.identity.size)]:
                raise ValueError("Response length differs from the signed size")
            payload = response.read(obj.max_bytes + 1)
        finally:
            connection.close()
        return payload


def _secret(name: str) -> str:
    """Read a credential that systemd placed for this service only (LoadCredential); never logged or stored."""
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    if not directory:
        raise PermissionError("Credential not provided to this worker by the service manager")
    value = Path(directory, name).read_text().strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", value):
        raise PermissionError(f"Credential {name} is malformed")
    return value


def check_identity(obj: BatchObject, payload: bytes):
    if type(payload) is not bytes or len(payload) > obj.max_bytes:
        raise ValueError("Payload exceeds the signed byte cap")
    if obj.identity.size is not None and len(payload) != obj.identity.size:
        raise ValueError("Payload size differs from the signed identity")
    if obj.identity.sha256 is not None and sha(payload) != obj.identity.sha256:
        raise ValueError("Payload digest differs from the signed identity")


# ---------------------------------------------------------------- worker store

def _contained(root: Path, path: Path) -> Path:
    """Refuse symlinked components and paths that resolve outside root."""
    root = Path(os.path.realpath(root))
    path = Path(path)
    if os.path.realpath(path) != str(path.absolute()) or not path.absolute().is_relative_to(root):
        raise PermissionError(f"{path} is not a plain path inside {root}")
    return path


def _read_regular(path: Path, limit: int | None = None) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError(f"{path} is not a regular file")
        data = handle.read() if limit is None else handle.read(limit + 1)
    if limit is not None and len(data) > limit:
        raise ValueError(f"{path} exceeds {limit} bytes")
    return data


class BatchStore:
    """SQLite accounting plus a content-addressed immutable raw store."""

    def __init__(self, root: Path, authority: Ed25519PublicKey, transport=None, clock=time):
        self.root, self.authority, self.transport, self.clock = Path(root), authority, transport, clock
        (self.root / "raw").mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as conn, conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS batches (id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, promoted TEXT);
                CREATE TABLE IF NOT EXISTS attempts (
                    id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL, object_id TEXT NOT NULL,
                    started TEXT NOT NULL, finished TEXT, status TEXT NOT NULL,
                    reserved_bytes INTEGER NOT NULL, reserved_rows INTEGER NOT NULL,
                    received_bytes INTEGER, rows INTEGER, raw_sha256 TEXT, error TEXT);
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL, object_id TEXT, status TEXT NOT NULL,
                    recorded_at TEXT NOT NULL);
            """)

    def connect(self):
        conn = sqlite3.connect(self.root / "ledger.sqlite", isolation_level=None)
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    @staticmethod
    def event(conn, batch_id, object_id, status):
        conn.execute("INSERT INTO events(batch_id,object_id,status,recorded_at) VALUES (?,?,?,?)",
                     (batch_id, object_id, status, datetime.now(UTC).isoformat()))

    def raw_path(self, digest: str) -> Path:
        return self.root / "raw" / digest[:2] / digest

    def _store_raw(self, payload: bytes) -> bool:
        digest = sha(payload)
        target = self.raw_path(digest)
        if target.exists():
            if sha(_read_regular(target)) != digest:
                raise ValueError("Stored raw object is corrupt")
            return False
        target.parent.mkdir(exist_ok=True)
        temporary = target.with_name(f".{digest}.{os.getpid()}.tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o444)
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.rename(temporary, target)
        return True

    def _bind(self, conn, permit: BatchPermit):
        # The contract is everything but the expiry: a renewed signature resumes the same ledger, attempts and
        # budgets; any change to objects, budgets, retry rules, window or destinations is a different batch.
        fingerprint = sha(encoded(permit.model_dump(mode="json", exclude={"expires"})))
        conn.execute("INSERT OR IGNORE INTO batches(id,fingerprint) VALUES (?,?)", (permit.batch_id, fingerprint))
        observed, promoted = conn.execute("SELECT fingerprint,promoted FROM batches WHERE id=?",
                                          (permit.batch_id,)).fetchone()
        if observed != fingerprint:
            raise PermissionError("Batch identity reused with a different contract")
        return promoted

    def _reserve(self, permit: BatchPermit, obj: BatchObject):
        """Return ('skip'|'done'|'exhausted', None), ('wait', seconds) or ('go', attempt id)."""
        with closing(self.connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if self._bind(conn, permit):
                    raise PermissionError("Batch was already promoted")
                if conn.execute("SELECT 1 FROM attempts WHERE batch_id=? AND status='pending'",
                                (permit.batch_id,)).fetchone():
                    raise PermissionError("Resolve the in-flight attempt before dispatch")
                done = conn.execute("SELECT raw_sha256 FROM attempts WHERE batch_id=? AND object_id=? "
                                    "AND status='complete'", (permit.batch_id, obj.object_id)).fetchone()
                if done:
                    if sha(_read_regular(self.raw_path(done[0]))) != done[0]:
                        raise ValueError("Stored raw object is corrupt")
                    conn.execute("COMMIT")
                    return "done", None
                tried = conn.execute("SELECT count(*) FROM attempts WHERE batch_id=? AND object_id=?",
                                     (permit.batch_id, obj.object_id)).fetchone()[0]
                if tried >= permit.retry.max_attempts_per_object:
                    conn.execute("COMMIT")
                    return "skip", None
                count, reserved_bytes, reserved_rows, last = conn.execute(
                    "SELECT count(*),coalesce(sum(reserved_bytes),0),coalesce(sum(reserved_rows),0),max(started) "
                    "FROM attempts WHERE batch_id=?", (permit.batch_id,)).fetchone()
                now = datetime.now(UTC)
                if (now >= permit.expires or count >= permit.budgets.max_requests
                        or reserved_bytes + obj.max_bytes > permit.budgets.max_bytes
                        or reserved_rows + obj.max_rows > permit.budgets.max_rows):
                    self.event(conn, permit.batch_id, obj.object_id, "budget_exhausted")
                    conn.execute("COMMIT")
                    return "exhausted", None
                if last is not None:
                    wait = (datetime.fromisoformat(last) + timedelta(
                        milliseconds=permit.retry.min_request_interval_ms) - now).total_seconds()
                    if wait > 0:
                        conn.execute("ROLLBACK")
                        return "wait", wait
                attempt = conn.execute(
                    "INSERT INTO attempts(batch_id,object_id,started,status,reserved_bytes,reserved_rows) "
                    "VALUES (?,?,?,'pending',?,?)",
                    (permit.batch_id, obj.object_id, now.isoformat(), obj.max_bytes, obj.max_rows)).lastrowid
                self.event(conn, permit.batch_id, obj.object_id, "pending")
                conn.execute("COMMIT")
                return "go", attempt
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    def _stored_bytes(self, conn, batch_id):
        digests = {d for (d,) in conn.execute("SELECT DISTINCT raw_sha256 FROM attempts WHERE batch_id=? "
                                               "AND status='complete'", (batch_id,))}
        return sum(self.raw_path(d).stat().st_size for d in digests), digests

    def _finish(self, permit, obj, attempt, payload=None, rows=None, error=None):
        with closing(self.connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            now = datetime.now(UTC).isoformat()
            if error is None:
                stored, digests = self._stored_bytes(conn, permit.batch_id)
                if sha(payload) not in digests and stored + len(payload) > permit.budgets.max_storage_bytes:
                    error = "storage budget exhausted"
                else:
                    self._store_raw(payload)
                    changed = conn.execute(
                        "UPDATE attempts SET status='complete', finished=?, received_bytes=?, rows=?, raw_sha256=? "
                        "WHERE id=? AND status='pending'", (now, len(payload), rows, sha(payload), attempt))
                    if changed.rowcount != 1:
                        conn.execute("ROLLBACK")
                        raise RuntimeError("Attempt was recovered during delivery")
                    self.event(conn, permit.batch_id, obj.object_id, "complete")
            if error is not None:
                conn.execute("UPDATE attempts SET status='failed', finished=?, received_bytes=?, error=? "
                             "WHERE id=? AND status='pending'",
                             (now, len(payload) if isinstance(payload, bytes) else None, error[:300], attempt))
                self.event(conn, permit.batch_id, obj.object_id, "failed")
            conn.execute("COMMIT")
        return error

    def run(self, document, caller, registration) -> dict:
        permit = authorize(self.authority, document, caller, registration)
        summary = {"batch_id": permit.batch_id, "complete": 0, "already_complete": 0, "failed_attempts": 0,
                   "skipped": [], "stopped": None}
        pending = list(permit.objects)
        while pending:
            obj = pending[0]
            state, value = self._reserve(permit, obj)
            if state == "wait":
                self.clock.sleep(value)
                continue
            if state == "exhausted":
                summary["stopped"] = "budget_or_expiry"
                break
            if state == "done":
                summary["already_complete"] += 1
                pending.pop(0)
                continue
            if state == "skip":
                summary["skipped"].append(obj.object_id)
                pending.pop(0)
                continue
            payload = None
            try:
                if datetime.now(UTC) >= permit.expires:
                    raise PermissionError("Batch expired before transport")
                payload = self.transport(obj)
                check_identity(obj, payload)
                adapter = ADAPTERS[obj.adapter]
                rows = adapter.parse(payload, obj)
                if len(rows) > obj.max_rows:
                    raise ValueError("Row cap exceeded")
                if adapter.staged:  # store only the confined pre-cutoff extract, never the full history
                    payload = stage_bytes(rows)
                error = self._finish(permit, obj, value, payload, len(rows))
            except Exception as exc:  # charged failure, recorded with its class
                error = self._finish(permit, obj, value, payload, error=f"{type(exc).__name__}: {exc}")
            if error is None:
                summary["complete"] += 1
                pending.pop(0)
            else:
                summary["failed_attempts"] += 1
                if error == "storage budget exhausted":
                    summary["stopped"] = "storage_budget"
                    break
        return summary

    def recover(self, batch_id: str, *, worker_stopped: Literal[True]):
        if worker_stopped is not True:
            raise ValueError("Recovery requires a confirmed stopped worker")
        with closing(self.connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE attempts SET status='interrupted' WHERE batch_id=? AND status='pending'", (batch_id,))
            self.event(conn, batch_id, None, "recovery")
            conn.execute("COMMIT")

    def promote(self, document, caller, registration, *, allow_partial: bool = False) -> dict:
        permit = authorize(self.authority, document, caller, registration)
        with closing(self.connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self._bind(conn, permit)
                if existing:
                    conn.execute("ROLLBACK")
                    manifest = json.loads(existing)
                    self.verify(manifest)
                    return manifest
                if conn.execute("SELECT 1 FROM attempts WHERE batch_id=? AND status='pending'",
                                (permit.batch_id,)).fetchone():
                    raise PermissionError("Pending attempts prevent promotion")
                attempts = conn.execute("SELECT object_id,status,raw_sha256,received_bytes,rows,error FROM attempts "
                                        "WHERE batch_id=? ORDER BY id", (permit.batch_id,)).fetchall()
                objects, missing = [], []
                for obj in permit.objects:
                    mine = [a for a in attempts if a[0] == obj.object_id]
                    done = [a for a in mine if a[1] == "complete"]
                    if not done:
                        missing.append({"object_id": obj.object_id, "attempts": len(mine),
                                        "errors": [a[5] for a in mine if a[5]]})
                        continue
                    _, _, digest, size, rows, _ = done[0]
                    objects.append({"object_id": obj.object_id, "adapter": obj.adapter,
                                    "window": obj.window.model_dump(mode="json"), "instruments": list(obj.instruments),
                                    "raw_sha256": digest, "bytes": size, "rows": rows, "attempts": len(mine)})
                if missing and not allow_partial:
                    raise ValueError(f"{len(missing)} objects incomplete; promote with allow_partial to record them")
                if not objects:
                    raise ValueError("Nothing to promote")
                manifest = {"schema": 1, "batch_id": permit.batch_id, "authorization": document,
                            "registration": registration, "complete": not missing, "objects": objects,
                            "excluded": missing, "attempts_total": len(attempts),
                            "failed_attempts": sum(a[1] == "failed" for a in attempts),
                            "observations": sum(o["rows"] for o in objects),
                            "raw_bytes": sum(o["bytes"] for o in objects),
                            "eligibility": "development_diagnostic_only", "availability_verified": False,
                            "calendar_coverage_verified": False, "promoted_at": datetime.now(UTC).isoformat()}
                for entry in objects:
                    if sha(_read_regular(self.raw_path(entry["raw_sha256"]))) != entry["raw_sha256"]:
                        raise ValueError("Raw payload integrity failure")
                manifest["sha256"] = sha(encoded(manifest))
                conn.execute("UPDATE batches SET promoted=? WHERE id=?", (encoded(manifest).decode(), permit.batch_id))
                self.event(conn, permit.batch_id, None, "promoted")
                conn.execute("COMMIT")
                return manifest
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    def verify(self, manifest: dict):
        with closing(self.connect()) as conn:
            stored = conn.execute("SELECT promoted FROM batches WHERE id=?", (manifest["batch_id"],)).fetchone()
        if not stored or stored[0] != encoded(manifest).decode():
            raise ValueError("Manifest disagrees with committed promotion")
        body = dict(manifest)
        if body.pop("sha256") != sha(encoded(body)):
            raise ValueError("Manifest digest mismatch")
        for entry in manifest["objects"]:
            if sha(_read_regular(self.raw_path(entry["raw_sha256"]))) != entry["raw_sha256"]:
                raise ValueError("Raw payload integrity failure")


def publish(store_root: Path, batch_id: str, destination: Path, authority: Ed25519PublicKey):
    """Copy a promoted batch into a new read-only directory with SHA256SUMS (operator, no network).

    Built in a sibling temporary directory and renamed into place only after every
    byte verifies, so a failure never leaves a partial publication.
    """
    import shutil
    import tempfile

    store_root = Path(os.path.realpath(store_root))
    ledger = _contained(store_root, store_root / "ledger.sqlite")
    if not stat.S_ISREG(os.lstat(ledger).st_mode):
        raise PermissionError("Ledger is not a regular file")
    if destination.exists():
        raise FileExistsError(f"{destination} already exists")
    staging = Path(tempfile.mkdtemp(prefix=f".{batch_id}.", dir=destination.parent))
    try:
        with closing(sqlite3.connect(f"file:{ledger}?mode=ro", uri=True)) as conn:
            row = conn.execute("SELECT promoted FROM batches WHERE id=?", (batch_id,)).fetchone()
            if not row or not row[0]:
                raise ValueError("Batch is not promoted")
            manifest = json.loads(row[0])
            with closing(sqlite3.connect(staging / "ledger.sqlite")) as snapshot:
                conn.backup(snapshot)
        verify_batch(manifest["authorization"], authority)
        body = dict(manifest)
        if body.pop("sha256") != sha(encoded(body)) or manifest["batch_id"] != batch_id:
            raise ValueError("Manifest digest or identity mismatch")
        (staging / "raw").mkdir()
        sums = {}
        for entry in manifest["objects"]:
            digest = entry["raw_sha256"]
            payload = _read_regular(_contained(store_root, store_root / "raw" / digest[:2] / digest))
            if sha(payload) != digest:
                raise ValueError("Raw payload integrity failure")
            if f"raw/{digest}" not in sums:
                (staging / "raw" / digest).write_bytes(payload)
                sums[f"raw/{digest}"] = digest
        (staging / "manifest.json").write_bytes(encoded(manifest))
        for name in ("manifest.json", "ledger.sqlite"):
            sums[name] = sha((staging / name).read_bytes())
        (staging / "SHA256SUMS").write_text("".join(f"{d}  {n}\n" for n, d in sorted(sums.items())))
        for path in staging.rglob("*"):
            path.chmod(0o444 if path.is_file() else 0o755)
        staging.chmod(0o755)
        os.rename(staging, destination)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return manifest


# ---------------------------------------------------------------- approver helpers

def resolve(proposal: dict, transport, *, caller: str, expires: str, sleep=time.sleep) -> dict:
    """Fill independently observed SHA-256 identities for fixed objects, then validate fully.

    Runs under the confined worker identity. Each fixed object is fetched once
    under its proposed ETag and size, parsed by its adapter, hashed and discarded.
    """
    if set(proposal) != {"permit", "registration"}:
        raise ValueError("Proposal must contain exactly permit and registration")
    body = dict(proposal["permit"], caller=caller, expires=expires)
    interval = body["retry"]["min_request_interval_ms"] / 1000
    objects, fetched = [], 0
    for raw in body["objects"]:
        entry = dict(raw, identity=dict(raw.get("identity") or {}))
        if ADAPTERS[entry["adapter"]].requires_identity and not entry["identity"].get("sha256"):
            obj = BatchObject.model_validate(entry)
            if fetched:
                sleep(interval)
            payload = transport(obj)
            fetched += 1
            check_identity(obj, payload)
            ADAPTERS[obj.adapter].parse(payload, obj)
            entry["identity"]["sha256"] = sha(payload)
        objects.append(entry)
    permit = BatchPermit.model_validate(dict(body, objects=objects))
    return {"permit": permit.model_dump(mode="json"), "registration": proposal["registration"]}


def review(proposal: dict) -> str:
    permit = BatchPermit.model_validate(proposal["permit"])
    from autotrader.research_registration import verify_registration

    verify_registration(proposal["registration"])
    if proposal["registration"]["sha256"] != permit.registration_sha256:
        raise ValueError("Registration digest differs from the permit")
    lines = [f"batch {permit.batch_id}: provider {permit.provider}, asset class {permit.asset_class}",
             f"license {permit.license.license_id} ({permit.license.permitted_use}), evidence {permit.license.evidence_sha256}",
             f"window {permit.window.start.isoformat()} .. {permit.window.end.isoformat()} (exclusive), "
             f"eligibility {permit.eligibility}, expires {permit.expires.isoformat()}, caller {permit.caller}",
             f"destinations {dict(permit.destinations)}",
             f"budgets {permit.budgets.model_dump()}  retry {permit.retry.model_dump()}",
             *([f"QUOTED COST ${sum(o.quoted_cost_usd for o in permit.objects):.2f} "
                f"(signed cap ${permit.budgets.max_cost_usd:.2f}, Databento credit $125)"] if permit.provider == "databento" else []),
             f"objects {len(permit.objects)}:"]
    for obj in permit.objects:
        identity = obj.identity.model_dump(exclude_none=True)
        lines.append(f"  {obj.object_id}  {obj.method} {obj.url}"
                     + (f" body={json.dumps(obj.body, sort_keys=True)}" if obj.body else "")
                     + f"\n      window {obj.window.start.date()}..{obj.window.end.date()}  instruments {len(obj.instruments)}"
                     + f"  max_bytes {obj.max_bytes}  identity {identity or 'provider-bounded request, no fixed version'}"
                     + (f"\n      credential {obj.credential} (injected at run time)" if obj.credential else "")
                     + (f"  quoted cost ${obj.quoted_cost_usd:.4f}" if obj.quoted_cost_usd is not None else ""))
    return "\n".join(lines)


# ---------------------------------------------------------------- operator / worker entry point

WORKER_POLICY = Path("/etc/vibe-acq/worker.json")


def worker_policy(path: Path = WORKER_POLICY) -> dict:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if info.st_uid != 0 or info.st_mode & 0o022 or not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
            raise PermissionError("Expected a small root-owned, non-writable worker policy")
        policy = parse_json(source.read(4097))
    if (set(policy) != {"uid", "caller", "authority_public_hex", "store"} or type(policy["uid"]) is not int
            or policy["uid"] <= 0 or os.getuid() != policy["uid"] or os.geteuid() != policy["uid"]):
        raise PermissionError("Run only under the independently provisioned acquisition identity")
    return policy


def read_input(path: Path, limit: int = 64 * 1024 * 1024) -> bytes:
    if str(path) == "-":
        data = sys.stdin.buffer.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Input exceeds the size limit")
        return data
    return _read_regular(path, limit)


def load_plan(path: Path):
    plan = parse_json(read_input(path))
    if set(plan) != {"authorization", "registration"}:
        raise ValueError("Plan must contain exactly authorization and registration")
    return plan["authorization"], plan["registration"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("validate", "run", "recover", "promote", "publish"):
        command = sub.add_parser(name)
        command.add_argument("--plan", type=Path, required=name != "recover")
        if name in {"validate", "publish"}:
            command.add_argument("--authority-key", type=Path, required=True)
        if name == "validate":
            command.add_argument("--caller", required=True)
        if name == "recover":
            command.add_argument("--batch-id", required=True)
            command.add_argument("--worker-stopped", action="store_true", required=True)
        if name == "promote":
            command.add_argument("--allow-partial", action="store_true")
        if name == "publish":
            command.add_argument("--store", type=Path, required=True)
            command.add_argument("--destination", type=Path, required=True)
    for name in ("resolve", "review", "canonical"):
        command = sub.add_parser(name)
        command.add_argument("--proposal", type=Path, required=True)
        if name == "resolve":
            command.add_argument("--caller", required=True)
            command.add_argument("--expires", required=True)
    args = parser.parse_args(argv)
    if args.command in {"resolve", "review", "canonical"}:
        proposal = parse_json(read_input(args.proposal))
        if args.command == "review":
            print(review(proposal))
        elif args.command == "canonical":
            BatchPermit.model_validate(proposal["permit"])
            sys.stdout.buffer.write(encoded(proposal["permit"]))
        else:
            hosts = {h: tuple(ips) for h, ips in proposal["permit"]["destinations"].items()}
            print(json.dumps(resolve(proposal, PinnedHTTPS(hosts), caller=args.caller, expires=args.expires)))
        return
    if args.command in {"validate", "publish"}:
        key = Ed25519PublicKey.from_public_bytes(_read_regular(args.authority_key, 32))
        authorization, registration = load_plan(args.plan)
        if args.command == "publish":
            permit = verify_batch(authorization, key)
            manifest = publish(args.store, permit.batch_id, args.destination, key)
            print(json.dumps({"published": str(args.destination), "manifest_sha256": manifest["sha256"],
                              "objects": len(manifest["objects"]), "observations": manifest["observations"]}))
            return
        permit = authorize(key, authorization, args.caller, registration)
        print(json.dumps({"status": "validated_offline", "batch_id": permit.batch_id, "objects": len(permit.objects),
                          "destinations": sorted({ip for ips in permit.destinations.values() for ip in ips}),
                          "budgets": permit.budgets.model_dump(), "expires": permit.expires.isoformat()}))
        return
    policy = worker_policy()
    authority = Ed25519PublicKey.from_public_bytes(bytes.fromhex(policy["authority_public_hex"]))
    if args.command == "recover":
        BatchStore(Path(policy["store"]), authority).recover(args.batch_id, worker_stopped=True)
        return
    authorization, registration = load_plan(args.plan)
    permit = verify_batch(authorization, authority)
    store = BatchStore(Path(policy["store"]), authority, PinnedHTTPS(permit.destinations))
    if args.command == "run":
        print(json.dumps(store.run(authorization, policy["caller"], registration), sort_keys=True))
    else:
        manifest = store.promote(authorization, policy["caller"], registration, allow_partial=args.allow_partial)
        print(json.dumps({"batch_id": manifest["batch_id"], "sha256": manifest["sha256"],
                          "complete": manifest["complete"], "objects": len(manifest["objects"]),
                          "observations": manifest["observations"], "raw_bytes": manifest["raw_bytes"]}))


if __name__ == "__main__":
    sys.exit(main())


def gzip_decompress(payload: bytes) -> bytes:
    import gzip

    return gzip.decompress(payload)
