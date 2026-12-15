import math

import numpy as np
import pytest

from autotrader.research_dev.inference_calibration import core, design, run
from autotrader.research_dev.phase1c5 import alpha as dev


def test_influence_matches_development_alpha_and_ewc():
    g = np.random.default_rng(1)
    y, f = core.sample("iid", 252, 3, g)
    est, u, se = core.alpha_influence(y, f)
    ref = dev.batch_alpha(y, f[:, :, None])
    assert np.allclose(est, ref["EWC_T"][0]) and np.allclose(se, ref["OLS_IID"][1])
    res, _ = core.estimators(est, u, se, g, 19)
    assert np.allclose(res["EWC_T"][1], ref["EWC_T"][1])


def test_prewhitened_hac_recovers_ar1_long_run_variance():
    g = np.random.default_rng(2)
    rho, n = .6, 4000
    u = core._ar(g, rho, 200, n)
    u = u - u.mean(1, keepdims=True)
    res, r = core.estimators(u.mean(1), u, np.ones(200), g, 9)
    true = (1 + rho) / (1 - rho)
    assert abs(np.median(res["PW_NW"][1] ** 2 * n) / true - 1) < .1
    assert abs(np.median(r) - rho) < .02


def test_known_dgp_properties():
    g = np.random.default_rng(3)
    y, f = core.sample("stale30", 500, 50, g)
    assert .2 < (y == 0).mean() < .4
    y, f = core.sample("overlap5", 500, 50, g)
    e = y - f
    ac = core.rho1(core.autocov(e - e.mean(1, keepdims=True)))
    assert abs(np.median(ac) - .8) < .05                     # MA(4) with equal weights: rho1 = 4/5


def test_verdicts():
    w = design.WINDOWS
    assert core.verdict(200, 3800, 4000, 0, 4000, w) == "calibrated"
    assert core.verdict(400, 3500, 4000, 0, 4000, w) == "invalid"
    assert core.verdict(60, 3960, 4000, 0, 4000, w) == "conservative"
    assert core.verdict(10, 100, 200, 3800, 4000, w) == "refused_majority"


def test_cell_is_deterministic_and_iid_is_calibrated(monkeypatch):
    monkeypatch.setattr(run, "CHUNK", 250)
    c = {"index": 0, "dgp": "iid", "n": 252}
    a, b = run.run_cell(c, reps=500, boot=49), run.run_cell(c, reps=500, boot=49)
    a.pop("cpu_seconds"), b.pop("cpu_seconds")
    assert a == b
    ewc = a["estimators"]["EWC_T"]
    assert .02 < ewc["size_rate"] < .09 and ewc["refused"] == 0
    assert a["estimators"]["EWC_T|rho<=.5"]["refused"] < 25
    assert math.isclose(a["delta"], 2.5 * a["alpha_hat_mc_sd"])


def test_design_cells_and_digest_are_stable():
    assert len(design.cells()) == len(design.DGPS) * len(design.NS)
    assert design.digest() == design.digest()
    with pytest.raises(ValueError):
        core.sample("nope", 10, 1, np.random.default_rng(0))
