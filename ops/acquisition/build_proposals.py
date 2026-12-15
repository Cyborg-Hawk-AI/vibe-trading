"""Build unsigned batch proposals (developer side). Network use: DNS and HTTP HEAD metadata only.

python -I ops/acquisition/build_proposals.py --repo . --out DIR
Every proposal is data for the independent approver; nothing here is authorization.
"""
import argparse
import hashlib
import os
import socket
import sys
import urllib.request
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--repo", type=Path, required=True)
ap.add_argument("--out", type=Path, required=True)
ap.add_argument("--sec-user-agent", help='SEC requires "Organisation contact@domain"; omit to skip the SEC batch')
args = ap.parse_args()
sys.path.insert(0, str(args.repo))

from autotrader.acquisition_batch import BLS_URL, BatchObject  # noqa: E402
from autotrader.acquisition_policy import encoded  # noqa: E402
from autotrader.research_registration import register_plan  # noqa: E402
from autotrader.treasury_archive import ARCHIVES, FIELD  # noqa: E402

LICENSES = args.repo / "ops" / "acquisition" / "licenses"
YEAR_URL = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
            "{y}/all?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv")
BLS_SERIES = ["CUUR0000SA0", "CUSR0000SA0", "CUSR0000SA0L1E", "CUUR0000SA0L1E", "LNS14000000", "LNS11300000",
              "LNS12300000", "CES0000000001", "CES0500000003", "CES0500000002", "WPUFD4", "WPU00000000",
              "EIUIR", "PRS85006092", "JTS000000000000000JOL"]
DESIGN = {"hypothesis_id": "", "economic_thesis": "Development macro and rate context for later registered studies",
          "estimand": "Historical published values as currently served", "null": "None for acquisition",
          "alternative": "None for acquisition", "meaningful_effect": 0.01, "feature_availability":
          "Unverified: current values, no release timestamps", "model": "none", "parameter_space": "none",
          "horizon": "none", "max_evaluations": 1, "statistical_method": "descriptive diagnostics only",
          "power_analysis": "diagnostic sufficiency after acquisition", "benchmark": "none",
          "cost_assumptions": "zero-cost public data; no execution", "validation": "disabled",
          "invalidation": "scope, integrity or license inconsistency", "qualification": "diagnostic_only", "version": 1}


def ipv4(host):
    return tuple(sorted({a[4][0] for a in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)}))[:8]


def head(url, user_agent="vibe-research-acquisition/1", strong_etag=True):
    request = urllib.request.Request(url, method="HEAD", headers={"Accept-Encoding": "identity", "User-Agent": user_agent})
    with urllib.request.urlopen(request, timeout=30) as response:
        etag, size = response.headers["ETag"], int(response.headers["Content-Length"])
    if strong_etag and (not etag or etag.startswith("W/")):
        raise SystemExit(f"No strong ETag for {url}")
    return etag, size


def proposal(batch_id, provider, asset_class, license_file, destinations, objects, interval_ms, storage_factor=1):
    window = {"start": min(o["window"]["start"] for o in objects), "end": max(o["window"]["end"] for o in objects)}
    registration = register_plan(dict(DESIGN, hypothesis_id=batch_id, dataset_identity=batch_id,
                                      multiplicity_family=batch_id, window=window))
    for o in objects:
        BatchObject.model_validate(dict(o, identity={k: v for k, v in o["identity"].items() if k != "sha256"}))
    attempts = 2
    raw = sum(o["max_bytes"] for o in objects)
    body = {"version": 1, "batch_id": batch_id, "provider": provider, "asset_class": asset_class,
            "license": {"license_id": license_file.stem, "evidence_sha256": hashlib.sha256(license_file.read_bytes()).hexdigest(),
                        "permitted_use": "internal_commercial_research",
                        "attribution": license_file.read_text().split("Attribution: ")[1].splitlines()[0]},
            "purpose": "historical_retrospective_diagnostic", "eligibility": "development_diagnostic_only",
            "window": window, "destinations": destinations, "caller": "set-by-approver",
            "registration_sha256": registration["sha256"], "expires": "2000-01-01T00:00:00Z",
            "budgets": {"max_requests": attempts * len(objects), "max_rows": attempts * sum(o["max_rows"] for o in objects),
                        "max_bytes": attempts * raw, "max_storage_bytes": storage_factor * raw + 1048576},
            "retry": {"max_attempts_per_object": attempts, "min_request_interval_ms": interval_ms, "failures_charged": True},
            "objects": objects}
    return {"permit": body, "registration": registration}


