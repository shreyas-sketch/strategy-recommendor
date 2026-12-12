"""Risk-policy calibration: statistical *proposals* for the owner's limits (OQ-6).

The module never approves anything. For each limit it derives candidate thresholds from the historical
distribution of the strategies' own outcomes, states the statistical basis, and shows sensitivity: which
strategies would pass at each alternative. Limits that depend on capital the owner has not specified
(capital per participant, margin utilisation, exposure) are returned as `requires_owner_input`.

Uncertainty: each per-strategy statistic carries a block-bootstrap interval, because a historical sample
understates tail risk. Historical worst cases are not the worst possible future losses.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .risk import block_bootstrap_means, metrics, stable_seed

PERCENTILES = (50, 75, 90)


def _boot_stat(y: np.ndarray, fn, n_boot: int, seed: int) -> tuple[float | None, float | None]:
    """Block-bootstrap 80% interval of an arbitrary statistic."""
    n = len(y)
    if n < 20:
        return None, None
    b = max(1, int(round(n ** (1 / 3))))
    rng = np.random.default_rng(seed)
    k = int(np.ceil(n / b))
    vals = []
    for _ in range(n_boot):
        starts = rng.integers(0, n - b + 1, size=k)
        idx = (starts[:, None] + np.arange(b)[None, :]).ravel()[:n]
        v = fn(y[idx])
        if v is not None:
            vals.append(v)
    if not vals:
        return None, None
    return float(np.quantile(vals, 0.10)), float(np.quantile(vals, 0.90))


def _cvar(y):
    if len(y) < 20:
        return None
    var = np.quantile(y, 0.05)
    return float(y[y <= var].mean())


def _maxdd(y):
    eq = np.cumsum(y)
    return float((eq - np.maximum.accumulate(np.r_[0.0, eq])[1:]).min())


def calibrate(panel: pd.DataFrame, cutoff_day: str, n_boot: int = 300, seed: int = 7) -> dict:
    """panel: strategy, day, ret (per lakh of margin). Uses rows strictly before cutoff_day only."""
    p = panel[panel["day"] < cutoff_day].sort_values("day")
    per = {}
    for sid, g in p.groupby("strategy"):
        y = g["ret"].to_numpy(float)
        m = metrics(y, g["day"].tolist())
        s = stable_seed(seed, "calibrate", str(sid))
        per[sid] = {
            "observations": len(y), "first_day": g["day"].iloc[0], "last_day": g["day"].iloc[-1],
            "cvar_95": m["cvar_95"], "cvar_95_interval": _boot_stat(y, _cvar, n_boot, s),
            "max_drawdown": m["max_drawdown"], "max_drawdown_interval": _boot_stat(y, _maxdd, n_boot, s + 1),
            "worst_day": m["worst_day"], "mean_interval": tuple(
                float(np.quantile(block_bootstrap_means(y, n_boot, s + 2), q)) for q in (0.10, 0.90))
            if len(y) >= 2 else (None, None),
            "metrics": m,
        }

    def proposal(name: str, values: dict, basis: str) -> dict:
        vals = {k: -v for k, v in values.items() if v is not None}      # loss sizes, positive
        if not vals:
            return {"limit": name, "status": "insufficient_data", "basis": basis}
        arr = np.array(list(vals.values()))
        opts = []
        for pct in PERCENTILES:
            t = float(np.percentile(arr, pct))
            opts.append({"percentile": pct, "threshold": t,
                         "strategies_passing": sorted(k for k, v in vals.items() if v <= t),
                         "strategies_failing": sorted(k for k, v in vals.items() if v > t)})
        return {"limit": name, "status": "proposed", "basis": basis, "options": opts,
                "per_strategy": {k: v for k, v in vals.items()}}

    # Use the pessimistic end of each bootstrap interval where available.
    cvar_pess = {k: (v["cvar_95_interval"][0] if v["cvar_95_interval"][0] is not None else v["cvar_95"])
                 for k, v in per.items()}
    dd_pess = {k: (v["max_drawdown_interval"][0] if v["max_drawdown_interval"][0] is not None else v["max_drawdown"])
               for k, v in per.items()}
    worst = {k: v["worst_day"] for k, v in per.items()}
    obs = sorted(v["observations"] for v in per.values())
    return {
        "cutoff_day": cutoff_day, "status": "proposed_not_approved", "strategies": per,
        "proposals": [
            proposal("max_cvar_95", cvar_pess, "Percentiles across strategies of the pessimistic (10th pct) "
                     "block-bootstrap CVaR 95, per lakh of margin."),
            proposal("max_drawdown", dd_pess, "Percentiles across strategies of the pessimistic block-bootstrap "
                     "maximum drawdown, per lakh of margin."),
            proposal("max_daily_loss", worst, "Percentiles across strategies of the worst observed session, per "
                     "lakh of margin. The worst observed loss is not the worst possible loss."),
            {"limit": "min_history", "status": "proposed",
             "basis": "Observation counts available per strategy; a floor above most counts would exclude them.",
             "observation_counts": obs},
        ],
        "requires_owner_input": ["capital_per_participant", "total_deployable_capital", "max_margin_utilisation",
                                 "max_portfolio_exposure", "max_data_age_sessions"],
        "note": "Proposals only. Nothing here changes the active risk policy until an admin approves a version.",
    }
