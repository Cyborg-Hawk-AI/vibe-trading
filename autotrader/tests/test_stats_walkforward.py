"""Workstream F: purging, embargo, refitting, nested selection and leakage probes."""

import numpy as np
import pytest

from autotrader.stats import walkforward as W
from autotrader.stats.inference import hac_mean_test
from autotrader.stats.returns import StatisticalRefusal


def world(beta, seed, n=1500):
    rng = np.random.default_rng(seed)
    s = np.zeros(n)
    for t in range(1, n):
        s[t] = 0.5 * s[t - 1] + rng.normal()
    r = np.r_[0.0, beta * s[:-1]] + rng.normal(0, 0.01, n)   # r[t+1] depends on s[t]
    x = np.column_stack([s, np.r_[0.0, r[:-1]]])            # both known at the close of t
    return x, r


@pytest.mark.parametrize("scheme, size", [("expanding", None), ("rolling", 400)])
def test_splits_are_chronological_purged_and_embargoed(scheme, size):
    splits = W.chronological_splits(1500, test_size=200, min_train=500, horizon=5, embargo=3, scheme=scheme,
                                    train_size=size)
    for split in splits:
        rows = split.train_rows(5)
        assert rows.max() + 5 < split.test[0] - 3
        assert split.purged == (split.train[1] - split.train[0]) - len(rows) == 8
        if scheme == "rolling":
            assert split.train[1] - split.train[0] == 400
    assert all(a.test[1] == b.test[0] for a, b in zip(splits, splits[1:]))
    with pytest.raises(StatisticalRefusal):
        W.chronological_splits(100, test_size=200, min_train=50)


def test_walk_forward_refits_and_detects_planted_signal_only():
    for beta, expect in ((0.004, True), (0.0, False)):
        x, r = world(beta, 1)
        splits = W.chronological_splits(len(r), test_size=200, min_train=500, horizon=1, embargo=2)
        out = W.walk_forward(x, r, splits, lambda _: W.StandardizedRidge(1.0), cost=0.0001)
        assert out["method"] == "walk_forward_refit" and out["refits"] == len(splits) == 4
        assert len({f["model_sha256"] for f in out["folds"]}) == len(splits)   # genuinely refit
        assert (hac_mean_test(out["returns"])["p_value"] < 0.05) is expect


def test_nested_selection_uses_training_rows_only_and_no_future_leaks():
    x, r = world(0.004, 2)
    splits = W.chronological_splits(len(r), test_size=200, min_train=500, horizon=2, embargo=2)

    def run(xx, rr):
        return W.walk_forward(xx, rr, splits, lambda p: W.StandardizedRidge(p), params=[0.1, 10.0, 1000.0],
                              horizon=2, cost=0.0001)

    out = run(x, r)
    assert all(f["param"] in (0.1, 10.0, 1000.0) and f["inner_scores"] for f in out["folds"])
    assert W.future_perturbation_check(run, x, r, cut=splits[1].test[1])


def test_leakage_probe_flags_a_pipeline_that_fits_on_all_rows():
    x, r = world(0.004, 3)
    splits = W.chronological_splits(len(r), test_size=200, min_train=500, horizon=1, embargo=1)

    class GlobalScaler(W.StandardizedRidge):  # deliberately leaky: scaling uses every row
        def fit(self, xs, y):
            super().fit(xs, y)
            self.mean_, self.scale_ = FULL.mean(axis=0), FULL.std(axis=0)
            return self

    def leaky(xx, rr):
        global FULL
        FULL = xx
        return W.walk_forward(xx, rr, splits, lambda _: GlobalScaler(1.0), horizon=1)

    def clean(xx, rr):
        return W.walk_forward(xx, rr, splits, lambda _: W.StandardizedRidge(1.0), horizon=1)

    cut = splits[1].test[1]
    assert W.future_perturbation_check(clean, x, r, cut) is True
    assert W.future_perturbation_check(leaky, x, r, cut) is False


def test_test_window_data_cannot_change_the_fitted_model():
    x, r = world(0.004, 4)
    splits = W.chronological_splits(len(r), test_size=200, min_train=500)
    base = W.walk_forward(x, r, splits, lambda _: W.StandardizedRidge(1.0))
    x2 = x.copy()
    lo, hi = splits[0].test
    x2[lo:hi] *= 50
    altered = W.walk_forward(x2, r, splits, lambda _: W.StandardizedRidge(1.0))
    assert altered["folds"][0]["model_sha256"] == base["folds"][0]["model_sha256"]
    assert base["splits_sha256"] == altered["splits_sha256"]


def test_negative_index_cannot_supply_future_rows():
    from autotrader.stats.walkforward import Split

    with pytest.raises(ValueError, match="chronological split"):
        W.walk_forward(np.arange(80.)[:, None], np.arange(80.) / 10_000,
                     [Split(0, (-5, -2), (20, 30), 0, 0)], lambda _: W.StandardizedRidge())


def test_raw_prefix_pipeline_is_invariant_with_costs_and_clock():
    _, r = world(.01, 8, n=180)
    day = np.arange(180).astype("timedelta64[D]") + np.datetime64("2024-01-01")
    clock = np.column_stack((day + np.timedelta64(20, "h"), day + np.timedelta64(8, "h"),
                             day + np.timedelta64(16, "h")))
    splits = W.chronological_splits(180, min_train=60, test_size=30, horizon=2, embargo=2)

    def run(raw):
        features = np.column_stack((raw, np.r_[0., raw[:-1]]))
        return W.walk_forward(features, raw, splits, W.StandardizedRidge, params=[.1, 2.],
                              horizon=2, cost=.001, clock=clock)

    altered = r.copy()
    altered[91:] = .025
    base, changed = run(r), run(altered)
    assert base["folds"][0] == changed["folds"][0]
    np.testing.assert_array_equal(base["equity"][:30], changed["equity"][:30])
