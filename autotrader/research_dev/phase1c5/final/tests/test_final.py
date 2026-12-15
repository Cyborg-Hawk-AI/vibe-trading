"""Phase 1C.5 locked runner: matrix, determinism, assessor and authorization chain (throwaway keys and repo only)."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from autotrader.research_dev.phase1c4.final.authorization import AuthorizationError
from autotrader.research_dev.phase1c5.final import assess, authorization as auth, design, evidence, sign, worker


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


def test_assessor_c5a_pass_and_fail():
    cells = [c for c in design.cells() if c["claim"] == "C5-A"][:1]
    N = cells[0]["block_size"]
    e = {"reject": int(.05 * N), "cover2": int(.95 * N), "cover1": int(.95 * N), "refused": 0}
    blocks = {cells[0]["index"]: {b: {"N": N, "effects": {"0.0": dict(e)}}
                                 for b in range(cells[0]["blocks"])}}
    assert all(r["pass"] for r in assess.assess_a(cells, blocks))
    for block in blocks[cells[0]["index"]].values():
        block["effects"]["0.0"]["reject"] = int(.07 * N)
    assert not all(r["pass"] for r in assess.assess_a(cells, blocks))


@pytest.mark.parametrize("change", [
    "none", "incomplete", "seed", "context", "cell", "duplicate", "fabricated",
    "stats", "nonfinite", "orphan", "budget", "ledger",
])
def test_checkpoint_resume_evidence(tmp_path, change):
    c = dict(design.cells()[26], block_size=10, blocks=2)
    ctx = {"mode": "confirmation", "budget": design.PROPOSED_BUDGET}
    rec = {"inputs": evidence.inputs(c, 0, 7, ctx), "stats": {"N": 10, "cpu": 0.1,
           "fdr": {"BH_D2": .02, "BY_D2": .01}}}
    name = evidence.relative(c, 0)
    path = tmp_path / name
    path.parent.mkdir(parents=True)
    ledger = {"context": ctx, "blocks": {name: evidence.digest(rec)}, "status": "interrupted",
              "sessions": [{"cpu_seconds": 1, "peak_pss_mib": 10, "blocks": 1}]}
    seed = 7
    if change == "seed":
        seed = 8
    if change == "context":
        ledger["context"] = {"mode": "rehearsal"}
    if change == "cell":
        rec["inputs"]["cell"] = dict(c, index=75)
    if change == "stats":
        rec["stats"]["fdr"]["BH_D2"] = 2
    if change == "nonfinite":
        rec["stats"]["cpu"] = float("nan")
    if change == "fabricated":
        ledger["status"] = "complete"
    if change == "budget":
        ledger["sessions"][0]["cpu_seconds"] = 10000
    if change == "ledger":
        ledger["sessions"][0]["blocks"] = 0
    path.write_text(json.dumps(rec))
    if change in ("cell", "stats"):
        ledger["blocks"][name] = evidence.digest(rec)
    if change in ("duplicate", "orphan"):
        second = evidence.relative(c, 1)
        (tmp_path / second).write_text(json.dumps(rec))
        if change == "duplicate":
            ledger["blocks"][second] = evidence.digest(rec)
            ledger["sessions"][0]["blocks"] = 2
    if change == "none":
        assert evidence.validate(tmp_path, ledger, [c], seed, ctx) == {c["index"]: {0: rec["stats"]}}
    else:
        with pytest.raises(ValueError):
            evidence.validate(tmp_path, ledger, [c], seed, ctx, complete=change == "incomplete")


def test_resume_requires_existing_reviewer_signature(tmp_path):
    (tmp_path / "ledger.json").write_text("{}")
    with pytest.raises(AuthorizationError):
        evidence.authenticated_ledger(tmp_path, {"reviewer": "reviewer"}, "0" * 64)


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
    run("owner-budget", "--key", str(ok), "--lock-commit", lock, "--output", str(root / "run"))
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "reveal and budget")
    return {"root": root, "A": A, "seed": json.loads(seed.read_text())["seed"], "ok": ok, "rk": rk, "lock": lock}


def test_chain_verifies(chain):
    f = auth.verify_all(chain["A"], chain["root"], check_runtime=False)
    assert f["seed"] == chain["seed"] and f["budget"] == design.PROPOSED_BUDGET
    assert f["output_sha256"] == auth.output_digest(chain["root"] / "run")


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


def test_interrupted_runner_accepts_only_completed_blocks_on_resume(tmp_path, monkeypatch):
    from concurrent.futures import Future

    from autotrader.research_dev.phase1c5.final import runner

    c = dict(design.cells()[26], block_size=10, blocks=2)
    budget = dict(design.PROPOSED_BUDGET, workers=1)
    ctx = {"mode": "confirmation", "budget": budget}
    good_stats = {"N": 10, "cpu": 0.1, "fdr": {"BH_D2": .02, "BY_D2": .01}}
    requested = []

    class FakePool:
        def __init__(self, *args, **kwargs):
            pass

        def submit(self, fn, cell, block, master):
            requested.append(block)
            future = Future()
            if requested == [0, 1]:
                future.set_exception(KeyboardInterrupt())
            else:
                future.set_result(good_stats)
            return future

        def shutdown(self, **kwargs):
            pass

    for var in runner.THREAD_ENV:
        monkeypatch.setenv(var, "1")
    monkeypatch.setattr(runner, "ProcessPoolExecutor", FakePool)
    monkeypatch.setattr(runner, "proc_pss_bytes", lambda _: 1)
    ledger = {"context": ctx, "blocks": {}, "status": "running", "sessions": []}
    result = runner._execute([c], 7, tmp_path, ctx, budget, ledger)
    assert result["status"] == "interrupted"
    saved = evidence.read(tmp_path / "ledger.json")
    assert list(evidence.validate(tmp_path, saved, [c], 7, ctx)[c["index"]]) == [0]
    result = runner._execute([c], 7, tmp_path, ctx, budget, saved)
    assert requested == [0, 1, 1]
    assert result["status"] == "complete"
    assert len(evidence.validate(tmp_path, saved, [c], 7, ctx, complete=True)[c["index"]]) == 2



def test_checkpoint_digest_mismatch_refused_before_signature_verification(tmp_path):
    (tmp_path / "ledger.json").write_text("{}")
    (tmp_path / "ledger.json.sig").write_text("invalid detached input")
    with pytest.raises(AuthorizationError, match="independently retained digest"):
        evidence.authenticated_ledger(tmp_path, {"reviewer": "reviewer"}, "0" * 64)


def test_runner_refuses_unapproved_output(tmp_path, monkeypatch):
    from autotrader.research_dev.phase1c5.final import runner

    monkeypatch.setattr(auth, "verify_all", lambda: {"output_sha256": auth.output_digest(tmp_path / "other")})
    out = tmp_path / "run"
    with pytest.raises(AuthorizationError, match="Output directory"):
        runner.main(["run", str(out)])
    assert not out.exists()
