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
    assert report["observations"] == 4 and report["series"] == 0
    assert list(report["files"]) == ["fundamentals/financial_statements/filings/filed_quarter=2023q4/part-fsds-2023q4.parquet"]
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
    part = tmp_path / "historical/fundamentals/financial_statements/filings/filed_quarter=2023q4/part-fsds-2023q4.parquet"
    os.chmod(part, 0o644)
    part.write_bytes(part.read_bytes() + b"x")
    with pytest.raises(ValueError):
        load_historical(part.parent.parent)


def test_unknown_series_has_no_silent_category():
    with pytest.raises(ValueError):
        ap.category("SOMETHING_ELSE")


# ---------------------------------------------------------------- factor, crypto-bar and on-chain sources

FRENCH_URL = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_daily_CSV.zip"
FRENCH_CSV = """This file was created by CMPT_ME_BEME_RETS_DAILY using the 202610 CRSP database.
The Tbill return is the simple daily rate that, over the number of trading days
in the month, compounds to 1-month TBill rate from Ibbotson and Associates Inc.

,Mkt-RF,SMB,HML,RF
19260701,    0.10,   -0.25,   -0.27,    0.01
19260702,    0.45,   -0.33,   -0.06,    0.01
20231229,   -0.36,    0.42,  -99.99,    0.02
20240102,   -0.71,    0.71,    0.80,    0.02
20251002,    0.50,    0.10,    0.10,    0.02

Copyright 2026 Eugene F. Fama and Kenneth R. French
"""


def zipped(name, text):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(name, text)
    return buffer.getvalue()


def french_object(**change):
    value = dict(object_id="ff3-daily", adapter="french-factors-zip-v1", method="GET", url=FRENCH_URL,
                 window=dict(start="1926-01-01T00:00:00Z", end="2024-01-01T00:00:00Z"),
                 instruments=["F-F_Research_Data_Factors_daily"], fields=["factor_returns_pct"], identity={},
                 max_bytes=1 << 20, max_rows=1000)
    return dict(value, **change)


def staged_batch(tmp_path, objects, provider, asset_class, host, responses, window=("1926-01-01", "2024-01-01")):
    batch = Batch(tmp_path, objects, provider=provider, asset_class=asset_class, window=window,
                  destinations={host: ("23.1.2.3",)})
    batch.responses = responses
    return batch


def test_french_extract_keeps_only_pre_cutoff_rows_and_never_stores_the_full_file(tmp_path):
    payload = zipped("F-F_Research_Data_Factors_daily.CSV", FRENCH_CSV)
    batch = staged_batch(tmp_path, [french_object()], "french_library", "factors", "mba.tuck.dartmouth.edu",
                         {"ff3-daily": payload})
    destination = published(batch, tmp_path, "published")
    raw = [p.read_bytes() for p in (destination / "raw").iterdir()]
    assert len(raw) == 1 and raw[0] != payload and b"2024-01-02" not in ab.gzip_decompress(raw[0])
    assert not any(p.read_bytes() == payload for p in (batch.root / "raw").rglob("*") if p.is_file())
    report = ap.build_dataset(destination, batch.key.public_key(), tmp_path / "dataset")
    assert report["observations"] == 11  # 3 days x 4 factors, minus one -99.99
    root = tmp_path / "historical"
    result = ap.integrate(tmp_path / "dataset", root)
    assert result["factors/market_factors/daily"]["net_new"] == 6 and result["factors/style_factors/daily"]["net_new"] == 5
    frame, _ = load_historical(root / "factors/style_factors/daily", series=["FF3_HML_DAILY"])
    assert list(frame["value"]) == [-0.27, -0.06]


ALPACA_URL = ("https://data.alpaca.markets/v1beta3/crypto/us/bars?symbols=BTC%2FUSD&timeframe=1Day"
              "&start=2023-01-01T00:00:00Z&end=2023-12-31T23:59:59Z&limit=10000&sort=asc")


def alpaca_object(url=ALPACA_URL, **change):
    value = dict(object_id="alpaca-btc-1day", adapter="alpaca-crypto-bars-v1", method="GET", url=url,
                 window=dict(start="2023-01-01T00:00:00Z", end="2024-01-01T00:00:00Z"), instruments=["BTC/USD"],
                 fields=["ohlcv"], identity={}, max_bytes=1 << 20, max_rows=10_000)
    return dict(value, **change)


