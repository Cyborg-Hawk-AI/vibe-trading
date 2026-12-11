from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from autotrader.acquisition_policy import Acquisition, Scope, encoded
from autotrader.research_registration import register_plan
from autotrader.treasury_archive import ARCHIVES, FIELD, HOST, TreasuryHTTPS

ENDPOINT = next(iter(ARCHIVES))
START = "1990-01-01T00:00:00Z"
END = "2001-01-01T00:00:00Z"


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
                  window=scope, available_before=None, expires=(datetime.now(UTC)+timedelta(days=1)).isoformat(),
                  caller="test", purpose="historical_retrospective_diagnostic", license_sha256="a"*64,
                  registration_sha256=registration["sha256"], max_requests=1, max_rows=3000, max_bytes=500000,
                  min_request_interval_ms=1)
    mock = MagicMock(return_value=(200, ENDPOINT, b"Date,1 Yr,10 Yr\n01/02/1990,7.81,7.94\n"))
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
        acquire(pilot)
    with pytest.raises(ValueError, match="tile"):
        store.promote(signed(), "test", registration)


def test_transport_rejects_redirect_and_does_not_follow(monkeypatch):
    import http.client

    connect = MagicMock()
    response = connect.return_value
    response.status = 302
    request = MagicMock()
    monkeypatch.setattr(http.client.HTTPSConnection, "request", request)
    monkeypatch.setattr(http.client.HTTPSConnection, "getresponse", connect)
    transport = TreasuryHTTPS("8.8.8.8")  # Fake connection only.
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


@pytest.mark.parametrize("length, read_result", [("1001", b""), ("100", b"abc"), (None, b"a"*1000)])
def test_transport_refuses_oversize_or_partial_object(monkeypatch, length, read_result):
    import http.client

    response = MagicMock(status=200)
    response.getheader.side_effect = lambda name, default=None: length if name == "Content-Length" else default
    response.read.return_value = read_result
    monkeypatch.setattr(http.client.HTTPSConnection, "request", MagicMock())
    monkeypatch.setattr(http.client.HTTPSConnection, "getresponse", lambda *_: response)
    with pytest.raises(ValueError, match="byte cap|Incomplete"):
        TreasuryHTTPS("8.8.8.8")(ENDPOINT, {}, max_bytes=1000, allow_redirects=False, retries=0)
    if length == "1001":
        response.read.assert_not_called()
    else:
        response.read.assert_called_once_with(1000)
