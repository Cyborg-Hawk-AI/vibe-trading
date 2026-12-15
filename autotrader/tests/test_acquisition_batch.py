import http.client
import json
import os
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from autotrader import acquisition_batch as ab
from autotrader.acquisition_policy import encoded, sha
from autotrader.research_registration import register_plan
from autotrader.treasury_archive import ARCHIVES, FIELD

A1990, A2001 = list(ARCHIVES)[:2]
CSV = {A1990: b"Date,1 Yr,10 Yr\n01/02/1990,7.81,7.94\n12/29/2000,5.11,5.12\n",
       A2001: b"Date,1 Yr,10 Yr\n01/02/2001,4.80,4.92\n"}
TREASURY_IP = {"home.treasury.gov": ("3.167.183.47",)}
DESIGN = dict.fromkeys(("hypothesis_id", "economic_thesis", "estimand", "null", "alternative", "feature_availability",
                        "model", "parameter_space", "horizon", "multiplicity_family", "statistical_method",
                        "power_analysis", "benchmark", "cost_assumptions", "validation", "invalidation"), "fixture")


def treasury_object(url, payload=None, **change):
    first, last = ARCHIVES[url]
    payload = CSV[url] if payload is None else payload
    value = dict(object_id=url.rsplit("/", 1)[1], adapter="treasury-archive-csv-v1", method="GET", url=url,
                 window=dict(start=first + "T00:00:00Z", end=last + "T00:00:00Z"),
                 instruments=["US_TREASURY_PAR_CURVE"], fields=[FIELD],
                 identity=dict(etag='"v1"', sha256=sha(payload), size=len(payload)), max_bytes=4096, max_rows=4096)
    return dict(value, **change)


def bls_object(first=2010, last=2019, series=("CUUR0000SA0", "LNS14000000")):
    return dict(object_id=f"bls-{first}-{last}", adapter="bls-v1-json", method="POST", url=ab.BLS_URL,
                body={"seriesid": list(series), "startyear": str(first), "endyear": str(last)},
                window=dict(start=f"{first}-01-01T00:00:00Z", end=f"{last + 1}-01-01T00:00:00Z"),
                instruments=list(series), fields=["value"], identity={}, max_bytes=1 << 20, max_rows=5000)


def bls_payload(first=2010, last=2019, series=("CUUR0000SA0", "LNS14000000"), year=None):
    data = [{"seriesID": s, "data": [{"year": str(year or first), "period": "M01", "value": "1.5", "footnotes": [{}]},
                                     {"year": str(last), "period": "M13", "value": "-", "footnotes": []}]}
            for s in series]
    return json.dumps({"status": "REQUEST_SUCCEEDED", "Results": {"series": data}}).encode()