def treasury():
    objects = []
    urls = [(u, ARCHIVES[u]) for u in ARCHIVES] + [(YEAR_URL.format(y=y), (f"{y}-01-01", f"{y + 1}-01-01"))
                                                    for y in (2021, 2022, 2023)]
    for url, (first, last) in urls:
        etag, size = head(url)
        object_id = (url.rsplit("/", 1)[1].removesuffix(".csv") if url in ARCHIVES else f"yield-curve-rates-{first[:4]}")
        objects.append({"object_id": object_id, "adapter": "treasury-archive-csv-v1" if url in ARCHIVES else "treasury-year-csv-v1",
                        "method": "GET", "url": url, "body": None,
                        "window": {"start": first + "T00:00:00Z", "end": last + "T00:00:00Z"},
                        "instruments": ["US_TREASURY_PAR_CURVE"], "fields": [FIELD],
                        "identity": {"etag": etag, "size": size}, "max_bytes": size, "max_rows": 4096})
    return proposal("treasury-par-1990-2023-b2", "us_treasury", "rates", LICENSES / "us-treasury.txt",
                    {"home.treasury.gov": ipv4("home.treasury.gov")}, objects, 2000)


def bls():
    objects = []
    for first, last in ((1990, 1999), (2000, 2009), (2010, 2019), (2020, 2023)):
        objects.append({"object_id": f"bls-macro-{first}-{last}", "adapter": "bls-v1-json", "method": "POST",
                        "url": BLS_URL, "body": {"seriesid": BLS_SERIES, "startyear": str(first), "endyear": str(last)},
                        "window": {"start": f"{first}-01-01T00:00:00Z", "end": f"{last + 1}-01-01T00:00:00Z"},
                        "instruments": BLS_SERIES, "fields": ["value"], "identity": {},
                        "max_bytes": 4 * 1048576, "max_rows": 25 * 10 * 13})
    return proposal("bls-macro-1990-2023-b1", "us_bls", "macro", LICENSES / "us-bls.txt",
                    {"api.bls.gov": ipv4("api.bls.gov")}, objects, 1000)


def sec():
    import time

    objects = []
    for year in range(2009, 2024):
        for quarter in range(1, 5):
            url = f"https://www.sec.gov/files/dera/data/financial-statement-data-sets/{year}q{quarter}.zip"
            _, size = head(url, args.sec_user_agent, strong_etag=False)
            time.sleep(0.5)
            end = f"{year + 1}-01-01" if quarter == 4 else f"{year}-{3 * quarter + 1:02d}-01"
            objects.append({"object_id": f"fsds-{year}q{quarter}", "adapter": "sec-fsds-zip-v1", "method": "GET",
                            "url": url, "body": None, "user_agent": args.sec_user_agent,
                            "window": {"start": f"{year}-{3 * quarter - 2:02d}-01T00:00:00Z", "end": end + "T00:00:00Z"},
                            "instruments": ["SEC_FSDS_ALL_FILERS"], "fields": ["sub", "num"],
                            "identity": {"size": size}, "max_bytes": size, "max_rows": 8_000_000})
    return proposal("sec-fsds-2009-2023-b1", "us_sec", "fundamentals", LICENSES / "us-sec.txt",
                    {"www.sec.gov": ipv4("www.sec.gov")}, objects, 1000)


