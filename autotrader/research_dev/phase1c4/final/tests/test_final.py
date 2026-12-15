"""Targeted readiness tests for the Phase 1C.4 confirmation package (reconstruction)."""

import datetime as dt
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest


from autotrader.research_dev.phase1c4 import methods
from autotrader.research_dev.phase1c4.evidence import independent_assess
from autotrader.research_dev.phase1c4 import dgp as dev_dgp
from autotrader.research_dev.phase1c4.final import assess, authorization as auth, design, ewc, generator, kernel, runner, worker
from autotrader.stats.confirmation_1c3 import LINEAR, assess as frozen_assess, matrix, sample, state_model


# ---------------------------------------------------------------- method
def test_degrees_of_freedom_exact():
    assert [ewc.degrees_of_freedom(n) for n in (252, 504, 1000)] == [15, 25, 40]
    for n in range(50, 3000):
        nu = ewc.degrees_of_freedom(n)
        assert 1000 * nu**3 <= 64 * n * n < 1000 * (nu + 1)**3
        assert nu == methods.RULES["ewc_llsw"](n)


@pytest.mark.parametrize("estimand", ["mean", "sharpe"])
@pytest.mark.parametrize("n", [252, 504, 1000])
def test_d2_matches_development(estimand, n):
    rng = np.random.default_rng(n)
    x = generator.draw("arma_pos", n, 60, rng) + .07
    null, truth = .02, .07
    flags = ewc.trial_flags(x, estimand, null, truth)
    for r in range(len(x)):
        row = methods.evaluate(x[r], estimand, [0.0], {}, include={"D2"})["D2"]
        o = methods.outcomes(row, truth, null)
        expected = 8 if o["refused"][0] else int(o["reject"][0]) | int(o["cover2"][0]) << 1 | int(o["cover1"][0]) << 2
        assert flags[r] == expected
        est, se, *_ = ewc.inference(x[r:r + 1], estimand)
        assert est[0] == row[0, 0] and se[0] == row[0, 1]


def test_refusals():
    x = np.ones((2, 252))
    x[1, 3] = np.nan
    assert (ewc.trial_flags(x, "sharpe", 0., 0.) == 8).all()
    assert (ewc.trial_flags(x[:1], "mean", 0., 0.) == 8).all()  # se = 0
    with pytest.raises(ValueError):
        ewc.inference(np.zeros((1, 300)), "mean")


# ---------------------------------------------------------------- generator equivalence
@pytest.mark.parametrize("case", [c for c in LINEAR if c != "iid"])
def test_linear_paths_equal_frozen_recursion(case):
    p = generator.params(case)
    fa, fb, fc, fd, fcov, marginal = state_model(case)
    assert np.allclose(p["chol"] @ p["chol"].T, fcov, rtol=0, atol=1e-14) and p["scale"] == np.sqrt(marginal)
    rng = np.random.default_rng(7)
    eps, s0 = rng.standard_normal(400), rng.standard_normal(len(fa))
    state, frozen = s0.copy(), np.empty(400)
    for k, e in enumerate(eps):  # the frozen recursion of confirmation_1c3.sample
        frozen[k] = (fc @ state).item() + fd * e
        state = fa @ state + fb[:, 0] * e
    vec = kernel._state_space(np.vstack([eps, eps]), np.vstack([s0, s0]), p["a"], p["b"], p["c"], p["d"])
    assert np.abs(vec - frozen).max() < 1e-12


@pytest.mark.parametrize("case", design.STRESS_CASES)
def test_stress_draws_match_development(case):
    a = generator.draw(case, 252, 50, np.random.default_rng(4))
    b = dev_dgp.draw(case, 252, 50, np.random.default_rng(4))
    assert np.abs(a - b).max() < 1e-12


class _Fixed:
    """Returns preset rows in place of random draws (any distribution)."""

    def __init__(self, rows):
        self.rows = rows

    def standard_normal(self, size):
        return self.rows.copy()

    def standard_t(self, df, size):
        return self.rows.copy()


@pytest.mark.parametrize("case,extra", [("garch", 2000), ("ar_t9", 256)])
def test_nonlinear_rows_bitwise_equal_frozen(case, extra):
    rows = np.random.default_rng(3).standard_normal((3, 252 + extra))
    vec = generator.draw(case, 252, 3, _Fixed(rows))
    for r in range(3):
        assert np.array_equal(vec[r], sample(case, 252, _Fixed(rows[r])))


@pytest.mark.parametrize("case", list(LINEAR) + ["ar_t9", "garch"])
def test_stationary_moments(case):
    x = generator.draw(case, 252, 6000, np.random.default_rng(11))
    fa, fb, fc, fd, fcov, marginal = state_model(case) if case in LINEAR else (None,) * 6
    assert abs(x[:, 0].var() - 1) < .08 and abs(x[:, -1].var() - 1) < .08  # stationary from t = 1
    assert abs(x.mean()) < .02
    if case in LINEAR:
        rho1 = (fc @ (fa @ fcov @ fc.T + fb * fd)).item() / marginal
        assert abs(np.mean(x[:, 10] * x[:, 11]) - rho1) < .05


