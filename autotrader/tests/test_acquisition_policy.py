from datetime import UTC, datetime, timedelta
import json

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from autotrader.acquisition_policy import Acquisition, Scope, encoded
from autotrader.research_registration import register_plan

START = "2024-01-01T00:00:00Z"
MID = "2024-01-02T00:00:00Z"
END = "2024-01-03T00:00:00Z"
ENDPOINT = "https://phase2a-fixture.invalid/v1/bars"


@pytest.fixture(name="records")
def records(tmp_path):
    key = Ed25519PrivateKey.generate()
    window = {"start": START, "end": END}
    item = dict.fromkeys(("hypothesis_id", "economic_thesis", "estimand", "null", "alternative",
                          "feature_availability", "model", "parameter_space", "horizon", "multiplicity_family",
                          "statistical_method", "power_analysis", "benchmark", "cost_assumptions",
                          "validation", "invalidation"), "synthetic")
    registration = register_plan(dict(item, version=1, meaningful_effect=.01, dataset_identity="pilot",
                                     window=window, max_evaluations=1, qualification="diagnostic_only"))
    permit = dict(version=1, authorization_id="pilot", provider="synthetic", adapter_version="bounded-json-v1",
                  endpoint=ENDPOINT, venue="SYNTHETIC", product="equity", instrument="CANON",
                  vendor_symbol="FIXTURE", fields=["close"], window=window, available_before=END,
                  expires=(datetime.now(UTC)+timedelta(days=1)).isoformat(), caller="test",
                  purpose="synthetic_development", license_sha256="a"*64,
                  registration_sha256=registration["sha256"], max_requests=2, max_rows=4, max_bytes=1024,
                  min_request_interval_ms=1)

    def signed(changes=None):
        value = dict(permit, **(changes or {}))
        return {"permit": value, "signature": key.sign(encoded(value)).hex()}

    calls = []

    def transport(endpoint, params, **options):
        calls.append((endpoint, params, options))
        return 200, endpoint, encoded([{"symbol":"FIXTURE","close":2.,
            "event_at":params["start"],"available_at":params["end_exclusive"]}])

    store = Acquisition(tmp_path/"acquisition.db", key.public_key(), transport)
    return store, signed, registration, calls


def page(store, signed, registration, start=START, end=END, **options):
    return store.fetch(signed, "test", registration, window=Scope(start=start,end=end),
                       max_rows=options.get("max_rows", 2), max_bytes=options.get("max_bytes", 512))


def test_protected_and_adjacent_bulk_scope_never_reaches_transport(records):
    store, sign, registration, calls = records
    for start, end in ((START, "2025-09-02T00:00:00Z"), ("2025-09-01T00:00:00Z","2025-09-02T00:00:00Z")):
        with pytest.raises(PermissionError):
            page(store, sign(), registration, start, end)
    assert calls == []


def test_partial_page_cannot_expand_past_signed_range(records):
    store, sign, registration, calls = records
    page(store, sign(), registration, START, MID)
    with pytest.raises(PermissionError, match="exceeds permit"):
        page(store, sign(), registration, MID, "2024-01-04T00:00:00Z")
    assert len(calls) == 1


@pytest.mark.parametrize("change", [
    {"provider":"okx"}, {"provider":"futu"}, {"provider":"ccxt"}, {"provider":"alphavantage"},
    {"provider":"coinbase"}, {"adapter_version":"changed"}, {"fields":["secrets"]},
    {"endpoint":"https://broker.invalid"}, {"expires":"2024-01-01T00:00:00Z"},
    {"window":{"start":None,"end":END}}, {"window":{"start":"2024-03-10T01:30:00-05:00","end":END}},
    {"available_before":"2025-09-02T00:00:00Z"},
])
def test_wrong_contract_or_scope_never_reaches_transport(records, change):
    store, sign, registration, calls = records
    with pytest.raises((ValueError, PermissionError)):
        page(store, sign(change), registration)
    assert calls == []


@pytest.mark.parametrize("field,value", [("vendor_symbol","OTHER"),("fields",["volume"]),("caller","not-test")])
def test_mutated_signed_permit_is_rejected(records, field, value):
    store, sign, registration, calls = records
    envelope = sign()
    envelope["permit"][field] = value
    with pytest.raises(InvalidSignature):
        page(store, envelope, registration)
    assert calls == []


def test_exact_cache_redirect_policy_and_immutable_promotion(records):
    store, sign, registration, calls = records
    first = page(store, sign(), registration)
    assert page(store, sign(), registration) == first
    assert len(calls) == 1
    assert calls[0][2] == {"max_bytes":512, "allow_redirects":False, "retries":0}
    manifest = store.promote(sign(), "test", registration)
    store.verify(manifest)
    with pytest.raises(ValueError, match="Manifest"):
        store.verify(dict(manifest, observations=999))
    with store.connect() as conn:
        conn.execute("UPDATE requests SET payload=?", (b"[]",))
    with pytest.raises(ValueError, match="Raw payload"):
        store.verify(manifest)


def test_cache_tampering_and_permit_identity_change(records):
    store, sign, registration, calls = records
    page(store, sign(), registration)
    with store.connect() as conn:
        conn.execute("UPDATE requests SET payload=?", (b"[]",))
    with pytest.raises(ValueError, match="Cached raw"):
        page(store, sign(), registration)
    with pytest.raises(PermissionError, match="different permit"):
        page(store, sign({"vendor_symbol":"OTHER"}), registration)
    assert len(calls) == 1


def test_redirect_scope_and_availability(records):
    store, sign, registration, calls = records
    def redirect(endpoint, params, **options):
        calls.append(options)
        assert options["allow_redirects"] is False
        return 302, "https://other.invalid", b""
    store.transport = redirect
    with pytest.raises(ValueError, match="destination"):
        page(store, sign(), registration)
    with store.connect() as conn:
        conn.execute("UPDATE requests SET started=?", ("2024-01-01T00:00:00+00:00",))
    def late(endpoint, params, **options):
        return 200, endpoint, json.dumps([{"symbol":"FIXTURE", "event_at":START,
                                         "available_at":"2024-01-04T00:00:00Z","close":2}]).encode()
    store.transport = late
    with pytest.raises(ValueError, match="temporal"):
        page(store, sign(), registration)
    with pytest.raises(PermissionError, match="budget"):
        page(store, sign(), registration)


def test_interruptions_and_partial_coverage_cannot_promote(records):
    store, sign, registration, _ = records
    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt
    store.transport = interrupted
    with pytest.raises(KeyboardInterrupt):
        page(store, sign(), registration, START, MID)
    with pytest.raises(ValueError, match="Pending"):
        store.promote(sign(), "test", registration)
    store.recover("pilot", worker_stopped=True)
    with pytest.raises(ValueError, match="tile"):
        store.promote(sign(), "test", registration)