FRENCH_FILES = ["F-F_Research_Data_Factors", "F-F_Research_Data_5_Factors_2x3", "F-F_Momentum_Factor"]
ALPACA_SYMBOLS = ["BTC", "ETH", "LTC", "BCH", "LINK", "UNI", "AAVE", "DOGE", "SUSHI", "MKR", "YFI", "BAT", "GRT", "SOL",
                  "DOT", "AVAX", "MATIC", "SHIB", "USDT", "USDC", "CRV", "XTZ", "TRX", "ALGO"]
FOC_LIST = "https://files.deepmining.ch/api/resources/ethereum/prices/"
MAX_OBJECT = 256 * 1024 * 1024


def french():
    objects = []
    for stem in FRENCH_FILES:
        for suffix in ("_daily", ""):
            url = f"https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/{stem}{suffix}_CSV.zip"
            _, size = head(url, strong_etag=False)
            objects.append({"object_id": f"{stem}{suffix}".lower().replace("_", "-"), "adapter": "french-factors-zip-v1",
                            "method": "GET", "url": url, "body": None,
                            "window": {"start": "1926-01-01T00:00:00Z", "end": "2024-01-01T00:00:00Z"},
                            "instruments": [stem + suffix], "fields": ["factor_returns_pct"], "identity": {},
                            "max_bytes": min(MAX_OBJECT, 4 * size), "max_rows": 400_000})
    return proposal("french-factors-1926-2023-b1", "french_library", "factors", LICENSES / "french-library.txt",
                    {"mba.tuck.dartmouth.edu": ipv4("mba.tuck.dartmouth.edu")}, objects, 2000, storage_factor=8)


def alpaca():
    """Hourly crypto bars in 7-day windows (b2). The v1beta3 endpoint cuts hourly pages at about 7 days whatever the
    limit (measured 2026-12-15: a year request returned 167 bars and a next_page_token), so b1's yearly hourly objects
    could never fit the single-page rule. The b1 daily objects completed and are published; b2 holds hourly only."""
    from datetime import datetime, timedelta, timezone

    objects = []
    for symbol in ALPACA_SYMBOLS:
        start, stop = datetime(2021, 1, 1, tzinfo=timezone.utc), datetime(2024, 1, 1, tzinfo=timezone.utc)
        while start < stop:
            end = min(start + timedelta(days=7), stop)
            fmt = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
            url = (f"https://data.alpaca.markets/v1beta3/crypto/us/bars?symbols={symbol}%2FUSD&timeframe=1Hour"
                   f"&start={fmt(start)}&end={fmt(end - timedelta(seconds=1))}&limit=10000&sort=asc")
            objects.append({"object_id": f"alpaca-{symbol.lower()}-1hour-{start:%Y%m%d}",
                            "adapter": "alpaca-crypto-bars-v1", "method": "GET", "url": url, "body": None,
                            "window": {"start": fmt(start), "end": fmt(end)},
                            "instruments": [f"{symbol}/USD"], "fields": ["ohlcv"], "identity": {},
                            "max_bytes": 1048576, "max_rows": 200})
            start = end
    return proposal("alpaca-crypto-2021-2023-b2", "alpaca_crypto", "crypto", LICENSES / "alpaca-crypto.txt",
                    {"data.alpaca.markets": ipv4("data.alpaca.markets")}, objects, 500)


