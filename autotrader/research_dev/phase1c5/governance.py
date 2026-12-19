"""E. Unified statistical governance: capability registry and a fail-closed validation request interface.

Nothing here can grant qualification. A method is ``qualified`` only after a locked confirmation with an
independent seed and an independent reviewer; no entry currently has that status, so every accepted
request is labelled ``exploratory``. Phase 2 code calls ``request_validation`` instead of using a
statistical method directly.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from autotrader.research_dev.phase1c4.integration import require_development_window
from autotrader.research_dev.phase1c5 import eligibility, prereg
from autotrader.research_registration import verify_registration

STATUSES = ("qualified", "development_supported", "exploratory", "unresolved", "failed", "prohibited")
ALLOWED = {"qualified", "development_supported", "exploratory", "unresolved"}


@dataclass(frozen=True)
class Capability:
    method_id: str
    claim_family: str
    estimand: str
    status: str
    scope: str
    assumptions: str
    refusals: str
    evidence: str
    implementation: str
    confirmation: str = "none run"
    independent_review: str = "none"
    qualification: str = "not qualified"
    notes: str = ""
    screen: str | None = None  # estimand passed to the eligibility screen, when one applies

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError(self.status)
        if self.status == "qualified" and (self.independent_review == "none" or self.confirmation == "none run"):
            raise ValueError("qualified requires a locked confirmation and an independent review")


_E = "autotrader/research_dev/phase1c5/results/evaluation.json"
_P = "autotrader/research_dev/phase1c4/final/"
REGISTRY: tuple[Capability, ...] = (
    Capability("D2_MEAN", "D2 mean inference", "mean", "development_supported",
               "n in {252,504,1000}; stationary short-memory returns, finite 4th moments (1C.4 dev matrix)",
               "weak stationarity; short memory; no structural break", "unsupported n, degenerate LRV",
               "PHASE_1C4_DEV_RESULTS.md", _P + "ewc.py",
               confirmation="locked 72.2M-trial protocol prepared, NOT run (authorization signatures absent)",
               screen="mean"),
    Capability("D2_SHARPE", "D2 Sharpe inference", "sharpe", "development_supported",
               "as D2_MEAN; Sharpe influence (ddof=0)", "as D2_MEAN plus finite 4th moments of returns",
               "unsupported n, degenerate LRV", "PHASE_1C4_DEV_RESULTS.md", _P + "ewc.py",
               confirmation="locked 72.2M-trial protocol prepared, NOT run (authorization signatures absent)",
               screen="sharpe"),
    Capability("ALPHA_EWC_T", "A factor-adjusted alpha", "alpha", "development_supported",
               "n in {252,1000}; 3 tradable factors; net-of-cost strategy returns; iid/AR/MA/GARCH residuals",
               "correct factor set (omitted factor -> size .07-.10); aligned timestamps",
               "missing data, misaligned timestamps, rank deficiency/cond > 1e8, n < 10(K+1)", _E, "phase1c5/alpha.py"),
    *[Capability(f"ALPHA_{m}", "A factor-adjusted alpha", "alpha", "failed", "-", "-", "-", _E, "phase1c5/alpha.py",
                 notes="failed pre-registered size/coverage windows") for m in ("OLS_IID", "HC0_N", "NW_N", "NW_FB")],
    Capability("TAIL_D2", "B1 extreme-tail calibration", "mean/sharpe", "development_supported",
               "per-test levels >= 2.5e-4 at n=252 (fails at 5e-5 for arma_neg)", "as D2", "-", _E,
               "phase1c5/multiplicity.py"),
    Capability("BH_D2", "B2 multiplicity (FDR)", "mean", "development_supported",
               "K <= 1000, equicorrelated rho in {0,.5,.9}, AR(.3) components", "PRDS (positive dependence)",
               "dependence other than PRDS -> use BY_D2", _E, "autotrader/stats/multiplicity.py"),
    Capability("BY_D2", "B2 multiplicity (FDR)", "mean", "development_supported", "K <= 1000", "arbitrary dependence",
               "-", _E, "autotrader/stats/multiplicity.py"),
    *[Capability(m, "B2 multiplicity (FWER)", "mean", "exploratory", "K <= 1000", "-", "-", _E,
                 "autotrader/stats/multiplicity.py",
                 notes="failed pre-registered FWER rule in 3-4 cells (max FWER .054-.060), driven by D2 single-test size")
      for m in ("BONF_D2", "HOLM_D2")],
    Capability("MAXT_MBB", "B2 multiplicity (FWER)", "mean", "failed", "-", "-", "-", _E, "phase1c5/multiplicity.py",
               notes="liberal in all 36 cells (FWER up to .082); eliminated"),
    Capability("HOLDOUT", "C adaptive selection", "mean", "development_supported",
               "selection on 504 train, embargo 10, single D2 test on untouched 252 holdout; K <= 1000",
               "holdout used once; search budget registered", "holdout reuse", _E, "phase1c5/selection.py"),
    Capability("NAIVE_SELECTION", "C adaptive selection", "mean", "prohibited", "-", "-", "-", _E,
               "phase1c5/selection.py", notes="null rejection up to 1.000"),
    Capability("HOLDOUT_REUSE", "C adaptive selection", "mean", "prohibited", "-", "-", "-", _E,
               "phase1c5/selection.py", notes="null rejection up to .232"),
    Capability("GA_ML_SEARCH", "C adaptive selection", "any", "unresolved",
               "only through HOLDOUT with registered max_evaluations", "-", "-", "none (not simulated)", "-"),
    Capability("ELIGIBILITY_SCREEN", "D eligibility", "mean/sharpe", "exploratory",
               "fail-closed refusal gate; failed its calibration criterion in 3 of 68 cells", "-", "-", _E,
               "phase1c5/eligibility.py"),
)


def capability(method_id: str) -> Capability:
    for c in REGISTRY:
        if c.method_id == method_id:
            return c
    raise KeyError(method_id)


def registry_document() -> dict:
    return {"version": prereg.VERSION, "statuses": STATUSES, "capabilities": [asdict(c) for c in REGISTRY]}


@dataclass
class HoldoutLedger:
    """Single-use holdout record (JSON file)."""

    path: Path
    used: dict = field(default_factory=dict)

    def __post_init__(self):
        self.path = Path(self.path)
        if self.path.exists():
            self.used = json.loads(self.path.read_text())

    def consume(self, key: str, hypothesis_id: str):
        if key in self.used:
            raise PermissionError(f"Holdout {key[:12]} already used by {self.used[key]}")
        self.used[key] = hypothesis_id
        self.path.write_text(json.dumps(self.used, sort_keys=True, indent=1))


def _refuse(reasons, cap=None):
    return {"accepted": False, "label": "refused", "reasons": reasons, "capability": asdict(cap) if cap else None}


def request_validation(envelope, *, values, timestamps, frequency: str, evaluations_used: int,
                       holdout: HoldoutLedger | None = None) -> dict:
    """Fail-closed gate. Returns ``label`` in {'refused', 'exploratory', 'qualified'}; never raises for a refusal."""
    try:
        reg = verify_registration(envelope)
    except Exception as exc:  # noqa: BLE001 - any registration defect refuses
        return _refuse([f"registration: {exc}"])
    try:
        require_development_window(timestamps)
    except PermissionError as exc:
        return _refuse([str(exc)])
    try:
        cap = capability(reg.statistical_method)
    except KeyError:
        return _refuse([f"statistical_method {reg.statistical_method!r} is not in the capability registry"])
    if cap.status not in ALLOWED:
        return _refuse([f"{cap.method_id} is {cap.status}: {cap.notes}"], cap)
    if evaluations_used > reg.max_evaluations:
        return _refuse([f"search budget exceeded: {evaluations_used} > max_evaluations {reg.max_evaluations}"], cap)
    reasons = []
    if cap.screen:
        s = eligibility.screen(values, timestamps, estimand=cap.screen, frequency=frequency,
                               meaningful_effect=reg.meaningful_effect)
        if not s["eligible"]:
            return _refuse(s["reasons"], cap)
        if s.get("underpowered"):
            reasons.append("underpowered: a non-rejection is not evidence of no effect")
    if cap.method_id == "HOLDOUT":
        if holdout is None:
            return _refuse(["HOLDOUT requires a single-use holdout ledger"], cap)
        key = hashlib.sha256(np.asarray(values, dtype=float).tobytes()).hexdigest()
        try:
            holdout.consume(key, reg.hypothesis_id)
        except PermissionError as exc:
            return _refuse([str(exc)], cap)
    label = "qualified" if cap.status == "qualified" else "exploratory"
    reasons.append(f"{cap.method_id} status {cap.status}; {cap.qualification}")
    return {"accepted": True, "label": label, "reasons": reasons, "capability": asdict(cap),
            "registration_sha256": envelope.get("sha256")}
