"""Historical validation of the regime model.

Two strictly separate outputs:
* `in_sample`: descriptive frequencies over the whole history (how often each two-day pattern was
  followed by a trending session, Friday vs other weekdays, expiry vs other sessions, event vs other
  sessions). These describe the past; they are not a test of the model.
* `walk_forward`: at every session after `min_history`, the model is refit on earlier sessions only and
  its forecast is scored against what happened. This is the out-of-sample measure of accuracy and
  calibration.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import CONSOLIDATING, TRENDING
from .model import predict


def _rate(g: pd.DataFrame) -> dict:
    n = len(g)
    return {"sessions": n, "trending": int(g["y"].sum()), "trending_rate": float(g["y"].mean()) if n else None,
            "mean_range_atr": float(pd.to_numeric(g["range_atr"], errors="coerce").mean())
            if n and pd.to_numeric(g["range_atr"], errors="coerce").notna().any() else None}


def in_sample(rows: pd.DataFrame) -> dict:
    if rows.empty:
        return {}
    by = lambda col: {str(k): _rate(g) for k, g in rows[rows[col].notna()].groupby(col)}   # noqa: E731
    fri = rows[rows["weekday"] == "FRIDAY"]
    rest = rows[rows["weekday"] != "FRIDAY"]
    return {"all": _rate(rows), "by_pattern": by("pattern"), "by_weekday": by("weekday"),
            "friday_vs_other": {"friday": _rate(fri), "other_weekdays": _rate(rest)},
            "by_expiry": by("expiry"), "by_event": by("event"), "by_prev_range": by("prev_range"),
            "note": "In-sample descriptive frequencies over all history. Not an out-of-sample test."}


def walk_forward(rows: pd.DataFrame, cfg) -> dict:
    rows = rows.sort_values("day").reset_index(drop=True)
    recs = []
    for i in range(cfg.min_history, len(rows)):
        hist, t = rows.iloc[:i], rows.iloc[i]
        pred = predict(hist, t.to_dict(), cfg)
        if pred["status"] != "ok":
            continue
        recs.append({"day": t["day"], "y": int(t["y"]), "p": pred["trending_probability"], "p0": pred["base_rate"],
                     "expected": pred["expected_regime"], "leaning": pred["leaning"], "confidence": pred["confidence"],
                     "pattern": t["pattern"], "weekday": t["weekday"], "expiry": t["expiry"], "event": t["event"]})
    if not recs:
        return {"status": "insufficient_data", "predictions": 0,
                "note": f"needs more than {cfg.min_history} classified sessions"}
    r = pd.DataFrame(recs)
    return {"status": "ok", "predictions": len(r), "first_day": r["day"].iloc[0], "last_day": r["day"].iloc[-1],
            **_score(r),
            "by_confidence": {c: _score(g) for c, g in r.groupby("confidence")},
            "by_weekday": {w: _score(g) for w, g in r.groupby("weekday")},
            "by_expiry": {str(e): _score(g) for e, g in r[r["expiry"].notna()].groupby("expiry")},
            "by_event": {str(e): _score(g) for e, g in r[r["event"].notna()].groupby("event")},
            "by_pattern": {p: _score(g) for p, g in r.groupby("pattern")},
            "reliability": _reliability(r),
            "false_breakout": _false_breakout(r),
            "note": "Out-of-sample: each forecast used only sessions before its own date."}


def _score(r: pd.DataFrame) -> dict:
    y, p, p0 = r["y"].to_numpy(), r["p"].to_numpy(), r["p0"].to_numpy()
    eps = 1e-9
    lean = (p >= 0.5).astype(int)
    acted = r[r["expected"].isin([TRENDING, CONSOLIDATING])]
    out = {"n": int(len(r)), "actual_trending_rate": float(y.mean()),
           "brier": float(np.mean((p - y) ** 2)), "brier_base_rate": float(np.mean((p0 - y) ** 2)),
           "log_loss": float(-np.mean(y * np.log(p + eps) + (1 - y) * np.log(1 - p + eps))),
           "accuracy_all": float((lean == y).mean()),
           "accuracy_majority_baseline": float(max(y.mean(), 1 - y.mean())),
           "acted_on": int(len(acted)), "coverage": float(len(acted) / len(r)) if len(r) else 0.0}
    if len(acted):
        ay = acted["y"].to_numpy()
        ap = (acted["expected"] == TRENDING).astype(int).to_numpy()
        out["accuracy_acted"] = float((ap == ay).mean())
        tp, fp = int(((ap == 1) & (ay == 1)).sum()), int(((ap == 1) & (ay == 0)).sum())
        tn, fn = int(((ap == 0) & (ay == 0)).sum()), int(((ap == 0) & (ay == 1)).sum())
        out["trending_precision"] = tp / (tp + fp) if tp + fp else None
        out["trending_recall"] = tp / (tp + fn) if tp + fn else None
        out["consolidation_precision"] = tn / (tn + fn) if tn + fn else None
        out["consolidation_recall"] = tn / (tn + fp) if tn + fp else None
    out["brier_skill"] = (1 - out["brier"] / out["brier_base_rate"]) if out["brier_base_rate"] > 0 else None
    return out


def _reliability(r: pd.DataFrame, bins: int = 5) -> list[dict]:
    edges = np.linspace(0, 1, bins + 1)
    out = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        g = r[(r["p"] >= lo) & ((r["p"] < hi) | (hi == 1.0))]
        if len(g):
            out.append({"from": lo, "to": hi, "n": int(len(g)), "mean_forecast": float(g["p"].mean()),
                        "observed_rate": float(g["y"].mean())})
    return out


def _false_breakout(r: pd.DataFrame) -> dict:
    g = r[(r["pattern"] == "CONSECUTIVE_CONSOLIDATION") & (r["expected"] == TRENDING)]
    n = len(g)
    return {"forecast_trend_after_two_consolidations": n,
            "turned_out_consolidating": int((g["y"] == 0).sum()) if n else 0,
            "false_breakout_rate": float((g["y"] == 0).mean()) if n else None}


def sensitivity(build_rows_fn, cfg, grid: dict | None = None) -> list[dict]:
    """Re-run the walk-forward for alternative classification thresholds."""
    from dataclasses import replace
    grid = grid or {"body_ratio_trend": (0.4, 0.5, 0.6), "close_location_trend": (0.65, 0.7, 0.8)}
    out = []
    for k, vals in grid.items():
        for v in vals:
            c = replace(cfg, **{k: v})
            wf = walk_forward(build_rows_fn(c), c)
            out.append({"setting": k, "value": v, "predictions": wf.get("predictions", 0),
                        "brier_skill": wf.get("brier_skill"), "accuracy_acted": wf.get("accuracy_acted"),
                        "coverage": wf.get("coverage"), "actual_trending_rate": wf.get("actual_trending_rate")})
    return out