def faironchain():
    import json

    login = urllib.request.Request("https://files.deepmining.ch/api/login", data=b"{}", method="POST",
                                   headers={"Content-Type": "application/json", "User-Agent": "vibe-research-acquisition/1"})
    token = urllib.request.urlopen(login, timeout=30).read().decode()
    listing = urllib.request.Request(FOC_LIST, headers={"X-Auth": token, "User-Agent": "vibe-research-acquisition/1"})
    items = json.load(urllib.request.urlopen(listing, timeout=30))["items"]
    objects, skipped = [], []
    for item in sorted(items, key=lambda i: i["name"]):
        name = item["name"]
        if not name.endswith(".csv") or name.startswith("crvusd_"):  # the Curve pool starts in 2026
            continue
        if item["size"] > MAX_OBJECT:
            skipped.append((name, item["size"]))
            continue
        stem = name.removesuffix(".csv")
        objects.append({"object_id": stem, "adapter": "foc-prices-csv-v1", "method": "GET",
                        "url": f"https://files.deepmining.ch/api/raw/ethereum/prices/{name}", "body": None,
                        "window": {"start": "2019-12-01T00:00:00Z", "end": "2024-01-01T00:00:00Z"},
                        "instruments": [stem], "fields": ["chain_prices"], "identity": {},
                        "max_bytes": min(MAX_OBJECT, int(item["size"] * 1.1)), "max_rows": 4_000_000})
    print("FairOnChain files above the per-object cap, deferred:", skipped)
    return proposal("faironchain-prices-2019-2023-b1", "faironchain", "crypto", LICENSES / "faironchain.txt",
                    {"files.deepmining.ch": ipv4("files.deepmining.ch")}, objects, 2000)


def cohort():
    from autotrader.universe import PENNY_LIQUID, US_LIQUID

    etfs = set(s.removesuffix(".US") for s in US_LIQUID[US_LIQUID.index("SPY.US"):])
    names = list(dict.fromkeys(s.removesuffix(".US") for s in US_LIQUID + PENNY_LIQUID))
    return [("ETF" if n in etfs else "EQUITY", n) for n in names]


def alpaca_stocks():
    objects = []
    for kind, symbol in cohort():
        # b2: daily only. b1 failed before any request (credential not forwarded); hourly stock pages are unverified
        # (crypto hourly pages are cut at 7 days), so hourly waits for a credentialed one-page probe.
        spans = [("1Day", "raw", 2016, 2023), ("1Day", "all", 2016, 2023)]
        for timeframe, adjustment, first, last in spans:
            url = (f"https://data.alpaca.markets/v2/stocks/bars?symbols={symbol}&timeframe={timeframe}"
                   f"&start={first}-01-01T00:00:00Z&end={last}-12-31T23:59:59Z&limit=10000&adjustment={adjustment}"
                   "&feed=sip&sort=asc")
            objects.append({"object_id": f"alpaca-{symbol.lower()}-{timeframe.lower()}-{adjustment}-{first}-{last}",
                            "adapter": "alpaca-stock-bars-v1", "method": "GET", "url": url, "body": None,
                            "credential": "alpaca", "window": {"start": f"{first}-01-01T00:00:00Z",
                                                               "end": f"{last + 1}-01-01T00:00:00Z"},
                            "instruments": [f"{kind}:{symbol}"], "fields": ["ohlcv"], "identity": {},
                            "max_bytes": 4 * 1048576, "max_rows": 10_000})
    return proposal("alpaca-stocks-2016-2023-b2", "alpaca_stocks", "equities", LICENSES / "alpaca-stocks.txt",
                    {"data.alpaca.markets": ipv4("data.alpaca.markets")}, objects, 500)


BEA_TABLES = [("T10101", "Q"), ("T10105", "Q"), ("T10106", "Q"), ("T10109", "Q"), ("T20600", "M"), ("T20805", "M")]


def bea():
    years = ",".join(str(y) for y in range(1990, 2024))
    objects = [{"object_id": f"bea-nipa-{table.lower()}-{freq.lower()}", "adapter": "bea-nipa-json-v1", "method": "GET",
                "url": f"https://apps.bea.gov/api/data?method=GetData&datasetname=NIPA&TableName={table}&Frequency={freq}"
                       f"&Year={years}&ResultFormat=JSON", "body": None, "credential": "bea",
                "window": {"start": "1990-01-01T00:00:00Z", "end": "2024-01-01T00:00:00Z"},
                "instruments": [table], "fields": ["value"], "identity": {}, "max_bytes": 32 * 1048576, "max_rows": 200_000}
               for table, freq in BEA_TABLES]
    return proposal("bea-nipa-1990-2023-b1", "us_bea", "macro", LICENSES / "us-bea.txt",
                    {"apps.bea.gov": ipv4("apps.bea.gov")}, objects, 1500)


