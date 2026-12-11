import numpy as np
import pandas as pd
import pytest

from autotrader.data_sufficiency import coverage_diagnostic


def test_coverage_and_estimand_specific_dependence():
    index = pd.date_range("2024-01-01", periods=12, tz="UTC")
    marks = pd.Series(np.arange(12) ** 2, index=index)
    summary = coverage_diagnostic(index, marks, warmup=2, bandwidths=(0, 2))
    assert summary["usable_scored"] == 10 and summary["complete"]
    assert summary["sensitivity"]["mean"]["0"]["effective_n"] == pytest.approx(10)
    assert summary["sensitivity"]["mean"]["2"]["effective_n"] != summary["sensitivity"]["sharpe"]["2"]["effective_n"]
    incomplete = coverage_diagnostic(index, marks.drop(index[4]), warmup=2, bandwidths=(0,))
    assert incomplete["usable_scored"] == 9 and incomplete["sensitivity"] == {}