class Batch:
    def __init__(self, tmp_path, objects, provider="us_treasury", window=("1990-01-01", "2011-01-01"), **change):
        self.key = Ed25519PrivateKey.generate()
        scope = dict(start=window[0] + "T00:00:00Z", end=window[1] + "T00:00:00Z")
        self.registration = register_plan(dict(DESIGN, version=1, meaningful_effect=.01, dataset_identity="batch-1",
                                               window=scope, max_evaluations=1, qualification="diagnostic_only"))
        destinations = TREASURY_IP if provider == "us_treasury" else {"api.bls.gov": ("23.1.2.3",)}
        self.body = dict(version=1, batch_id="batch-1", provider=provider,
                         asset_class="rates" if provider == "us_treasury" else "macro",
                         license=dict(license_id="17-USC-105", evidence_sha256="a" * 64,
                                      permitted_use="internal_commercial_research", attribution="US Government"),
                         purpose="historical_retrospective_diagnostic", eligibility="development_diagnostic_only",
                         window=scope, destinations=destinations, caller="worker",
                         registration_sha256=self.registration["sha256"],
                         expires=(datetime.now(UTC) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                         budgets=dict(max_requests=10, max_rows=100_000, max_bytes=50 << 20, max_storage_bytes=1 << 20),
                         retry=dict(max_attempts_per_object=2, min_request_interval_ms=500, failures_charged=True),
                         objects=objects)
        self.body.update(change)
        self.document = self.sign()
        self.root = tmp_path / "store"
        self.calls = []
        self.responses = {}

    def sign(self, body=None):
        body = self.body if body is None else body
        return {"permit": body, "signature": self.key.sign(encoded(body)).hex()}

    def transport(self, obj):
        self.calls.append(obj.object_id)
        response = self.responses.get(obj.object_id)
        if isinstance(response, list):
            response = response.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response if response is not None else CSV[obj.url]

    def store(self):
        return ab.BatchStore(self.root, self.key.public_key(), self.transport)

    def run(self):
        return self.store().run(self.document, "worker", self.registration)

    def promote(self, **kw):
        return self.store().promote(self.document, "worker", self.registration, **kw)


@pytest.fixture
def two(tmp_path):
    return Batch(tmp_path, [treasury_object(A1990), treasury_object(A2001)])


@pytest.mark.parametrize(("mask", "staged_mode"), [(0o022, 0o444), (0o077, 0o400)])
def test_batch_acquires_every_object_once_and_promotes_verified_manifest(two, tmp_path, mask, staged_mode):
    previous_mask = os.umask(mask)
    try:
        summary = two.run()
    finally:
        os.umask(previous_mask)
    assert summary["complete"] == 2 and two.calls == [A1990.rsplit("/", 1)[1], A2001.rsplit("/", 1)[1]]
    manifest = two.promote()
    assert manifest["complete"] and manifest["observations"] == 6 and manifest["failed_attempts"] == 0
    two.store().verify(manifest)
    with pytest.raises(PermissionError, match="already promoted"):
        two.run()
    assert len(two.calls) == 2
    for entry in manifest["objects"]:
        path = two.store().raw_path(entry["raw_sha256"])
        assert path.stat().st_mode & 0o777 == staged_mode
    published = ab.publish(two.root, "batch-1", tmp_path / "published", two.key.public_key())
    assert encoded(published) == encoded(manifest), (encoded(published)[:400], encoded(manifest)[:400])
    sums = dict(line.split()[::-1] for line in (tmp_path / "published" / "SHA256SUMS").read_text().splitlines())
    assert {name: sha((tmp_path / "published" / name).read_bytes()) for name in sums} == sums
    assert all((tmp_path / "published" / name).stat().st_mode & 0o777 == 0o444 for name in sums)


def test_crashed_worker_resumes_without_redownloading_completed_objects(two):
    two.responses[A2001.rsplit("/", 1)[1]] = [KeyboardInterrupt(), CSV[A2001]]
    with pytest.raises(KeyboardInterrupt):
        two.run()
    with pytest.raises(PermissionError, match="in-flight"):
        two.run()
    two.store().recover("batch-1", worker_stopped=True)
    second = two.run()
    assert second["already_complete"] == 1 and second["complete"] == 1
    assert two.calls.count(A1990.rsplit("/", 1)[1]) == 1 and two.calls.count(A2001.rsplit("/", 1)[1]) == 2


def test_failures_are_charged_bounded_and_block_full_promotion(two):
    name = A2001.rsplit("/", 1)[1]
    two.responses[name] = ValueError("bad gateway")
    summary = two.run()
    assert summary["failed_attempts"] == 2 and summary["skipped"] == [name] and two.calls.count(name) == 2
    assert two.run()["skipped"] == [name] and two.calls.count(name) == 2
    with pytest.raises(ValueError, match="incomplete"):
        two.promote()
    partial = two.promote(allow_partial=True)
    assert not partial["complete"] and partial["excluded"][0]["object_id"] == name
    assert partial["excluded"][0]["attempts"] == 2 and partial["failed_attempts"] == 2


@pytest.mark.parametrize("payload", [b"Date,1 Yr,10 Yr\n01/02/1990,7.81,7.95\n12/29/2000,5.11,5.12\n",
                                     CSV[A1990] + b"01/03/1990,7.0,7.0\n"])
def test_identity_mismatch_is_never_stored(tmp_path, payload):
    batch = Batch(tmp_path, [treasury_object(A1990)], window=("1990-01-01", "2001-01-01"),
                  retry=dict(max_attempts_per_object=1, min_request_interval_ms=500, failures_charged=True))
    batch.responses[A1990.rsplit("/", 1)[1]] = payload
    assert batch.run()["failed_attempts"] == 1
    assert not any(p.is_file() for p in (batch.root / "raw").rglob("*"))


def test_request_and_storage_budgets_stop_the_batch(tmp_path):
    batch = Batch(tmp_path, [treasury_object(A1990), treasury_object(A2001)],
                  budgets=dict(max_requests=2, max_rows=100_000, max_bytes=50 << 20, max_storage_bytes=1 << 20))
    batch.responses[A1990.rsplit("/", 1)[1]] = ConnectionError("down")
    summary = batch.run()
    assert summary["stopped"] == "budget_or_expiry" and len(batch.calls) == 2
    small = Batch(tmp_path / "s", [treasury_object(A1990), treasury_object(A2001)],
                  budgets=dict(max_requests=4, max_rows=100_000, max_bytes=50 << 20, max_storage_bytes=len(CSV[A1990])))
    assert small.run()["stopped"] == "storage_budget"


def test_signature_caller_expiry_and_registration_are_enforced(two):
    tampered = dict(two.document, permit=dict(two.body, caller="other"))
    with pytest.raises(InvalidSignature):
        two.store().run(tampered, "worker", two.registration)
    with pytest.raises(PermissionError):
        two.store().run(two.document, "intruder", two.registration)
    expired = two.sign(dict(two.body, expires="2020-01-01T00:00:00Z"))
    with pytest.raises(PermissionError):
        two.store().run(expired, "worker", two.registration)
    assert two.calls == []


@pytest.mark.parametrize("change", [
    {"window": dict(start="1990-01-01T00:00:00Z", end="2024-01-02T00:00:00Z")},
    {"objects": [treasury_object(A1990, window=dict(start="1990-01-01T00:00:00Z", end="2000-01-01T00:00:00Z"))]},
    {"objects": [dict(treasury_object(A1990), url="https://evil.example/yield-curve-rates-1990-2000.csv")]},
    {"objects": [treasury_object(A1990, identity=dict(etag='"v1"', size=10))]},
    {"objects": [treasury_object(A1990), treasury_object(A1990)]},
    {"objects": [bls_object()]},
    {"destinations": {"home.treasury.gov": ("127.0.0.1",)}},
    {"budgets": dict(max_requests=1, max_rows=100_000, max_bytes=50 << 20, max_storage_bytes=1 << 20),
     "objects": [treasury_object(A1990), treasury_object(A2001)]},
])
def test_contract_rejects_unbounded_or_inconsistent_batches(tmp_path, change):
    batch = Batch(tmp_path, [treasury_object(A1990)])
    with pytest.raises((ValueError, PermissionError)):
        ab.BatchPermit.model_validate(dict(batch.body, **change))


@pytest.mark.parametrize("change", [
    {"body": {"seriesid": ["CUUR0000SA0"], "startyear": "2010", "endyear": "2019"}},
    {"body": {"seriesid": ["CUUR0000SA0", "LNS14000000"], "startyear": "2000", "endyear": "2019"},
     "window": dict(start="2000-01-01T00:00:00Z", end="2020-01-01T00:00:00Z")},
    {"window": dict(start="2010-01-01T00:00:00Z", end="2021-01-01T00:00:00Z")},
    {"method": "GET"},
])
def test_bls_contract_binds_exact_series_and_years(tmp_path, change):
    batch = Batch(tmp_path, [bls_object()], provider="us_bls", window=("1990-01-01", "2024-01-01"))
    with pytest.raises(ValueError):
        ab.BatchPermit.model_validate(dict(batch.body, objects=[dict(bls_object(), **change)]))


def test_bls_batch_parses_bounded_series_and_rejects_scope_drift(tmp_path):
    batch = Batch(tmp_path, [bls_object(), bls_object(2000, 2009)], provider="us_bls", window=("1990-01-01", "2024-01-01"),
                  retry=dict(max_attempts_per_object=1, min_request_interval_ms=500, failures_charged=True))
    batch.responses = {"bls-2010-2019": bls_payload(), "bls-2000-2009": bls_payload(2000, 2009, year=2010)}
    summary = batch.run()
    assert summary["complete"] == 1 and summary["skipped"] == ["bls-2000-2009"] and summary["failed_attempts"] == 1
    rows = ab.ADAPTERS["bls-v1-json"].parse(bls_payload(), ab.BatchObject.model_validate(bls_object()))
    assert {(r["series"], r["period"]) for r in rows} == {("CUUR0000SA0", "2010-M01"), ("LNS14000000", "2010-M01")}
    extra = bls_payload(series=("CUUR0000SA0", "LNS14000000", "CES0000000001"))
    with pytest.raises(ValueError, match="series differ"):
        ab.ADAPTERS["bls-v1-json"].parse(extra, ab.BatchObject.model_validate(bls_object()))


def test_pending_attempt_blocks_dispatch_until_recovered(two):
    store = two.store()
    state, attempt = store._reserve(ab.verify_batch(two.document, two.key.public_key()),
                                    ab.BatchObject.model_validate(treasury_object(A1990)))
    assert state == "go"
    with pytest.raises(PermissionError, match="in-flight"):
        two.run()
    store.recover("batch-1", worker_stopped=True)
    assert two.run()["complete"] == 2


def test_identical_raw_bytes_are_stored_once(tmp_path, two):
    store = two.store()
    assert store._store_raw(b"same") is True and store._store_raw(b"same") is False


def test_publish_refuses_symlinked_store_paths(two, tmp_path):
    two.run()
    manifest = two.promote()
    digest = manifest["objects"][0]["raw_sha256"]
    raw = two.store().raw_path(digest)
    os.chmod(raw.parent, 0o755)
    raw.unlink()
    os.symlink("/etc/passwd", raw)
    with pytest.raises((PermissionError, OSError)):
        ab.publish(two.root, "batch-1", tmp_path / "out", two.key.public_key())
    assert not (tmp_path / "out").exists() and not list(tmp_path.glob(".batch-1.*"))


@pytest.mark.parametrize("headers", [
    [("ETag", '"v2"'), ("Content-Length", "5")],
    [("ETag", '"v1"'), ("Content-Length", "99")],
    [("ETag", '"v1"'), ("Content-Length", "5"), ("Content-Encoding", "gzip")],
])
def test_transport_rejects_other_versions_lengths_and_encodings(monkeypatch, headers):
    obj = ab.BatchObject.model_validate(treasury_object(A1990, identity=dict(etag='"v1"', sha256="0" * 64, size=5)))
    sent = {}

    class Response:
        status = 200

        def getheader(self, name, default=None):
            return next((v for k, v in headers if k.lower() == name.lower()), default)

        def getheaders(self):
            return headers

        def read(self, n):
            pytest.fail("Body read after a header mismatch")

    monkeypatch.setattr(http.client.HTTPSConnection, "request", lambda self, *a, **k: sent.update(k["headers"]))
    monkeypatch.setattr(http.client.HTTPSConnection, "getresponse", lambda self: Response())
    with pytest.raises(ValueError):
        ab.PinnedHTTPS(TREASURY_IP)(obj)
    assert sent["If-Match"] == '"v1"' and sent["Accept-Encoding"] == "identity"


def test_worker_policy_must_be_root_owned(tmp_path):
    policy = tmp_path / "worker.json"
    policy.write_text(json.dumps({"uid": os.getuid(), "caller": "w", "authority_public_hex": "00", "store": "/x"}))
    with pytest.raises(PermissionError):
        ab.worker_policy(policy)


def test_resolve_fills_observed_identity_and_round_trips_through_signature(tmp_path):
    batch = Batch(tmp_path, [treasury_object(A1990)], window=("1990-01-01", "2001-01-01"))
    unresolved = dict(batch.body, objects=[dict(treasury_object(A1990), identity=dict(etag='"v1"', size=len(CSV[A1990])))])
    proposal = {"permit": unresolved, "registration": batch.registration}
    with pytest.raises(ValueError):
        ab.BatchPermit.model_validate(unresolved)
    resolved = ab.resolve(proposal, batch.transport, caller="worker", expires=batch.body["expires"], sleep=lambda s: None)
    assert resolved["permit"]["objects"][0]["identity"]["sha256"] == sha(CSV[A1990])
    document = batch.sign(resolved["permit"])
    assert ab.verify_batch(document, batch.key.public_key()).objects[0].identity.sha256 == sha(CSV[A1990])
    assert "batch-1" in ab.review(resolved) and A1990 in ab.review(resolved)
    batch.document = document
    assert batch.run()["complete"] == 1


@pytest.mark.parametrize("payload", [CSV[A1990][:-3], b"Date,1 Yr\n01/02/2005,1.0\n"])
def test_resolve_refuses_objects_that_do_not_match_or_leave_scope(tmp_path, payload):
    batch = Batch(tmp_path, [treasury_object(A1990)], window=("1990-01-01", "2001-01-01"))
    batch.responses[A1990.rsplit("/", 1)[1]] = payload
    unresolved = dict(batch.body, objects=[dict(treasury_object(A1990), identity=dict(etag='"v1"', size=len(CSV[A1990])))])
    with pytest.raises(ValueError):
        ab.resolve({"permit": unresolved, "registration": batch.registration}, batch.transport,
                   caller="worker", expires=batch.body["expires"], sleep=lambda s: None)


def test_renewed_signature_resumes_ledger_but_contract_changes_are_refused(two):
    two.responses = {"yield-curve-rates-2001-2010.csv": [ConnectionError("down"), ConnectionError("down")]}
    first = two.run()
    assert first["complete"] == 1 and first["failed_attempts"] == 2
    renewed = dict(two.body, expires=(datetime.now(UTC) + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    resumed = two.store().run(two.sign(renewed), "worker", two.registration)
    assert resumed["already_complete"] == 1 and resumed["skipped"] == ["yield-curve-rates-2001-2010.csv"]
    assert two.calls.count("yield-curve-rates-1990-2000.csv") == 1  # no re-download, retry budget not reset
    widened = dict(renewed, retry=dict(two.body["retry"], max_attempts_per_object=3))
    with pytest.raises(PermissionError, match="different contract"):
        two.store().run(two.sign(widened), "worker", two.registration)