def alpaca_payload(stamps=("2023-01-01T00:00:00Z", "2023-01-02T00:00:00Z"), token=None):
    bars = [{"t": t, "o": 1.0, "h": 2.0, "l": 0.5, "c": 1.5, "v": 10.0, "n": 3, "vw": 1.2} for t in stamps]
    return json.dumps({"bars": {"BTC/USD": bars}, "next_page_token": token}).encode()


def test_alpaca_bars_route_to_daily_crypto_with_venue_identity(tmp_path):
    batch = staged_batch(tmp_path, [alpaca_object()], "alpaca_crypto", "crypto", "data.alpaca.markets",
                         {"alpaca-btc-1day": alpaca_payload()}, window=("2021-01-01", "2024-01-01"))
    ap.build_dataset(published(batch, tmp_path, "published"), batch.key.public_key(), tmp_path / "dataset")
    ap.integrate(tmp_path / "dataset", tmp_path / "historical")
    frame, meta = load_historical(tmp_path / "historical/crypto/spot_bars/daily")
    assert len(frame) == 2 and set(frame["instrument_id"]) == {"CRYPTO_SPOT:BTC/USD@ALPACA"}
    assert str(frame["ts"].dt.tz) == "UTC"


@pytest.mark.parametrize("payload", [alpaca_payload(token="next"), alpaca_payload(("2024-01-01T00:00:00Z",))])
def test_alpaca_paginated_or_out_of_window_responses_are_refused(payload):
    with pytest.raises(ValueError):
        ab._alpaca_rows(payload, ab.BatchObject.model_validate(alpaca_object()))


@pytest.mark.parametrize("url", [ALPACA_URL.replace("23:59:59Z", "00:00:00Z"), ALPACA_URL.replace("limit=10000", "limit=5"),
                                 ALPACA_URL.replace("BTC%2FUSD", "BTC%2FUSD,ETH%2FUSD")])
def test_alpaca_contract_binds_exact_window_and_single_page(url):
    with pytest.raises(ValueError):
        ab._check_alpaca(ab.BatchObject.model_validate(alpaca_object(url=url)))


ORACLE = """global_round_id,phase,aggregator_round,round_updated_at_utc,answer_normalized,answer_raw,answered_in_round,round_started_at_utc,answer_status,extraction_run_id,feed_proxy_address,aggregator_address,feed_description,base_asset,quote_asset,heartbeat_seconds
36893488147419103233,2,1,2020-01-15 21:10:28+00:00,166.2798874,16627988740,36893488147419103233,2020-01-15 21:10:28+00:00,ok,r1,0xproxy,0xagg,ETH / USD,ETH,USD,3600
36893488147419103234,2,2,2023-12-31 23:00:00+00:00,2280.5,228050000000,36893488147419103234,2023-12-31 23:00:00+00:00,ok,r1,0xproxy,0xagg,ETH / USD,ETH,USD,3600
36893488147419103235,2,3,2025-10-01 00:00:00+00:00,4100.0,410000000000,36893488147419103235,2025-10-01 00:00:00+00:00,ok,r1,0xproxy,0xagg,ETH / USD,ETH,USD,3600
"""
SWAP_HEAD = ("timestamp,price_usdc_per_uni,usdc_amount,uni_amount,volume_usdc,block_number,transaction_hash,log_index,"
             "pool_address,pool_fee_tier,transaction_index,dex_protocol,dex_version,base_token_symbol,quote_token_symbol,"
             "base_token_address,quote_token_address,amount0_normalized,amount1_normalized,swap_direction,"
             "pool_tvl_at_block,slip_1k,slip_10k,quality_flags,extraction_run_id")
SWAP = SWAP_HEAD + """
2021-05-06 04:29:20+00:00,42.18,42.07,-1.0,42.07,12378632,0xaa,171,0xpool,3000,153,uniswap,v3,UNI,USDC,0xuni,0xusdc,-1.0,42.07,token1_to_token0,11807.8,,,ok,r2
2026-01-02 00:00:00+00:00,6.1,6.1,-1.0,6.1,24000000,0xbb,3,0xpool,3000,9,uniswap,v3,UNI,USDC,0xuni,0xusdc,-1.0,6.1,token1_to_token0,9000.0,,,ok,r2
"""


def foc_object(name, **change):
    value = dict(object_id=name, adapter="foc-prices-csv-v1", method="GET",
                 url=f"https://files.deepmining.ch/api/raw/ethereum/prices/{name}.csv",
                 window=dict(start="2019-12-01T00:00:00Z", end="2024-01-01T00:00:00Z"), instruments=[name],
                 fields=["chain_prices"], identity={}, max_bytes=1 << 20, max_rows=1000)
    return dict(value, **change)


