"""Risk and performance statistics for a series of per-session returns.

Inputs are net returns per ₹1,00,000 of margin ("per lakh"), one value per *recorded* session, in date
order. Missing sessions are not in the series: they are never filled with zero. Every statistic that
cannot be computed from the sample returns None rather than a number.

Historical figures describe the past sample only. The worst observed loss is not the worst possible
future loss.
"""

from __future__ import annotations

import math
import zlib

import numpy as np

TRADING_DAYS = 252


def _f(x) -> float | None:
    if x is None:
        return None
    x = float(x)
    return None if math.isnan(x) or math.isinf(x) else x


def drawdown_stats(rets: np.ndarray) -> dict:
    """Max/average drawdown, longest drawdown duration and recovery time, in sessions."""
    if len(rets) == 0:
        return {"max_drawdown": None, "avg_drawdown": None, "max_dd_duration": None, "max_recovery": None,
                "recovered": None}
    eq = np.cumsum(rets)
    peak = np.maximum.accumulate(np.r_[0.0, eq])[1:]
    dd = eq - peak
    in_dd = dd < 0
    # Episodes: runs of sessions under water.
    durations, recoveries, depths = [], [], []
    start = None
    for i, under in enumerate(in_dd):
        if under and start is None:
            start = i
        if not under and start is not None:
            seg = dd[start:i]
            durations.append(i - start)
            recoveries.append(i - (start + int(np.argmin(seg))))
            depths.append(float(seg.min()))
            start = None
    open_episode = start is not None
    if open_episode:
        seg = dd[start:]
        durations.append(len(dd) - start)
        depths.append(float(seg.min()))
    return {
        "max_drawdown": float(dd.min()),
        "avg_drawdown": float(np.mean(depths)) if depths else 0.0,
        "max_dd_duration": int(max(durations)) if durations else 0,
        "max_recovery": int(max(recoveries)) if recoveries else None,   # None: no completed recovery yet
        "recovered": not open_episode,
    }


def streak(rets: np.ndarray) -> int:
    best = cur = 0
    for v in rets:
        cur = cur + 1 if v < 0 else 0
        best = max(best, cur)
    return best


def var_cvar(rets: np.ndarray, alpha: float = 0.05) -> tuple[float | None, float | None]:
    """Historical VaR and CVaR at `alpha` (as returns, negative = loss). Needs >= 20 observations."""
    if len(rets) < 20:
        return None, None
    var = float(np.quantile(rets, alpha))
    tail = rets[rets <= var]
    return var, float(tail.mean()) if len(tail) else var


def period_sums(rets: np.ndarray, days: list[str], freq: str) -> np.ndarray:
    """Sum of recorded returns per calendar week ('W') or month ('M'). Periods with no rows are absent."""
    if len(rets) == 0:
        return np.array([])
    import pandas as pd
    s = pd.Series(rets, index=pd.to_datetime(days))
    key = s.index.to_period("W-SUN" if freq == "W" else "M")
    return s.groupby(key).sum().to_numpy()


def metrics(rets, days: list[str] | None = None) -> dict:
    """All per-strategy risk metrics required by the owner (ODR OQ-6)."""
    r = np.asarray(rets, dtype=float)
    n = len(r)
    wins, losses = r[r > 0], r[r < 0]
    sd = r.std(ddof=1) if n > 1 else float("nan")
    down = r[r < 0]
    dsd = math.sqrt(float((down ** 2).sum()) / (n - 1)) if n > 1 and len(down) else float("nan")
    var, cvar = var_cvar(r)
    dd = drawdown_stats(r)
    mean = float(r.mean()) if n else float("nan")
    ann = mean * TRADING_DAYS
    out = {
        "observations": n,
        "mean": _f(mean),
        "volatility": _f(sd * math.sqrt(TRADING_DAYS)) if n > 1 else None,
        "downside_volatility": _f(dsd * math.sqrt(TRADING_DAYS)) if n > 1 else None,
        "var_95": _f(var), "cvar_95": _f(cvar),
        "worst_day": _f(r.min()) if n else None,
        "win_rate": _f(len(wins) / (len(wins) + len(losses))) if len(wins) + len(losses) else None,
        "avg_win": _f(wins.mean()) if len(wins) else None,
        "avg_loss": _f(losses.mean()) if len(losses) else None,
        "profit_factor": _f(wins.sum() / -losses.sum()) if len(losses) and len(wins) else None,
        "expectancy": _f(mean) if n else None,
        "sharpe": _f(mean / sd * math.sqrt(TRADING_DAYS)) if n > 1 and sd > 0 else None,
        "sortino": _f(mean / dsd * math.sqrt(TRADING_DAYS)) if n > 1 and dsd and dsd > 0 else None,
        "max_consecutive_losses": streak(r),
        **dd,
    }
    out["calmar"] = _f(ann / abs(dd["max_drawdown"])) if dd["max_drawdown"] else None
    if days is not None and n:
        w, m = period_sums(r, days, "W"), period_sums(r, days, "M")
        out["worst_week"] = _f(w.min()) if len(w) else None
        out["worst_month"] = _f(m.min()) if len(m) else None
    return out


def stable_seed(seed: int, *parts: str) -> int:
    """Deterministic per-candidate seed (Python's hash() is salted per process, so not used)."""
    return (seed * 1_000_003 + zlib.crc32("|".join(parts).encode())) % (2 ** 32)


def block_bootstrap_means(x: np.ndarray, n_boot: int, seed: int, block: int | None = None) -> np.ndarray:
    """Moving-block bootstrap of the mean, for serially dependent returns."""
    n = len(x)
    if n == 0:
        return np.array([])
    b = block or max(1, int(round(n ** (1 / 3))))
    b = min(b, n)
    rng = np.random.default_rng(seed)
    k = int(math.ceil(n / b))
    starts = rng.integers(0, n - b + 1, size=(n_boot, k))
    idx = (starts[:, :, None] + np.arange(b)[None, None, :]).reshape(n_boot, -1)[:, :n]
    return x[idx].mean(axis=1)


def bootstrap_ci(x, q_lo: float, q_hi: float, n_boot: int, seed: int) -> tuple[float | None, float | None]:
    x = np.asarray(x, dtype=float)
    if len(x) < 2:
        return None, None
    means = block_bootstrap_means(x, n_boot, seed)
    return float(np.quantile(means, q_lo)), float(np.quantile(means, q_hi))