DB = "https://hist.databento.com/v0/"
def databento_budget(env=os.environ) -> float:
    """Zero-spend guard (Phase 2A mandate: additional expenditure USD 0). Databento has no balance API, so a
    positive cap requires the owner to read the remaining credit in the portal and export it as
    DATABENTO_CREDIT_CONFIRMED_USD; the cap may never exceed that credit (credits apply before any charge)."""
    budget = float(env.get("DATABENTO_BUDGET_USD", "0"))
    if budget <= 0:
        return 0.0
    credit = float(env.get("DATABENTO_CREDIT_CONFIRMED_USD", "0"))
    if budget > credit:
        raise SystemExit(f"Databento cap ${budget:.2f} exceeds the owner-confirmed remaining credit ${credit:.2f}; "
                         "refusing (zero additional expenditure)")
    return budget


DB_BUDGET = databento_budget()


def _db(path):
    import base64
    import json

    request = urllib.request.Request(DB + path, headers={"User-Agent": "vibe-research-acquisition/1", "Authorization":
                                     "Basic " + base64.b64encode((os.environ["DATABENTO_API_KEY"] + ":").encode()).decode()})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read())


def _quarters(start, end):
    from datetime import date

    current = date.fromisoformat(start)
    stop = date.fromisoformat(end)
    while current < stop:
        nxt = date(current.year + (current.month > 9), (current.month - 1) // 3 * 3 % 12 + 4 if current.month <= 9 else 1, 1)
        yield current.isoformat(), min(nxt, stop).isoformat()
        current = nxt


def _sample_days(start, end, cadence):
    """One weekday per period: the first weekday of each quarter (definitions) or the first weekday on or after the
    15th of each month (quote samples). Fixed by rule, not chosen by outcome."""
    from datetime import date, timedelta

    first, stop = date.fromisoformat(start), date.fromisoformat(end)
    month = date(first.year, first.month, 1)
    while month < stop:
        if cadence == "month-sample" or month.month in (1, 4, 7, 10):
            day = month.replace(day=15 if cadence == "month-sample" else 1)
            while day.weekday() >= 5:
                day += timedelta(days=1)
            if first <= day < stop:
                yield day.isoformat(), (day + timedelta(days=1)).isoformat()
        month = date(month.year + month.month // 12, month.month % 12 + 1, 1)


def databento():
    from urllib.parse import urlencode

    ranges = {}
    for name in ("EQUS.SUMMARY", "XNAS.ITCH", "XNYS.PILLAR", "ARCX.PILLAR"):
        info = _db(f"metadata.get_dataset_range?dataset={name}")
        ranges[name] = str(info.get("start") or info.get("start_date"))[:10]
    classified = cohort()
    symbols = ",".join(sorted(s for _, s in classified))
    # Priority by marginal research value (Phase 2 mandate s.5): point-in-time definitions, then venue quote samples
    # for spread modelling, then all-symbol daily bars (includes later-delisted names from 2018-05; cross-provider
    # validation of Alpaca). Hourly cohort bars are dropped: they overlap Alpaca SIP hourly bars.
    groups = [("XNAS.ITCH", "definition", "ALL_SYMBOLS", "quarter-start"), ("XNAS.ITCH", "bbo-1m", symbols, "month-sample"),
              ("EQUS.SUMMARY", "ohlcv-1d", "ALL_SYMBOLS", "quarter"), ("XNAS.ITCH", "ohlcv-1d", "ALL_SYMBOLS", "quarter"),
              ("XNYS.PILLAR", "ohlcv-1d", "ALL_SYMBOLS", "quarter"), ("ARCX.PILLAR", "ohlcv-1d", "ALL_SYMBOLS", "quarter")]
    caps = {"definition": (64 * 1048576, 400_000), "bbo-1m": (96 * 1048576, 600_000)}
    objects, spent, report = [], 0.0, []
    for dataset, schema, chosen, cadence in groups:
        start = max(ranges[dataset], "2016-01-01")
        if start >= "2024-01-01":
            report.append((dataset, schema, "starts after the development cutoff"))
            continue
        batch, cost = [], 0.0
        windows = (_sample_days(start, "2024-01-01", cadence) if cadence in ("quarter-start", "month-sample")
                   else _quarters(start, "2024-01-01"))
        max_bytes, max_rows = caps.get(schema, (256 * 1048576, 6_000_000))
        for first, last in windows:
            query = {"dataset": dataset, "schema": schema, "symbols": chosen, "stype_in": "raw_symbol",
                     "start": f"{first}T00:00:00Z", "end": f"{last}T00:00:00Z"}
            price = float(_db("metadata.get_cost?" + urlencode(dict(query, mode="historical-streaming"))))
            url = DB + "timeseries.get_range?" + "&".join(f"{k}={v}" for k, v in query.items()) + \
                "&encoding=csv&compression=none&pretty_px=true&pretty_ts=true&map_symbols=true"
            instruments = ["ALL_SYMBOLS"] if chosen == "ALL_SYMBOLS" else [f"{k}:{s}" for k, s in classified]
            batch.append({"object_id": f"db-{dataset.lower().replace('.', '-')}-{schema}-{first}", "adapter":
                          "databento-range-csv-v1", "method": "GET", "url": url, "body": None, "credential": "databento",
                          "quoted_cost_usd": round(price, 6), "window": {"start": f"{first}T00:00:00Z", "end": f"{last}T00:00:00Z"},
                          "instruments": instruments, "fields": [schema], "identity": {},
                          "max_bytes": max_bytes, "max_rows": max_rows})
            cost += price
        if spent + cost <= DB_BUDGET:
            objects += batch
            spent += cost
            report.append((dataset, schema, f"included ${cost:.2f}"))
        else:
            report.append((dataset, schema, f"excluded: ${cost:.2f} would exceed the ${DB_BUDGET:.2f} cap"))
    for line in report:
        print("Databento", *line)
    print(f"Databento quoted total ${spent:.2f} of cap ${DB_BUDGET:.2f}")
    if not objects:
        return None
    doc = proposal("databento-equities-b2", "databento", "equities", LICENSES / "databento.txt",
                   {"hist.databento.com": ipv4("hist.databento.com")}, objects, 1000)
    doc["permit"]["retry"]["max_attempts_per_object"] = 1  # a failed download may still be billed
    doc["permit"]["budgets"].update(max_requests=len(objects), max_rows=sum(o["max_rows"] for o in objects),
                                    max_bytes=sum(o["max_bytes"] for o in objects),
                                    max_cost_usd=round(min(DB_BUDGET, 125), 2))
    return doc


args.out.mkdir(parents=True, exist_ok=True)

builders = [treasury, bls, french, alpaca, faironchain]
builders += [sec] if args.sec_user_agent else []
builders += [bea] if os.environ.get("BEA_API_KEY") else []
builders += [alpaca_stocks] if os.environ.get("APCA_API_KEY_ID") else []
builders += [databento] if os.environ.get("DATABENTO_API_KEY") and DB_BUDGET > 0 else []
for build in builders:
    doc = build()
    if doc is None:
        continue
    path = args.out / f"{doc['permit']['batch_id']}.proposal.json"
    path.write_bytes(encoded(doc))
    print(path, len(doc["permit"]["objects"]), "objects", doc["permit"]["budgets"], doc["permit"]["destinations"])