def test_onchain_extracts_route_oracle_and_dex_separately_without_post_cutoff_rows(tmp_path):
    objects = [foc_object("chainlink_eth_usd"), foc_object("uni_usdc_uniswap_v3_03")]
    batch = staged_batch(tmp_path, objects, "faironchain", "crypto", "files.deepmining.ch",
                         {"chainlink_eth_usd": ORACLE.encode(), "uni_usdc_uniswap_v3_03": SWAP.encode()},
                         window=("2019-12-01", "2024-01-01"))
    destination = published(batch, tmp_path, "published")
    for path in (destination / "raw").iterdir():
        text = ab.gzip_decompress(path.read_bytes())
        assert b"2025-10-01" not in text and b"2026-01-02" not in text
    ap.build_dataset(destination, batch.key.public_key(), tmp_path / "dataset")
    root = tmp_path / "historical"
    ap.integrate(tmp_path / "dataset", root)
    rounds, _ = load_historical(root / "crypto/oracle_prices/rounds")
    swaps, _ = load_historical(root / "crypto/dex_swaps/events")
    assert len(rounds) == 2 and rounds["global_round_id"].iloc[0] == "36893488147419103233"
    assert set(rounds["instrument_id"]) == {"ORACLE:ETH/USD@CHAINLINK:0xproxy"}
    assert len(swaps) == 1 and swaps["instrument_id"].iloc[0] == "DEX_SWAP:UNI/USDC@UNISWAP_V3:0xpool"
    assert swaps["price_field"].iloc[0] == "price_usdc_per_uni" and swaps["price"].iloc[0] == 42.18


def test_tree_report_summarises_every_category_without_observations(tmp_path):
    payload = zipped("F-F_Research_Data_Factors_daily.CSV", FRENCH_CSV)
    french = staged_batch(tmp_path / "f", [french_object()], "french_library", "factors", "mba.tuck.dartmouth.edu",
                          {"ff3-daily": payload})
    (tmp_path / "f").mkdir()
    ap.build_dataset(published(french, tmp_path, "pf"), french.key.public_key(), tmp_path / "df")
    sec = sec_batch(tmp_path / "s", fsds())
    (tmp_path / "s").mkdir()
    ap.build_dataset(published(sec, tmp_path, "ps"), sec.key.public_key(), tmp_path / "ds")
    alpaca = staged_batch(tmp_path / "a", [alpaca_object()], "alpaca_crypto", "crypto", "data.alpaca.markets",
                          {"alpaca-btc-1day": alpaca_payload()}, window=("2021-01-01", "2024-01-01"))
    (tmp_path / "a").mkdir()
    ap.build_dataset(published(alpaca, tmp_path, "pa"), alpaca.key.public_key(), tmp_path / "da")
    root = tmp_path / "historical"
    for d in ("df", "ds", "da"):
        ap.integrate(tmp_path / d, root)
    report = ap.tree_report(root)
    cats = report["categories"]
    assert set(cats) == {"factors/market_factors/daily", "factors/style_factors/daily",
                         "fundamentals/financial_statements/filings", "crypto/spot_bars/daily"}
    assert cats["fundamentals/financial_statements/filings"]["filers"] == 2
    assert cats["crypto/spot_bars/daily"]["instruments"]["CRYPTO_SPOT:BTC/USD@ALPACA"]["observations"] == 2
    assert report["observations_by_evidence_type"]["market_prices"] == 2


def test_staged_extract_outside_window_is_refused_at_processing():
    obj = ab.BatchObject.model_validate(foc_object("chainlink_eth_usd"))
    rows = ab._foc_rows(ORACLE.encode(), obj)
    rows.loc[0, "round_updated_at_utc"] = rows["round_updated_at_utc"].max() + __import__("pandas").Timedelta(days=4000)
    with pytest.raises(ValueError, match="leaves"):
        ap._assert_staged_window(rows, obj)


# ---------------------------------------------------------------- credentialed providers

SECRET = "SECRETKEY1234567890abcdef"
BEA_URL = ("https://apps.bea.gov/api/data?method=GetData&datasetname=NIPA&TableName=T10101&Frequency=Q"
           "&Year=2022,2023&ResultFormat=JSON")


