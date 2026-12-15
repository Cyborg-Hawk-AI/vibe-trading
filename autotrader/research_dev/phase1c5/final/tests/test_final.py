"""Phase 1C.5 locked runner: matrix, determinism, assessor and authorization chain (throwaway keys and repo only)."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from autotrader.research_dev.phase1c4.final.authorization import AuthorizationError
from autotrader.research_dev.phase1c5.final import assess, authorization as auth, design, sign, worker


def test_matrix():
    assert design.counts() == {"C5-A": 16, "C5-B1": 10, "C5-B2": 36, "C5-C": 24}
    assert design.total_replications() == 43_800_000
    assert [c["index"] for c in design.cells()] == list(range(86))
    assert design.PROPOSED_BUDGET["usd"] == 0


@pytest.mark.parametrize("i", [0, 26, 62])
def test_block_is_deterministic_and_seed_dependent(i):
    c = dict(design.cells()[i], block_size=10)
    a, b, other = worker.run_block(c, 3, 7), worker.run_block(c, 3, 7), worker.run_block(c, 4, 7)
    for r in (a, b, other):
        r.pop("cpu")
    assert a == b and a != other


def _blocks(tmp, cell, stats):
    d = tmp / "blocks" / f"{cell['index']:03}"
    d.mkdir(parents=True)
    for b in range(cell["blocks"]):
        (d / f"{b:03}.json").write_text(json.dumps({"stats": stats(b)}))


def test_assessor_c5a_pass_and_fail(tmp_path):
    cells = [c for c in design.cells() if c["claim"] == "C5-A"][:1]
    N = cells[0]["block_size"]

    def good(b):
        e = {"reject": int(.05 * N), "cover2": int(.95 * N), "cover1": int(.95 * N), "refused": 0}
        return {"N": N, "effects": {"0.0": e, "0.1": dict(e, reject=N // 2)}}
    _blocks(tmp_path, cells[0], good)
    assert all(r["pass"] for r in assess.assess_a(cells, tmp_path))
    bad = tmp_path / "bad"
    _blocks(bad, cells[0], lambda b: {"N": N, "effects": {"0.0": dict(good(b)["effects"]["0.0"], reject=int(.07 * N))}})
    assert not all(r["pass"] for r in assess.assess_a(cells, bad))


def test_assessor_refuses_missing_block(tmp_path):
    c = design.cells()[0]
    (tmp_path / "blocks" / "000").mkdir(parents=True)
    with pytest.raises(ValueError, match="incomplete"):
        assess.load_blocks(tmp_path, c)


def _git(root, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=root,
                          check=True, capture_output=True, text=True).stdout.strip()


def _key(tmp, name):
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(tmp / name)], check=True)
    return tmp / name


@pytest.fixture
def chain(tmp_path):
    root = tmp_path / "repo"
    for rel in auth.IMPLEMENTATION_FILES:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(auth.ROOT / rel, root / rel)
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "impl")
    A = root / "autotrader/research_dev/phase1c5/final/authorization"
    ok, rk = _key(tmp_path, "owner"), _key(tmp_path, "reviewer")
    seed = tmp_path / "seed.json"
    run = lambda *a: sign.main(["--auth-dir", str(A), *a], root=root)  # noqa: E731
    run("owner-designate", "--key", str(ok), "--owner-principal", "owner@test", "--reviewer-principal",
        "reviewer@test", "--reviewer-name", "R", "--reviewer-pubkey", f"{rk}.pub")
    run("reviewer-approve", "--key", str(rk), "--principal", "reviewer@test", "--i-attest")
    run("reviewer-commit", "--key", str(rk), "--seed-file", str(seed))
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "pre-lock")
    auth.write_lock(A, root)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "lock")
    lock = _git(root, "rev-parse", "HEAD")
    run("reviewer-reveal", "--key", str(rk), "--seed-file", str(seed), "--lock-commit", lock)
    run("owner-budget", "--key", str(ok), "--lock-commit", lock)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "reveal and budget")
    return {"root": root, "A": A, "seed": json.loads(seed.read_text())["seed"], "ok": ok, "rk": rk, "lock": lock}


def test_chain_verifies(chain):
    f = auth.verify_all(chain["A"], chain["root"], check_runtime=False)
    assert f["seed"] == chain["seed"] and f["budget"] == design.PROPOSED_BUDGET


def test_chain_rejects_code_change_after_lock(chain):
    p = chain["root"] / "autotrader/research_dev/phase1c5/alpha.py"
    p.write_text(p.read_text() + "\n# tuned\n")
    _git(chain["root"], "commit", "-qam", "tune")
    with pytest.raises(AuthorizationError):
        auth.verify_all(chain["A"], chain["root"], check_runtime=False)


def test_chain_rejects_budget_signed_by_reviewer(chain):
    A = chain["A"]
    (A / "budget_authorization.json.sig").unlink()
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(chain["rk"]), "-n", auth.NAMESPACE,
                    str(A / "budget_authorization.json")], check=True)
    _git(chain["root"], "add", "-A")
    _git(chain["root"], "commit", "-qm", "resign")
    with pytest.raises(AuthorizationError, match="budget"):
        auth.verify_all(A, chain["root"], check_runtime=False)


def test_1c4_signature_does_not_verify_in_1c5_namespace(chain):
    A = chain["A"]
    (A / "approval.json.sig").unlink()
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(chain["rk"]), "-n", "vibe-trading-1c4",
                    str(A / "approval.json")], check=True)
    with pytest.raises(AuthorizationError, match="approval"):
        auth.verify_pre_lock(A, chain["root"])


def test_signing_refuses_equal_keys(tmp_path):
    k = _key(tmp_path, "same")
    with pytest.raises(SystemExit, match="equals"):
        sign.main(["--auth-dir", str(tmp_path / "a"), "owner-designate", "--key", str(k), "--owner-principal", "o",
                   "--reviewer-principal", "r", "--reviewer-name", "R", "--reviewer-pubkey", f"{k}.pub"])


def test_repository_has_no_authorization_yet():
    assert not auth.AUTH.exists()
