"""Workstream F: purged chronological walk-forward evaluation with genuine refitting.

Unlike the Phase 1B ``fixed_replay_segments_no_retraining`` diagnostic, every fold fits
preprocessing, feature scaling and model parameters on its own training rows only,
then evaluates causally on a strictly later window. Internal folds are development
evidence, never external confirmation, and must only use authorized training data.

Conventions: row t of ``features`` is known at the close of period t. The label of row
t is the return over periods t+1..t+horizon. A position decided at t earns
``returns[t + 1]``. Purging removes training rows whose label interval reaches the
test window; an embargo adds a further gap before each test window.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from autotrader.journal import digest
from autotrader.stats.returns import StatisticalRefusal


@dataclass(frozen=True)
class Split:
    fold: int
    train: tuple[int, int]   # [start, end) before purging
    test: tuple[int, int]    # [start, end)
    purged: int
    embargo: int

    def train_rows(self, horizon: int) -> np.ndarray:
        rows = np.arange(*self.train)
        keep = rows + horizon < self.test[0] - self.embargo   # label interval ends before the gap
        return rows[keep]


def chronological_splits(n: int, *, test_size: int, min_train: int, horizon: int = 1, embargo: int = 0,
                         scheme: str = "expanding", train_size: int | None = None) -> list[Split]:
    if scheme not in ("expanding", "rolling") or (scheme == "rolling" and not train_size):
        raise ValueError("scheme must be expanding, or rolling with train_size")
    if min(test_size, min_train, horizon) < 1 or embargo < 0:
        raise ValueError("Sizes must be positive and embargo non-negative")
    splits, start, fold = [], min_train, 0
    while start + test_size <= n - 1:  # the last test position still needs returns[t + 1]
        lo = 0 if scheme == "expanding" else max(0, start - train_size)
        split = Split(fold, (lo, start), (start, start + test_size), 0, embargo)
        kept = len(split.train_rows(horizon))
        if kept < max(2, min_train // 2):
            raise StatisticalRefusal("insufficient_evidence", "Purging and embargo leave too few training rows")
        splits.append(Split(fold, (lo, start), (start, start + test_size), (start - lo) - kept, embargo))
        start += test_size
        fold += 1
    if not splits:
        raise StatisticalRefusal("insufficient_evidence", "No complete walk-forward fold fits the sample")
    return splits


def labels(returns: np.ndarray, horizon: int) -> np.ndarray:
    """y_t = sum of returns t+1..t+horizon (NaN where the future is unavailable)."""
    r = np.asarray(returns, dtype=float)
    out = np.full(len(r), np.nan)
    for t in range(len(r) - horizon):
        out[t] = r[t + 1:t + 1 + horizon].sum()
    return out


class StandardizedRidge:
    """Minimal transparent model: training-only standardization + ridge regression; position = sign."""

    def __init__(self, penalty: float = 1.0):
        self.penalty = penalty

    def fit(self, x: np.ndarray, y: np.ndarray) -> "StandardizedRidge":
        self.mean_, self.scale_ = x.mean(axis=0), x.std(axis=0)
        self.scale_[self.scale_ == 0] = 1.0
        z = (x - self.mean_) / self.scale_
        self.coef_ = np.linalg.solve(z.T @ z + self.penalty * np.eye(z.shape[1]), z.T @ (y - y.mean()))
        self.intercept_ = float(y.mean())
        return self

    def predict(self, x: np.ndarray) -> np.ndarray:
        return self.intercept_ + ((x - self.mean_) / self.scale_) @ self.coef_

    def position(self, x: np.ndarray) -> np.ndarray:
        return np.sign(self.predict(x))

    def state(self) -> dict:
        return {"mean": self.mean_.tolist(), "scale": self.scale_.tolist(), "coef": self.coef_.tolist(),
                "intercept": self.intercept_}


def _evaluate(model, x, r, rows, cost):
    positions = model.position(x[rows])
    previous = np.r_[0.0, positions[:-1]]
    pnl = positions * r[rows + 1] - cost * np.abs(positions - previous)
    pnl[-1] -= cost * abs(positions[-1])
    return pnl, positions


def nested_select(make_model, params: list, x, r, train_rows: np.ndarray, *, horizon: int, embargo: int,
                  cost: float, inner_folds: int = 3) -> tuple:
    """Choose a parameter with an inner walk-forward that only sees the outer training rows."""
    y = labels(r, horizon)
    n = len(train_rows)
    test = max(5, n // (inner_folds + 1))
    inner = chronological_splits(int(train_rows[-1]) + 1, test_size=test, min_train=int(train_rows[0]) + test,
                                 horizon=horizon, embargo=embargo)
    scores = {}
    for param in params:
        pnl = []
        for split in inner:
            fit_rows = split.train_rows(horizon)
            fit_rows = fit_rows[fit_rows >= train_rows[0]]
            if len(fit_rows) < 5:
                continue
            model = make_model(param).fit(x[fit_rows], y[fit_rows])
            rows = np.arange(*split.test)
            rows = rows[rows <= train_rows[-1]]  # inner evaluation stays inside the outer training span
            pnl.extend(_evaluate(model, x, r, rows, cost)[0])
        scores[repr(param)] = float(np.mean(pnl)) if pnl else -np.inf
    best = max(params, key=lambda p: scores[repr(p)])
    return best, scores


def walk_forward(x, returns, splits: list[Split], make_model, *, params: list | None = None, horizon: int = 1,
                 cost: float = 0.0, initial_capital: float = 1.0, clock=None) -> dict:
    """Refit per fold on purged training rows; evaluate causally on the later test window."""
    x = np.asarray(x, dtype=float)
    r = np.asarray(returns, dtype=float)
    if x.ndim != 2 or r.ndim != 1 or x.shape[0] != len(r) or not np.isfinite(x).all() or not np.isfinite(r).all():
        raise StatisticalRefusal("unavailable", "Features and returns must be aligned and finite")
    if type(horizon) is not int or horizon < 1 or not np.isfinite([cost, initial_capital]).all() \
            or cost < 0 or initial_capital <= 0 or not splits:
        raise StatisticalRefusal("unavailable", "Invalid evaluation configuration")
    seen, prior_end = set(), 0
    for split in splits:
        lo, hi = split.train
        start, end = split.test
        if (any(type(v) is not int for v in (lo, hi, start, end, split.fold, split.embargo))
                or not 0 <= lo < hi <= start < end < len(r)
                or start < prior_end or split.fold in seen or split.embargo < 0
                or len(split.train_rows(horizon)) < 2):
            raise StatisticalRefusal("unavailable", "Invalid, overlapping or unpurgeable chronological split")
        seen.add(split.fold)
        prior_end = end
    if clock is not None:
        # Each return has an executable entry and a later end. Feature availability
        # must precede the very next entry, and labels must be known by their end.
        times = np.asarray(clock, dtype="datetime64[ns]")
        if times.shape != (len(r), 3) or np.isnat(times).any():
            raise StatisticalRefusal("unavailable", "Invalid feature/entry/return-end clock")
        feature, entry, end = times.T
        if (np.any(entry >= end) or np.any(entry[1:] < end[:-1])
                or np.any(feature[:-1] >= entry[1:]) or np.any(feature[1:] < feature[:-1])):
            raise StatisticalRefusal("unavailable", "Noncausal feature/entry/return-end clock")
        for split in splits:
            fit = split.train_rows(horizon)
            if np.any(end[fit + horizon] > entry[split.test[0] - split.embargo]):
                raise StatisticalRefusal("unavailable", "Label information crosses the embargo boundary")
    y = labels(r, horizon)
    folds, pnl = [], []
    for split in splits:
        train_rows = split.train_rows(horizon)
        chosen, scores = (None, None)
        if params:
            chosen, scores = nested_select(make_model, params, x, r, train_rows, horizon=horizon,
                                           embargo=split.embargo, cost=cost)
        model = make_model(chosen).fit(x[train_rows], y[train_rows])
        rows = np.arange(*split.test)
        fold_pnl, positions = _evaluate(model, x, r, rows, cost)
        pnl.extend(fold_pnl)
        folds.append({"fold": split.fold, "train": split.train, "test": split.test, "train_rows": len(train_rows),
                      "purged": split.purged, "embargo": split.embargo, "param": chosen, "inner_scores": scores,
                      "model_sha256": digest(model.state()) if hasattr(model, "state") else None,
                      "path_sha256": digest([fold_pnl.tolist(), positions.tolist()]),
                      "mean_return": float(np.mean(fold_pnl)), "exposure": float(np.mean(np.abs(positions)))})
    equity = initial_capital * np.cumprod(1.0 + np.array(pnl))
    definitions = [{"fold": s.fold, "train": s.train, "test": s.test, "embargo": s.embargo} for s in splits]
    if not np.isfinite(equity).all() or np.any(equity <= 0):
        raise StatisticalRefusal("assumption_violation", "Non-finite or insolvent stitched equity")
    return {"clock_sha256": digest(times.astype("int64").tolist()) if clock is not None else None,
            "method": "walk_forward_refit", "refits": len(splits), "horizon": horizon, "folds": folds,
            "returns": np.array(pnl), "equity": equity, "splits_sha256": digest(definitions),
            "evidence_class": "internal_development_folds_not_external_confirmation"}


def future_perturbation_check(run, x, returns, cut: int, *, seed: int = 0) -> bool:
    """Leakage probe: outputs for folds whose test window ends at or before ``cut`` must not change
    when every observation after ``cut`` is replaced. ``run(x, returns)`` returns a walk_forward result."""
    rng = np.random.default_rng(seed)
    x2, r2 = np.array(x, dtype=float), np.array(returns, dtype=float)
    x2[cut + 1:] = rng.normal(size=x2[cut + 1:].shape) * 10
    r2[cut + 1:] = rng.normal(scale=.03, size=r2[cut + 1:].shape)
    base, perturbed = run(np.asarray(x, dtype=float), np.asarray(returns, dtype=float)), run(x2, r2)
    keys = ("model_sha256", "path_sha256", "param")
    early = [f for f in base["folds"] if f["test"][1] <= cut]
    other = {f["fold"]: f for f in perturbed["folds"]}
    return bool(early) and all(all(f[k] == other[f["fold"]][k] for k in keys) for f in early)
