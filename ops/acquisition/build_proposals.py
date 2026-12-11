"""Build unsigned batch proposals (developer side). Network use: DNS and HTTP HEAD metadata only.

python -I ops/acquisition/build_proposals.py --repo . --out DIR
Every proposal is data for the independent approver; nothing here is authorization.
"""
import argparse
import hashlib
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


def proposal(batch_id, provider, asset_class, license_file, destinations, objects, interval_ms):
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
                        "max_bytes": attempts * raw, "max_storage_bytes": raw + 1048576},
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
    return proposal("treasury-par-1990-2023-b1", "us_treasury", "rates", LICENSES / "us-treasury.txt",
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


args.out.mkdir(parents=True, exist_ok=True)
for build in (treasury, bls) + ((sec,) if args.sec_user_agent else ()):
    doc = build()
    path = args.out / f"{doc['permit']['batch_id']}.proposal.json"
    path.write_bytes(encoded(doc))
    print(path, len(doc["permit"]["objects"]), "objects", doc["permit"]["budgets"], doc["permit"]["destinations"])
