"""Horizon-aligned historical outcomes and regime-conditioned evidence.

A horizon is the evaluation period, not a holding period: an intraday strategy recommended for a week is
still evaluated as the sum of its own recorded session results over that week.

* 1d: one outcome per recorded session.
* 1w / 1m: sums over windows of `window_sessions` consecutive exchange sessions (rolling session
  windows by default, pending OQ-7). Windows do not overlap each other, all end strictly before the
  target session, and a window with any session missing from the P&L record is excluded, never
  zero-filled.

The regime label of an outcome is the regime known *before* its first session (from the prior row of
the market features), so no outcome is labelled with information from its own period.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .risk import block_bootstrap_means, metrics, stable_seed, var_cvar


@dataclass
class Outcomes:
    values: np.ndarray
    regimes: np.ndarray
    starts: list[str]
    incomplete_windows: int = 0


def outcomes(hist: pd.DataFrame, sessions: list[str], target_day: str, window: int) -> Outcomes:
    """hist: one strategy's panel rows (day, ret, regime). Only rows strictly before target_day are used."""
    hist = hist[hist["day"] < target_day].sort_values("day")
    if hist.empty:
        return Outcomes(np.array([]), np.array([]), [])
    if window == 1:
        return Outcomes(hist["ret"].to_numpy(float), hist["regime"].astype(str).to_numpy(), hist["day"].tolist())
    by_day = hist.set_index("day")
    first = hist["day"].iloc[0]
    sess = [s for s in sessions if first <= s < target_day]
    vals, regs, starts, incomplete = [], [], [], 0
    end = len(sess)
    while end - window >= 0:
        win = sess[end - window:end]
        end -= window
        if not all(d in by_day.index for d in win):
            incomplete += 1
            continue
        vals.append(float(by_day.loc[win, "ret"].sum()))
        regs.append(str(by_day.loc[win[0], "regime"]))
        starts.append(win[0])
    order = np.argsort(starts)
    return Outcomes(np.array(vals)[order] if vals else np.array([]), np.array(regs)[order] if regs else np.array([]),
                    [starts[i] for i in order], incomplete)


def evidence(o: Outcomes, regime: str, cfg, horizon: str, key: str) -> dict:
    y = o.values
    n = len(y)
    mask = o.regimes == regime if n else np.array([], dtype=bool)
    yr = y[mask] if n else y
    n_r = int(mask.sum()) if n else 0
    out = {"observations": n, "regime_observations": n_r, "incomplete_windows": o.incomplete_windows,
           "first_outcome": o.starts[0] if o.starts else None, "last_outcome": o.starts[-1] if o.starts else None}
    if n == 0:
        return {**out, "mean": None, "regime_mean": None, "shrunk_mean": None, "lower_bound": None,
                "cvar_95": None, "score": None, "risk": metrics(y)}
    m = float(y.mean())
    mr = float(yr.mean()) if n_r else None
    k = cfg.shrink_k
    shrunk = (n_r * mr + k * m) / (n_r + k) if n_r else m
    # Bootstrap the shrunk estimate: resample regime and overall outcomes independently.
    seed = stable_seed(cfg.seed, key, horizon, regime)
    boot_all = block_bootstrap_means(y, cfg.bootstrap, seed)
    boot_reg = block_bootstrap_means(yr, cfg.bootstrap, seed + 1) if n_r else boot_all
    boot = (n_r * boot_reg + k * boot_all) / (n_r + k) if n_r else boot_all
    lcb = float(np.quantile(boot, cfg.lower_quantile)) if n >= 2 else None
    tail_sample = yr if n_r >= 20 else y
    _, cvar = var_cvar(tail_sample)
    score = None if lcb is None else lcb - cfg.tail_penalty * abs(cvar if cvar is not None else 0.0)
    return {**out, "mean": m, "regime_mean": mr, "shrunk_mean": float(shrunk), "lower_bound": lcb,
            "cvar_95": cvar, "cvar_basis": "regime" if n_r >= 20 else "all", "score": score,
            "risk": metrics(y, o.starts)}