def bea_object(url=BEA_URL, **change):
    value = dict(object_id="bea-t10101-q", adapter="bea-nipa-json-v1", method="GET", url=url, credential="bea",
                 window=dict(start="2022-01-01T00:00:00Z", end="2024-01-01T00:00:00Z"), instruments=["T10101"],
                 fields=["value"], identity={}, max_bytes=1 << 20, max_rows=1000)
    return dict(value, **change)


def bea_payload():
    data = [{"TableName": "T10101", "SeriesCode": "A191RL", "LineNumber": "1", "LineDescription": "Gross domestic product",
             "TimePeriod": period, "CL_UNIT": "Percent change, annual rate", "UNIT_MULT": "0", "DataValue": value}
            for period, value in (("2022Q1", "-1.0"), ("2023Q4", "3.4"), ("2023Q3", "(NA)"), ("2023Q2", "1,234.5"))]
    request = {"RequestParam": [{"ParameterName": "USERID", "ParameterValue": SECRET}]}
    return json.dumps({"BEAAPI": {"Request": request, "Results": {"Data": data}}}).encode()


def test_bea_stores_observations_only_never_the_echoed_key(tmp_path):
    batch = staged_batch(tmp_path, [bea_object()], "us_bea", "macro", "apps.bea.gov", {"bea-t10101-q": bea_payload()},
                         window=("2022-01-01", "2024-01-01"))
    destination = published(batch, tmp_path, "published")
    for path in list(destination.rglob("*")) + list(batch.root.rglob("*")):
        if path.is_file():
            data = path.read_bytes()
            assert SECRET.encode() not in data and SECRET.encode() not in ab.gzip_decompress(data) if data[:2] == b"\x1f\x8b" \
                else SECRET.encode() not in data
    ap.build_dataset(destination, batch.key.public_key(), tmp_path / "dataset")
    ap.integrate(tmp_path / "dataset", tmp_path / "historical")
    frame, _ = load_historical(tmp_path / "historical/macroeconomics/gdp/quarterly")
    assert sorted(frame["period"]) == ["2022-Q1", "2023-Q2", "2023-Q4"] and set(frame["series"]) == {"BEA_T10101_A191RL_Q"}


@pytest.mark.parametrize("change", [dict(url=BEA_URL + "&UserID=x"), dict(credential=None),
                                    dict(url=BEA_URL.replace("2022,2023", "2022,2024"))])
def test_bea_signed_request_never_carries_a_key_and_years_match(change):
    with pytest.raises(ValueError):
        ab._check_bea(ab.BatchObject.model_validate(bea_object(**change)))


STOCK_URL = ("https://data.alpaca.markets/v2/stocks/bars?symbols=SPY&timeframe=1Day&start=2016-01-01T00:00:00Z"
             "&end=2016-12-31T23:59:59Z&limit=10000&adjustment=all&feed=sip&sort=asc")


def stock_object(**change):
    value = dict(object_id="alpaca-spy", adapter="alpaca-stock-bars-v1", method="GET", url=STOCK_URL, credential="alpaca",
                 window=dict(start="2016-01-01T00:00:00Z", end="2017-01-01T00:00:00Z"), instruments=["ETF:SPY"],
                 fields=["ohlcv"], identity={}, max_bytes=1 << 20, max_rows=10_000)
    return dict(value, **change)


def test_alpaca_stock_bars_route_by_signed_classification(tmp_path):
    payload = json.dumps({"bars": {"SPY": [{"t": "2016-01-04T05:00:00Z", "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 9,
                                            "n": 3, "vw": 1.2}]}, "next_page_token": None, "currency": "USD"}).encode()
    batch = staged_batch(tmp_path, [stock_object()], "alpaca_stocks", "equities", "data.alpaca.markets",
                         {"alpaca-spy": payload}, window=("2016-01-01", "2024-01-01"))
    ap.build_dataset(published(batch, tmp_path, "published"), batch.key.public_key(), tmp_path / "dataset")
    ap.integrate(tmp_path / "dataset", tmp_path / "historical")
    frame, _ = load_historical(tmp_path / "historical/etfs/daily")
    assert list(frame["instrument_id"]) == ["ETF:SPY@ALPACA_SIP"] and list(frame["adjustment"]) == ["all"]
    report = ap.tree_report(tmp_path / "historical")
    assert "ETF:SPY@ALPACA_SIP|all" in report["categories"]["etfs/daily"]["instruments"]


