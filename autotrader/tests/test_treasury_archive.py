from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from autotrader.acquisition_policy import Acquisition, Scope, SourceObject, encoded, sha
from autotrader.research_registration import register_plan
from autotrader.treasury_archive import ARCHIVES, FIELD, HOST, TreasuryHTTPS

ENDPOINT = next(iter(ARCHIVES))
START = "1990-01-01T00:00:00Z"
END = "2001-01-01T00:00:00Z"
BODY = b"Date,1 Yr,10 Yr\n01/02/1990,7.81,7.94\n"


def object_for(body):
    return SourceObject(etag='"approved-v1"', sha256=sha(body), size=len(body), scope_evidence_sha256="b"*64)



@pytest.fixture
def pilot(tmp_path):
    key = Ed25519PrivateKey.generate()
    scope = dict(start=START, end=END)
    design = dict.fromkeys(("hypothesis_id", "economic_thesis", "estimand", "null", "alternative",
                             "feature_availability", "model", "parameter_space", "horizon", "multiplicity_family",
                             "statistical_method", "power_analysis", "benchmark", "cost_assumptions",
                             "validation", "invalidation"), "retrospective Treasury fixture")
    registration = register_plan(dict(design, version=1, meaningful_effect=.01, dataset_identity="treasury",
                                     window=scope, max_evaluations=1, qualification="diagnostic_only"))
    permit = dict(version=1, authorization_id="treasury", provider="us_treasury", adapter_version="treasury-fixed-csv-v1",
                  endpoint=ENDPOINT, venue="US_TREASURY", product="nominal_par_curve",
                  instrument="US_TREASURY_PAR_CURVE", vendor_symbol="US_TREASURY_PAR_CURVE", fields=[FIELD],
                  window=scope, available_before=None, source_object=object_for(BODY).model_dump(), expires=(datetime.now(UTC)+timedelta(days=1)).isoformat(),
                  caller="test", purpose="historical_retrospective_diagnostic", license_sha256="a"*64,
                  registration_sha256=registration["sha256"], max_requests=1, max_rows=3000, max_bytes=500000,
                  min_request_interval_ms=1)
    mock = MagicMock(return_value=(200, ENDPOINT, BODY))
    store = Acquisition(tmp_path/"treasury.db", key.public_key(), mock)

    def signed(**changes):
        body = dict(permit, **changes)
        return {"permit":body, "signature":key.sign(encoded(body)).hex()}

    return store, signed, registration, mock


def acquire(pilot, *, start=START, end=END, **changes):
    store, signed, registration, _ = pilot
    return store.fetch(signed(**changes), "test", registration, window=Scope(start=start,end=end),
                       max_rows=3000, max_bytes=500000)


def test_archive_is_bounded_before_outbound_and_promoted_only_as_diagnostic(pilot):
    store, signed, registration, mock = pilot
    acquire(pilot)
    mock.assert_called_once_with(ENDPOINT, {}, max_bytes=500000, allow_redirects=False, retries=0)
    manifest = store.promote(signed(), "test", registration)
    assert manifest["observations"] == 1
    assert manifest["eligibility"] == "historical_retrospective_diagnostic_only"
    assert manifest["availability_verified"] is False
    store.verify(manifest)


@pytest.mark.parametrize("scope", [
    {"end":"1999-01-01T00:00:00Z"},
    {"endpoint":f"https://{HOST}/system/files/276/yield-curve-rates-1990-2024.csv"},
    {"endpoint":ENDPOINT+"?end=2000"},
    {"available_before":END},
    {"source_object":None},
])
def test_range_filename_and_availability_refuse_before_io(pilot, scope):
    with pytest.raises((PermissionError, ValueError)):
        acquire(pilot, **scope)
    pilot[3].assert_not_called()


@pytest.mark.parametrize("body", [
    b"Date,1 Yr\n01/01/2024,1.0\n",
    b"Date,1 Yr\n01/02/1990,1.0\n01/02/1990,1.0\n",
    b"Date,unexpected\n01/02/1990,1.0\n",
    b"Date,1 Yr\n01/02/1990,Inf\n",
])
def test_bad_object_is_never_promoted(pilot, body):
    store, signed, registration, mock = pilot
    mock.return_value = (200, ENDPOINT, body)
    with pytest.raises(ValueError):
        acquire(pilot, source_object=object_for(body).model_dump())
    with pytest.raises(ValueError, match="tile"):
        store.promote(signed(source_object=object_for(body).model_dump()), "test", registration)


