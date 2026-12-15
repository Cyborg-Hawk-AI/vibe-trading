import numpy as np
import pytest
from scipy import stats

from autotrader.stats.confirmation_1c3 import gaussian_mean_oracle, matrix, state_model


@pytest.mark.parametrize(("case", "phi"), [("iid", 0.), ("ar_pos", .3), ("ar_neg", -.3)])
def test_exact_gaussian_oracle(case, phi):
    n, d = 252, .1
    lags = np.arange(1, n)
    variance = 1 + 2 * ((1 - lags / n) @ phi**lags)
    assert gaussian_mean_oracle(case, n, d) == pytest.approx(stats.norm.sf(stats.norm.isf(.05) - d * np.sqrt(n / variance)))
    assert state_model(case)[-1] == pytest.approx(1 / (1 - phi**2))


def test_confirmation_grid_unique_and_separately_qualifies_nonzero_sharpe():
    cells = matrix()
    assert len({tuple(row.items()) for row in cells}) == len(cells) == 360
    assert any(row["estimand"] == "sharpe" and row["null"] > 0 for row in cells)


def test_checkpoint_resume_keeps_identical_raw_trials(tmp_path, monkeypatch):
    from autotrader.stats import confirmation_1c3 as C

    runs = []

    def fake_fit(x, estimand, null, *, seed):
        runs.append(seed)
        if len(runs) == 102:
            raise InterruptedError
        return {"p_value": .01 if seed % 2 else .8, "ci": (-1., 1.), "one_sided_lower": -.2}

    monkeypatch.setattr(C, "studentized_test", fake_fit)
    cell = dict(matrix()[0], replications=105)
    partial = tmp_path / "partial.json"
    control = tmp_path / "control.json"
    with pytest.raises(InterruptedError):
        C.run_cell(cell, 127, 0, partial, {"test": True})
    C.run_cell(cell, 127, 0, partial, {"test": True})
    C.run_cell(cell, 127, 0, control, {"test": True})
    assert partial.read_bytes() == control.read_bytes()
