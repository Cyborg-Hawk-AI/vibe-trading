"""Workstream D: multiple-testing corrections and journal-backed search accounting."""

import numpy as np
import pytest

from autotrader.registry import Registry
from autotrader.simulator import SimulationResult
from autotrader.stats import multiplicity as M
from autotrader.stats.returns import StatisticalRefusal
from autotrader.tests.managed_fixture import bind, managed_metadata

P = np.array([0.01, 0.04, 0.03, 0.005])


def test_bonferroni_and_holm_hand_computed():
    assert M.bonferroni(P).tolist() == pytest.approx([0.04, 0.16, 0.12, 0.02])
    # sorted: .005*4=.02, .01*3=.03, .03*2=.06, .04*1=.04 -> monotone .02,.03,.06,.06
    assert M.holm(P).tolist() == pytest.approx([0.03, 0.06, 0.06, 0.02])


def test_bh_requires_dependence_justification_and_by_is_more_conservative():
    with pytest.raises(StatisticalRefusal):
        M.benjamini_hochberg(P, dependence="unknown")
    bh = M.benjamini_hochberg(P, dependence="prds")
    # sorted .005*4/1=.02, .01*4/2=.02, .03*4/3=.04, .04*4/4=.04
    assert bh.tolist() == pytest.approx([0.02, 0.04, 0.04, 0.02])
    assert (M.benjamini_yekutieli(P) >= bh).all()


def test_effective_trials_bounds():
    assert M.effective_trials(np.eye(5))["li_ji_2005"] == pytest.approx(5)
    assert M.effective_trials(np.ones((5, 5)))["li_ji_2005"] == pytest.approx(1)
    assert M.effective_trials(np.ones((5, 5)))["nyholt_2004"] == pytest.approx(1)


def test_romano_wolf_rejects_planted_and_respects_correlation():
    rng = np.random.default_rng(1)
    common = rng.normal(0, 0.01, (1000, 1))
    x = 0.9 * common + 0.1 * rng.normal(0, 0.01, (1000, 6))
    x[:, 0] += 0.003
    out = M.romano_wolf(x, resamples=499, seed=2, block=2.0)
    assert out["adjusted_p"][0] < 0.05
    assert (out["adjusted_p"][1:] > 0.05).all()
    assert (np.diff(out["adjusted_p"][np.argsort(-out["statistic"])]) >= 0).all()


def _run(registry, family, origins, generation_count=2):
    exp = registry.start_experiment("equities", "train", managed_metadata(research_family=family))
    for generation in range(generation_count):
        proposals = [({"g": generation, "i": i, "e": exp}, origin, None, "1D") for i, origin in enumerate(origins)]
        attempts = registry.journal.prepare_generation(exp, generation, proposals, len(proposals))
        for i, attempt in enumerate(attempts):
            registry.journal.dispatch(attempt)
            registry.journal.submitted(attempt)
            genome = {"g": generation, "i": i, "e": exp}
            ok = i != 1
            result = SimulationResult(genome, f"{exp}-{generation}-{i}", "equities", ok, error="" if ok else "x")
            registry.record_attempt_result(attempt, bind(result.to_dict()))
    return exp


def test_search_history_accumulates_across_runs_and_never_resets(tmp_path):
    registry = Registry(tmp_path / "family.db")
    family = M.family_declaration("momentum-v1", search_budget=10, selection_protocol="max-HAC-t",
                                  hypothesis_scope="daily equities momentum")
    with pytest.raises(StatisticalRefusal, match="never declared"):
        M.search_history(registry, "momentum-v1")
    _run(registry, family, ["seed", "llm", "mutation"])
    first = M.search_history(registry, "momentum-v1")
    _run(registry, family, ["seed", "llm_proposal", "elite"])
    second = M.search_history(registry, "momentum-v1")
    assert first["recorded_attempts"] == 6 and second["recorded_attempts"] == 12
    assert second["unique_hypotheses"] == 12 and second["budget_exhausted"] is True
    assert second["failed"] == 4 and second["successful"] == 8 and second["completed_evaluations"] == 12
    assert second["llm_proposals"] == 4 and second["adaptive"] is True and second["generations"] == 4
    assert second["sha256"] != first["sha256"]
    changed = dict(family, search_budget=99)
    _run(registry, changed, ["seed"], generation_count=1)
    with pytest.raises(StatisticalRefusal, match="declaration changed"):
        M.search_history(registry, "momentum-v1")
    registry.close()


def test_multiplicity_refuses_invalid_probabilities():
    from autotrader.stats.multiplicity import benjamini_yekutieli, bonferroni, holm

    for adjust in (benjamini_yekutieli, bonferroni, holm):
        for bad in (-.1, np.nan, 1.1):
            with pytest.raises(ValueError, match="probabilities"):
                adjust([.02, bad])
