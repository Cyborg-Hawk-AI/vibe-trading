import json

import pytest

from autotrader.phase3 import alpha_registry as A


def test_chain_statuses_and_public_view(tmp_path):
    p = tmp_path / "r.jsonl"
    A.append(p, {"candidate_id": "X", "family": "F", "status": "UNTESTED"})
    A.append(p, {"candidate_id": "X", "family": "F", "status": "EXPLORATORY_REJECTED",
                 "reasons": ["C2: net Sharpe 0.1 < 0.5"], "metrics": {"sharpe": 0.1}})
    assert A.current(p)["X"]["status"] == "EXPLORATORY_REJECTED"
    pub = A.public_view(p)
    assert pub == [{**{k: None for k in A.PUBLIC if k != "reasons_public"}, "candidate_id": "X", "family": "F",
                    "status": "EXPLORATORY_REJECTED", "reasons_public": ["C2"]}]
    assert "metrics" not in json.dumps(pub)


def test_tamper_and_unearned_status_refused(tmp_path):
    p = tmp_path / "r.jsonl"
    A.append(p, {"candidate_id": "X", "family": "F", "status": "UNTESTED"})
    with pytest.raises(ValueError, match="requires"):
        A.append(p, {"candidate_id": "X", "family": "F", "status": "INDEPENDENTLY_VALIDATED"})
    with pytest.raises(ValueError, match="unknown"):
        A.append(p, {"candidate_id": "X", "family": "F", "status": "VALIDATED"})
    p.write_text(p.read_text().replace("UNTESTED", "EXPLORATORY_PROMISING"))
    with pytest.raises(ValueError, match="chain broken"):
        A.read(p)