@pytest.mark.parametrize("change", [dict(instruments=["EQUITY:QQQ"]), dict(credential=None),
                                    dict(url=STOCK_URL.replace("feed=sip", "feed=iex"))])
def test_alpaca_stock_contract(change):
    with pytest.raises(ValueError):
        ab._check_alpaca_stocks(ab.BatchObject.model_validate(stock_object(**change)))


DB_URL = ("https://hist.databento.com/v0/timeseries.get_range?dataset=XNAS.ITCH&schema=ohlcv-1d&symbols=ALL_SYMBOLS"
          "&stype_in=raw_symbol&start=2023-10-01T00:00:00Z&end=2024-01-01T00:00:00Z&encoding=csv&compression=none"
          "&pretty_px=true&pretty_ts=true&map_symbols=true")
DB_CSV = b"""ts_event,rtype,publisher_id,instrument_id,open,high,low,close,volume,symbol
2023-10-02T00:00:00.000000000Z,35,2,1001,171.2,174.3,170.9,173.7,5100000,AAPL
2023-10-02T00:00:00.000000000Z,35,2,2002,427.1,431.0,425.3,429.9,3100000,SPY
"""


def db_object(**change):
    value = dict(object_id="db-xnas-q4", adapter="databento-range-csv-v1", method="GET", url=DB_URL, credential="databento",
                 quoted_cost_usd=1.25, window=dict(start="2023-10-01T00:00:00Z", end="2024-01-01T00:00:00Z"),
                 instruments=["ALL_SYMBOLS"], fields=["ohlcv-1d"], identity={}, max_bytes=1 << 20, max_rows=1000)
    return dict(value, **change)


def db_batch(tmp_path, cost_cap=10.0, **change):
    batch = staged_batch(tmp_path, [db_object(**change)], "databento", "equities", "hist.databento.com",
                         {"db-xnas-q4": DB_CSV}, window=("2018-01-01", "2024-01-01"))
    batch.body["budgets"] = dict(batch.body["budgets"], max_cost_usd=cost_cap)
    batch.body["retry"] = dict(batch.body["retry"], max_attempts_per_object=1)
    batch.document = batch.sign()
    return batch


def test_databento_venue_bars_are_unclassified_and_venue_qualified(tmp_path):
    batch = db_batch(tmp_path)
    ap.build_dataset(published(batch, tmp_path, "published"), batch.key.public_key(), tmp_path / "dataset")
    ap.integrate(tmp_path / "dataset", tmp_path / "historical")
    frame, _ = load_historical(tmp_path / "historical/us_listed_unclassified/daily")
    assert set(frame["instrument_id"]) == {"UNCLASSIFIED:AAPL@XNAS", "UNCLASSIFIED:SPY@XNAS"}
    assert set(frame["adjustment"]) == {"raw"}


@pytest.mark.parametrize("cap,change", [(1.0, {}), (None, {}), (10.0, dict(quoted_cost_usd=None))])
def test_databento_quoted_costs_must_fit_the_signed_cap(tmp_path, cap, change):
    batch = staged_batch(tmp_path, [db_object(**change)], "databento", "equities", "hist.databento.com", {},
                         window=("2018-01-01", "2024-01-01"))
    body = dict(batch.body, budgets=dict(batch.body["budgets"], max_cost_usd=cap))
    with pytest.raises(ValueError):
        ab.BatchPermit.model_validate(body)


def test_credentials_are_injected_at_run_time_only(monkeypatch, tmp_path):
    import http.client

    (tmp_path / "bea").write_text(SECRET)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    sent = {}

    class Response:
        status = 401

        def getheader(self, name, default=None):
            return default

        def getheaders(self):
            return []

    monkeypatch.setattr(http.client.HTTPSConnection, "request", lambda self, method, target, **k: sent.update(target=target))
    monkeypatch.setattr(http.client.HTTPSConnection, "getresponse", lambda self: Response())
    obj = ab.BatchObject.model_validate(bea_object())
    with pytest.raises(ValueError) as error:
        ab.PinnedHTTPS({"apps.bea.gov": ("23.1.2.3",)})(obj)
    assert sent["target"].endswith("&UserID=" + SECRET) and SECRET not in str(error.value) and SECRET not in obj.url
    monkeypatch.delenv("CREDENTIALS_DIRECTORY")
    with pytest.raises(PermissionError):
        ab.PinnedHTTPS({"apps.bea.gov": ("23.1.2.3",)})(obj)