def test_against_frozen_sampler_in_distribution():
    rng = np.random.default_rng(5)
    frozen = np.array([sample("arma_neg", 252, rng)[:3] for _ in range(4000)])
    vec = generator.draw("arma_neg", 252, 4000, np.random.default_rng(6))[:, :3]
    for lag in range(3):
        assert abs(np.cov(frozen[:, 0], frozen[:, lag])[0, 1] - np.cov(vec[:, 0], vec[:, lag])[0, 1]) < .08


# ---------------------------------------------------------------- design
def test_matrix_and_totals():
    core = design.core_cells()
    assert len(core) == 360 and [{k: c[k] for k in ("case", "n", "estimand", "null", "effect")} for c in core] == \
        [{k: c[k] for k in ("case", "n", "estimand", "null", "effect")} for c in matrix()]
    assert len(design.all_cells()) == 380 and design.total_trials() == 72_200_000
    assert design.CORE_REPLICATIONS % design.BLOCK == 0 and design.BLOCK % design.SUB_BATCH == 0


# ---------------------------------------------------------------- runner
def _spec(reps=10_000, **kw):
    return {"case": "ar_pos", "n": 252, "estimand": "mean", "null": 0.0, "effect": 0.0, "replications": reps,
            "role": "core", **kw}


def _run(i, spec, master, out, prov, cap, max_blocks=None):
    return worker.run_cell(i, spec, master, out, prov, cap, generator.params(spec["case"]),
                           ewc.critical_values(spec["n"]), max_blocks)


def test_resume_is_bitwise_identical(tmp_path):
    spec, prov = _spec(), {"x": 1}
    (tmp_path / "a" / "cells").mkdir(parents=True)
    (tmp_path / "b" / "cells").mkdir(parents=True)
    _run(0, spec, 99, tmp_path / "a", prov, 10**9)
    _run(0, spec, 99, tmp_path / "b", prov, 10**9, max_blocks=1)
    _run(0, spec, 99, tmp_path / "b", prov, 10**9)
    a = json.loads((tmp_path / "a/cells/0000.json").read_text())
    b = json.loads((tmp_path / "b/cells/0000.json").read_text())
    assert a["trial_flags_zlib_b64"] == b["trial_flags_zlib_b64"] and a["counts"] == b["counts"]
    runner._assess_completed(tmp_path / "a", 0, spec)
    a = json.loads((tmp_path / "a/cells/0000.json").read_text())
    assert a["assessment"] == json.loads(json.dumps(frozen_assess(
        {k: spec[k] for k in ("case", "n", "estimand", "null", "effect", "replications")}, a["counts"])))


def test_tampered_checkpoint_refused(tmp_path):
    spec, prov = _spec(reps=5_000), {"x": 1}
    (tmp_path / "cells").mkdir()
    _run(0, spec, 1, tmp_path, prov, 10**9)
    path = tmp_path / "cells/0000.json"
    state = json.loads(path.read_text())
    state["counts"]["size"] += 1
    path.write_text(json.dumps(state))
    with pytest.raises(ValueError):
        runner.load_cell(path, spec, prov)
    with pytest.raises(ValueError):
        runner.load_cell(path, spec, {"x": 2})


def test_storage_cap(tmp_path):
    (tmp_path / "cells").mkdir()
    with pytest.raises(runner.BudgetStop):
        _run(0, _spec(reps=5_000), 1, tmp_path, {}, 100)


def test_execute_cpu_admission_and_threads(tmp_path, monkeypatch):
    cells = [_spec(reps=5_000) for _ in range(3)]
    for v in runner.THREAD_ENV:
        monkeypatch.setenv(v, "1")
    rec = runner.execute(cells, 1, tmp_path / "ok", {}, {"cpu_seconds": 600, "ram_mib": 2048, "storage_mib": 50,
                                                         "workers": 2}, log=lambda *_: None)
    assert rec["status"] == "complete" and rec["remaining_trials"] == 0
    rec = runner.execute([_spec(reps=200_000)], 1, tmp_path / "tiny", {}, {"cpu_seconds": 1, "ram_mib": 2048,
                                                                           "storage_mib": 50, "workers": 1},
                         log=lambda *_: None)
    assert rec["status"] != "complete" and rec["remaining_trials"] == 200_000
    rec = runner.execute([_spec(reps=200_000)], 1, tmp_path / "ram", {}, {"cpu_seconds": 600, "ram_mib": 8,
                                                                          "storage_mib": 50, "workers": 1},
                         log=lambda *_: None)
    assert rec["status"] == "ram_cap_exceeded"
    monkeypatch.setenv("OPENBLAS_NUM_THREADS", "4")
    with pytest.raises(runner.BudgetStop):
        runner.execute(cells, 1, tmp_path / "t", {}, {"cpu_seconds": 9, "ram_mib": 9, "storage_mib": 9, "workers": 1})


