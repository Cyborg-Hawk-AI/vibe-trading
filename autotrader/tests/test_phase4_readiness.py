"""Phase 4 readiness core: mocked execution only. No network, no venue."""
import numpy as np
import pytest

from autotrader.phase4_readiness import core as P


def _setup(tmp_path, gate=None):
    gate = gate or P.ActivationGate("a" * 64, "b" * 64, "c" * 64)
    risk = P.RiskEngine(P.Limits(10_000, 3_000, 500, 60, 50), tmp_path / "KILL")
    led = P.OrderLedger(tmp_path / "ledger.jsonl")
    return P.Executor(gate, risk, led, P.MockBroker()), led


def test_unactivated_gate_refuses_everything(tmp_path):
    ex, _ = _setup(tmp_path, P.ActivationGate())
    with pytest.raises(P.Refused, match="not activated"):
        ex.place("c1", "SPY", "buy", 1, 100, 0, 1)
    with pytest.raises(P.Refused):
        P.ActivationGate("a", "b", "c", mode="live").check()


def test_idempotency_duplicate_fills_and_restart_recovery(tmp_path):
    ex, led = _setup(tmp_path)
    assert ex.place("c1", "SPY", "buy", 10, 100, 0, 1) == "ACKED"
    assert ex.place("c1", "SPY", "buy", 10, 100, 0, 1) == "ACKED"           # retried intent: no second order
    assert len(ex.broker.orders) == 1
    assert led.fill("c1", "f1", 4) and not led.fill("c1", "f1", 4)            # duplicate fill message ignored
    led.fill("c1", "f2", 6)
    assert led.orders["c1"]["state"] == "FILLED"
    with pytest.raises(P.Refused):
        led.fill("c1", "f3", 1)
    again = P.OrderLedger(tmp_path / "ledger.jsonl")                            # restart rebuilds identical state
    assert again.orders == led.orders and again.fills == {"SPY": 10.0}


def test_tampered_ledger_refuses(tmp_path):
    ex, led = _setup(tmp_path)
    ex.place("c1", "SPY", "buy", 1, 100, 0, 1)
    p = tmp_path / "ledger.jsonl"
    p.write_text(p.read_text().replace('"qty": 1', '"qty": 9'))
    with pytest.raises(P.Refused, match="chain broken"):
        P.OrderLedger(p)


def test_lost_ack_goes_unknown_then_recovers_without_duplicate(tmp_path):
    ex, led = _setup(tmp_path)
    ex.broker.drop_ack = True
    assert ex.place("c2", "QQQ", "buy", 1, 100, 0, 1) == "UNKNOWN"
    ex.broker.drop_ack = False
    ex.recover()
    assert led.orders["c2"]["state"] == "ACKED" and len(ex.broker.orders) == 1
    ex.broker.connected = False
    assert ex.place("c3", "QQQ", "buy", 1, 100, 0, 1) == "UNKNOWN"
    ex.recover()
    assert led.orders["c3"]["state"] == "REJECTED"                              # venue never saw it


@pytest.mark.parametrize("kw,msg", [({"data_ts": -100}, "stale"), ({"qty": 40}, "exposure"), ({"side": "sell"}, "short")])
def test_risk_refusals(tmp_path, kw, msg):
    ex, _ = _setup(tmp_path)
    args = {"cid": "x", "symbol": "SPY", "side": "buy", "qty": 1, "price": 100, "data_ts": 0, "now": 1, **kw}
    with pytest.raises(P.Refused, match=msg):
        ex.place(**args)


def test_kill_switch_and_daily_loss(tmp_path):
    ex, _ = _setup(tmp_path)
    (tmp_path / "KILL").touch()
    with pytest.raises(P.Refused, match="kill"):
        ex.place("k", "SPY", "buy", 1, 100, 0, 1)
    (tmp_path / "KILL").unlink()
    ex.risk.realised_pnl_today = -600
    with pytest.raises(P.Refused, match="daily loss"):
        ex.place("k", "SPY", "buy", 1, 100, 0, 1)


def test_reconciliation_detects_breaks(tmp_path):
    ex, led = _setup(tmp_path)
    ex.place("c1", "SPY", "buy", 5, 100, 0, 1)
    led.fill("c1", "f1", 5)
    ex.broker.fill("c1", 5)
    assert P.reconcile(led, ex.broker)["ok"]
    ex.broker.positions["SPY"] += 1
    assert P.reconcile(led, ex.broker)["breaks"] == {"SPY": (5.0, 6.0)}


def test_decay_monitor_alarms_on_shift_only():
    g = np.random.default_rng(0)
    ok = g.normal(.001, .01, 500)
    assert P.decay_monitor(ok, .001, .01)["alarm_index"] is None
    bad = np.r_[ok[:200], g.normal(-.009, .01, 300)]
    a = P.decay_monitor(bad, .001, .01)["alarm_index"]
    assert a is not None and 200 <= a < 260
