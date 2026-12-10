"""Workstream H: calibration machinery (fast smoke with reduced replications)."""

import copy

import numpy as np
import pytest

from autotrader.stats import calibration as C
from autotrader.stats.protocol import PROTOCOL


@pytest.fixture
def small(monkeypatch):
    cal = copy.deepcopy(C.CAL)
    cal["replications"] = {k: 12 for k in cal["replications"]}
    monkeypatch.setattr(C, "CAL", cal)
    monkeypatch.setattr(C, "B_CAL", 49)


@pytest.mark.parametrize("case", ["iid_gaussian", "student_t5", "ar1_0.3", "ar1_-0.3", "garch_0.05_0.90",
                                  "regime_switch", "student_t3"])
def test_dgps_have_unit_variance_and_intended_dependence(case):
    x = C.dgp(case, 200_000, np.random.default_rng(1))
    assert np.var(x) == pytest.approx(1.0, rel=0.15 if case == "student_t3" else 0.05)
    if case.startswith("ar1_"):
        assert np.corrcoef(x[1:], x[:-1])[0, 1] == pytest.approx(float(case[4:]), abs=0.02)


def test_plan_uses_protocol_cases_and_is_deterministic():
    cells = C.plan()
    assert cells == C.plan()
    cases = {spec.get("case") for _, spec in cells}
    assert {"iid_gaussian", "student_t5", "ar1_0.3", "ar1_-0.3", "garch_0.05_0.90"} <= cases
    assert C.cell_seed("x") == C.cell_seed("x") != C.cell_seed("y")


def test_every_runner_executes_and_replays_identically(small):
    specs = [("size_power", {"method": m, "case": "ar1_0.3", "n": 252, "effect": 0.1, "role": "power"})
             for m in C.METHODS]
    specs += [("multiplicity", {"n": 120, "strategies": 4, "correlation": 0.5, "role": "required"}),
              ("dsr", {"n": 120, "strategies": 5, "case": "iid_gaussian", "role": "required"}),
              ("pbo", {"n": 200, "strategies": 4, "planted_sharpe_per_period": 0.0, "role": "required"}),
              ("adaptive", {"n": 120, "budget": 3, "role": "required"}),
              ("signal", {"n": 200, "case": "iid_gaussian", "role": "required"})]
    rows = [C._execute(item) for item in specs]
    again = [C._execute(item) for item in specs]
    strip = lambda r: {k: v for k, v in r.items() if k != "seconds"}  # noqa: E731
    assert [strip(r) for r in rows] == [strip(r) for r in again]
    judged = C.judge(rows)
    assert set(judged["authority"]) >= set(C.METHODS)


def test_judge_applies_predeclared_bounds():
    row = {"kind": "size_power", "role": "required", "method": "hac_mean_t", "case": "iid_gaussian", "n": 252,
           "effect": 0.0, "completed": 1000, "replications": 1000, "refused": 0, "rejection_rate": 0.072,
           "coverage": 0.95}
    assert C.judge([dict(row)])["authority"]["hac_mean_t"]["status"] == "calibration_failure_in_listed_cells"
    assert C.judge([dict(row, rejection_rate=0.07)])["authority"]["hac_mean_t"]["status"] == "calibrated"


def test_authority_requires_every_required_cell_at_that_size():
    rows = [dict(spec, kind=kind, verdict="pass") for kind, spec in C.plan()
            if kind == "size_power" and spec["method"] == "hac_mean_t"]
    victim = next(row for row in rows if row["n"] == 252 and row["role"] == "power")
    rows.remove(victim)
    assert 252 not in C.authority_status(rows)["passing_sample_sizes"]["hac_mean_t"]
    rows.append(dict(next(row for row in rows if row["n"] == 252 and row["role"] == "power")))
    assert 252 not in C.authority_status(rows)["passing_sample_sizes"]["hac_mean_t"]
    status = C.authority_status(rows)
    assert status["passing_sample_sizes"]["hac_mean_t"] == [504, 1000]
    assert status["passing_sample_sizes"]["hac_sharpe"] == []
    assert status["procedures"]["pbo"] == "calibration_failure"
    assert PROTOCOL["version"] == status["protocol_version"] == "1C.2"


def test_adaptive_search_is_judged_on_the_predeclared_budget(small):
    row = C._execute(("adaptive", {"n": 120, "budget": 5, "role": "required"}))
    assert row["false_discovery_budget_bonferroni"] <= row["false_discovery_cumulative_bonferroni"] \
        <= row["false_discovery_naive"]
    judged = dict(row, false_discovery_budget_bonferroni=0.0, false_discovery_cumulative_bonferroni=0.9)
    C.judge([judged])
    assert judged["verdict"] == "pass" and judged["criteria"]["withdrawn_cumulative_count_ok"] is False