def test_transport_rejects_redirect_and_does_not_follow(monkeypatch):
    import http.client

    connect = MagicMock()
    response = connect.return_value
    response.status = 302
    request = MagicMock()
    monkeypatch.setattr(http.client.HTTPSConnection, "request", request)
    monkeypatch.setattr(http.client.HTTPSConnection, "getresponse", connect)
    transport = TreasuryHTTPS("8.8.8.8", object_for(BODY))  # Fake connection only.
    with pytest.raises(ValueError, match="status"):
        transport(ENDPOINT, {}, max_bytes=1000, allow_redirects=False, retries=0)
    request.assert_called_once()
    assert request.call_args.args == ("GET", "/system/files/276/yield-curve-rates-1990-2000.csv")


def test_worker_refuses_missing_external_policy_before_initializing_transport(monkeypatch, tmp_path):
    from autotrader import acquisition_cli

    monkeypatch.setattr(acquisition_cli, "WORKER_CONFIG", tmp_path/"missing.json")
    monkeypatch.setattr("sys.argv", ["acquisition_cli", "run-treasury", "--plan", "plan.json"])
    monkeypatch.setattr(acquisition_cli, "TreasuryHTTPS", lambda *args: pytest.fail("Transport initialized"))
    with pytest.raises(FileNotFoundError, match="missing.json"):
        acquisition_cli.main()


@pytest.mark.parametrize("scenario", ["wrong_etag", "bad_length", "short_body", "hash_change", "chunked"])
def test_transport_refuses_unapproved_version_without_promotion(monkeypatch, scenario):
    import http.client

    artifact = object_for(BODY)
    etag = '"different"' if scenario == "wrong_etag" else artifact.etag
    size = artifact.size + 1 if scenario == "bad_length" else artifact.size
    body = BODY[:-1] if scenario == "short_body" else BODY
    if scenario == "hash_change":
        body = BODY.replace(b"7.81", b"7.82")
    headers = {"ETag":etag, "Content-Length":str(size)}
    if scenario == "chunked":
        headers["Transfer-Encoding"] = "chunked"
    response = MagicMock(status=200)
    response.getheader.side_effect = headers.get
    response.getheaders.return_value = list(headers.items())
    response.read.return_value = body
    request = MagicMock()
    monkeypatch.setattr(http.client.HTTPSConnection, "request", request)
    monkeypatch.setattr(http.client.HTTPSConnection, "getresponse", lambda *_: response)
    with pytest.raises(ValueError, match="approved object|version or encoding"):
        TreasuryHTTPS("8.8.8.8", artifact)(ENDPOINT, {}, max_bytes=1000, allow_redirects=False, retries=0)
    assert request.call_args.kwargs["headers"]["If-Match"] == artifact.etag
    if scenario in ("wrong_etag", "bad_length", "chunked"):
        response.read.assert_not_called()
    else:
        response.read.assert_called_once_with(artifact.size)


def test_even_valid_replacement_rows_cannot_be_promoted(pilot):
    _, _, _, mock = pilot
    mock.return_value = (200, ENDPOINT, BODY.replace(b"7.81", b"7.82"))
    with pytest.raises(ValueError, match="independently approved object"):
        acquire(pilot)


def test_pending_reservation_excludes_overlap(pilot):
    store, _, _, mock = pilot
    def nested(*args, **kwargs):
        with pytest.raises(PermissionError, match="in-flight"):
            acquire(pilot)
        return 200, ENDPOINT, BODY
    mock.side_effect = nested
    acquire(pilot)
    assert mock.call_count == 1
    with store.connect() as conn:
        assert conn.execute("SELECT count(*) FROM requests").fetchone()[0] == 1


# Regression: the 1990-2020 archive files use two-digit years (live failure 2026-12-15, treasury-par-1990-2023-b1).
def test_archive_two_digit_years_resolve_only_inside_the_window():
    from datetime import UTC, date, datetime
    from autotrader.treasury_archive import parse_date, validate_csv
    w = (datetime(1990, 1, 1, tzinfo=UTC), datetime(2001, 1, 1, tzinfo=UTC))
    assert parse_date("12/29/00", *w) == date(2000, 12, 29)
    assert parse_date("01/02/90", *w) == date(1990, 1, 2)
    assert parse_date("12/29/2000", *w) == date(2000, 12, 29) and parse_date("2000-12-29", *w) == date(2000, 12, 29)
    for bad in ("12/31/01", "06/15/89", "1/2/90", "12-29-00x"):
        with pytest.raises(ValueError):
            parse_date(bad, *w)
    with pytest.raises(ValueError):   # a window spanning both centuries for the same two digits is ambiguous
        parse_date("01/02/50", datetime(1940, 1, 1, tzinfo=UTC), datetime(2060, 1, 1, tzinfo=UTC))
    payload = b"Date,1 Mo,3 Mo\r\n12/29/00,,5.89\r\n01/02/90,,7.83\r\n"
    assert len(validate_csv(payload, *w, 10)) == 2