# ---------------------------------------------------------------- assessor
def test_assessor_counts_and_agreement():
    rng = np.random.default_rng(0)
    for spec in (design.core_cells()[0], design.core_cells()[2], design.core_cells()[121]):
        flags = rng.choice(np.array([0, 2, 6, 7, 8], np.uint8), size=spec["replications"], p=[.02, .03, .9, .049, .001])
        counts = assess.counts_from_bytes(flags.tobytes(), spec)
        assert counts == worker.count_flags(flags, spec)
        assert assess._intervals_agree(frozen_assess({k: spec[k] for k in ("case", "n", "estimand", "null", "effect",
                                                                            "replications")}, counts),
                                       independent_assess(spec, counts, 360, LINEAR))
    with pytest.raises(Exception):
        assess.counts_from_bytes(bytes([9]) * design.CORE_REPLICATIONS, design.core_cells()[0])


# ---------------------------------------------------------------- authorization chain
def _keys(tmp, name):
    key = tmp / name
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(key)], check=True)
    return key, (tmp / f"{name}.pub").read_text().split()


def _sign(key, path):
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", auth.NAMESPACE, str(path)], check=True,
                   capture_output=True)


def _git(root, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=root,
                          check=True, capture_output=True, text=True).stdout.strip()


def _now(seconds=0):
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=seconds)).isoformat()


@pytest.fixture
def chain(tmp_path):
    """A complete, valid authorization chain in a throwaway repository with throwaway test keys."""
    root = tmp_path / "repo"
    for rel in auth.IMPLEMENTATION_FILES:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(auth.ROOT / rel, root / rel)
    a = root / "autotrader/research_dev/phase1c4/final/authorization"
    a.mkdir()
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "impl")
    impl = _git(root, "rev-parse", "HEAD")
    okey, opub = _keys(tmp_path, "owner")
    rkey, rpub = _keys(tmp_path, "reviewer")
    (a / "allowed_signers").write_text(f'owner@test namespaces="{auth.NAMESPACE}" {opub[0]} {opub[1]}\n'
                                       f'reviewer@test namespaces="{auth.NAMESPACE}" {rpub[0]} {rpub[1]}\n')
    rec = {"designation.json": ({"schema": "1c4-designation/1", "owner_principal": "owner@test",
                                 "reviewer_principal": "reviewer@test", "reviewer_name": "R",
                                 "reviewer_key_fingerprint": auth.fingerprint(f"{rpub[0]} {rpub[1]}"),
                                 "excluded_from_review": ["claude", "codex", "owner@test"]}, okey),
           "approval.json": ({"schema": "1c4-approval/1", "decision": "approve", "reviewer_principal": "reviewer@test",
                              "independence_attestation": "test", "protocol_sha256": auth.protocol_sha256(root),
                              "implementation_digest": auth.implementation_digest(root), "implementation_commit": impl,
                              "matrix_digest": design.matrix_digest()}, rkey),
           "seed_commitment.json": ({"schema": "1c4-seed-commitment/1", "published_at": _now(-60),
                                     "commitment_sha256": auth.seed_commitment(12345, "ab" * 16)}, rkey)}
    for name, (body, key) in rec.items():
        (a / name).write_text(json.dumps(body))
        _sign(key, a / name)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "pre-lock records")
    auth.write_lock(a, root)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "lock")
    lock = _git(root, "rev-parse", "HEAD")
    (a / "seed_reveal.json").write_text(json.dumps({"schema": "1c4-seed-reveal/1", "seed": 12345, "salt_hex": "ab" * 16,
                                                    "lock_commit": lock, "revealed_at": _now(5)}))
    _sign(rkey, a / "seed_reveal.json")
    (a / "budget_authorization.json").write_text(json.dumps({
        "schema": "1c4-budget/1", "lock_commit": lock, "cpu_seconds": 4200, "ram_mib": 512, "storage_mib": 100,
        "workers": 3, "usd": 0, "valid_until": _now(3600)}))
    _sign(okey, a / "budget_authorization.json")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "reveal and budget")
    return {"root": root, "auth": a, "okey": okey, "rkey": rkey, "lock": lock}


def test_chain_verifies(chain):
    f = auth.verify_all(chain["auth"], chain["root"], check_runtime=False)
    assert f["seed"] == 12345 and f["budget"]["cpu_seconds"] == 4200 and f["lock_commit"] == chain["lock"]


