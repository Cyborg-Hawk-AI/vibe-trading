"""Metadata-only connectivity and entitlement checks for credentialed providers (developer side).

python -I ops/acquisition/verify_providers.py [--out FILE]
Reads keys from the environment; prints statuses and entitlement facts only, never keys or raw responses.
Alpaca has no entitlement metadata endpoint, so one historical SIP daily bar for SPY (2016-01-04) is requested.
"""
import argparse
import base64
import json
import os
import urllib.error
import urllib.request

UA = {"User-Agent": "vibe-research-acquisition/1"}


def call(url, headers=None):
    request = urllib.request.Request(url, headers={**UA, **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read(1 << 20)
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except OSError as exc:
        return f"network error {type(exc).__name__}", b""


def databento(key):
    auth = {"Authorization": "Basic " + base64.b64encode((key + ":").encode()).decode()}
    status, body = call("https://hist.databento.com/v0/metadata.list_datasets", auth)
    out = {"list_datasets": status}
    if status == 200:
        datasets = json.loads(body)
        out["datasets_visible"] = len(datasets)
        for name in ("EQUS.SUMMARY", "XNAS.ITCH", "XNYS.PILLAR", "ARCX.PILLAR", "DBEQ.BASIC"):
            if name in datasets:
                code, body = call(f"https://hist.databento.com/v0/metadata.get_dataset_range?dataset={name}", auth)
                info = json.loads(body) if code == 200 else {}
                out[name] = {"status": code, "start": info.get("start") or info.get("start_date"),
                             "end": info.get("end") or info.get("end_date")}
    return out


def alpaca(key_id, secret):
    status, body = call("https://data.alpaca.markets/v2/stocks/bars?symbols=SPY&timeframe=1Day&start=2016-01-04"
                        "&end=2016-01-04T23:59:59Z&feed=sip&limit=1",
                        {"APCA-API-KEY-ID": key_id, "APCA-API-SECRET-KEY": secret})
    bars = len(json.loads(body).get("bars", {}).get("SPY", [])) if status == 200 else 0
    crypto, _ = call("https://data.alpaca.markets/v1beta3/crypto/us/bars?symbols=BTC%2FUSD&timeframe=1Day"
                     "&start=2023-01-01T00:00:00Z&end=2023-01-01T23:59:59Z&limit=1")
    return {"historical_sip_bars": status, "sip_bar_returned": bars == 1, "crypto_bars_keyless": crypto}


def bea(key):
    status, body = call(f"https://apps.bea.gov/api/data?method=GETDATASETLIST&ResultFormat=JSON&UserID={key}")
    names = []
    if status == 200:
        try:
            names = [d["DatasetName"] for d in json.loads(body)["BEAAPI"]["Results"]["Dataset"]]
        except (KeyError, TypeError, ValueError):
            return {"getdatasetlist": status, "error": "BEA returned an error (check the UserID)"}
    return {"getdatasetlist": status, "nipa_available": "NIPA" in names}


parser = argparse.ArgumentParser()
parser.add_argument("--out")
args = parser.parse_args()
env = os.environ
report = {
    "databento": databento(env["DATABENTO_API_KEY"]) if env.get("DATABENTO_API_KEY") else "DATABENTO_API_KEY not set",
    "alpaca": alpaca(env["APCA_API_KEY_ID"], env["APCA_API_SECRET_KEY"])
    if env.get("APCA_API_KEY_ID") and env.get("APCA_API_SECRET_KEY") else "APCA_API_KEY_ID/APCA_API_SECRET_KEY not set",
    "bea": bea(env["BEA_API_KEY"]) if env.get("BEA_API_KEY") else "BEA_API_KEY not set",
}
text = json.dumps(report, indent=1, sort_keys=True)
for secret in filter(None, (env.get(k) for k in ("DATABENTO_API_KEY", "APCA_API_KEY_ID", "APCA_API_SECRET_KEY", "BEA_API_KEY"))):
    assert secret not in text
print(text)
if args.out:
    open(args.out, "w").write(text + "\n")