def _commit(chain):
    _git(chain["root"], "add", "-A")
    _git(chain["root"], "commit", "-qm", "change")


def test_chain_allows_unrelated_concurrent_work(chain):
    (chain["root"] / "autotrader/PHASE_2A_NOTES.md").write_text("concurrent work\n")
    _commit(chain)
    assert auth.verify_all(chain["auth"], chain["root"], check_runtime=False)["seed"] == 12345


def test_chain_rejects_unsigned_change(chain):
    p = chain["auth"] / "budget_authorization.json"
    p.write_text(p.read_text().replace("4200", "9999"))
    _commit(chain)
    with pytest.raises(auth.AuthorizationError):
        auth.verify_all(chain["auth"], chain["root"], check_runtime=False)


def test_chain_rejects_budget_signed_by_reviewer(chain):
    sig = chain["auth"] / "budget_authorization.json.sig"
    sig.unlink()
    _sign(chain["rkey"], chain["auth"] / "budget_authorization.json")
    _commit(chain)
    with pytest.raises(auth.AuthorizationError):
        auth.verify_all(chain["auth"], chain["root"], check_runtime=False)


def test_chain_rejects_code_change_after_lock(chain):
    f = chain["root"] / "autotrader/research_dev/phase1c4/final/ewc.py"
    f.write_text(f.read_text() + "\n# change\n")
    _commit(chain)
    with pytest.raises(auth.AuthorizationError):
        auth.verify_all(chain["auth"], chain["root"], check_runtime=False)


def test_chain_rejects_wrong_seed(chain):
    p = chain["auth"] / "seed_reveal.json"
    body = json.loads(p.read_text())
    body["seed"] = 12346
    p.write_text(json.dumps(body))
    (chain["auth"] / "seed_reveal.json.sig").unlink()
    _sign(chain["rkey"], p)
    _commit(chain)
    with pytest.raises(auth.AuthorizationError):
        auth.verify_all(chain["auth"], chain["root"], check_runtime=False)


def test_chain_rejects_reviewer_equal_owner(tmp_path):
    key, pub = _keys(tmp_path, "same")
    a = tmp_path / "a"
    a.mkdir()
    (a / "allowed_signers").write_text(f'o@t namespaces="{auth.NAMESPACE}" {pub[0]} {pub[1]}\n'
                                       f'r@t namespaces="{auth.NAMESPACE}" {pub[0]} {pub[1]}\n')
    (a / "designation.json").write_text(json.dumps({"schema": "1c4-designation/1", "owner_principal": "o@t",
                                                    "reviewer_principal": "r@t"}))
    with pytest.raises(auth.AuthorizationError, match="equals owner"):
        auth.verify_pre_lock(a, tmp_path)


def test_repository_has_no_authorization_yet():
    """No approval, seed or budget exists in the repository: the runner must refuse."""
    with pytest.raises(auth.AuthorizationError):
        auth.verify_all()


def test_signing_helper_builds_a_verifiable_chain(tmp_path):
    from autotrader.research_dev.phase1c4.final import sign
    root = tmp_path / "repo"
    for rel in auth.IMPLEMENTATION_FILES:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(auth.ROOT / rel, root / rel)
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "impl")
    okey, _ = _keys(tmp_path, "owner")
    rkey, _ = _keys(tmp_path, "reviewer")
    A = root / "autotrader/research_dev/phase1c4/final/authorization"
    run = lambda *args: sign.main(["--auth-dir", str(A), *args], root=root)  # noqa: E731
    run("owner-designate", "--key", str(okey), "--owner-principal", "owner@test", "--reviewer-principal",
        "reviewer@test", "--reviewer-name", "R", "--reviewer-github", "r", "--reviewer-pubkey", f"{rkey}.pub")
    with pytest.raises(SystemExit):
        run("reviewer-approve", "--key", str(rkey), "--principal", "reviewer@test")  # no attestation
    run("reviewer-approve", "--key", str(rkey), "--principal", "reviewer@test", "--i-attest")
    run("reviewer-commit", "--key", str(rkey), "--seed-file", str(tmp_path / "secret.json"))
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "pre-lock")
    auth.write_lock(A, root)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "lock")
    lock = _git(root, "rev-parse", "HEAD")
    run("reviewer-reveal", "--key", str(rkey), "--seed-file", str(tmp_path / "secret.json"), "--lock-commit", lock)
    run("owner-budget", "--key", str(okey), "--lock-commit", lock)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "reveal and budget")
    facts = auth.verify_all(A, root, check_runtime=False)
    assert facts["seed"] == json.loads((tmp_path / "secret.json").read_text())["seed"]
    assert facts["budget"] == {"cpu_seconds": 4200, "ram_mib": 512, "storage_mib": 100, "workers": 3, "usd": 0}
