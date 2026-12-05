"""Explanations of a selector decision.

`deterministic()` writes the explanation from the decision's own facts and is always available.
`validate()` checks a language-model explanation against the decision before it may be shown: it must
name only evaluated strategies, may not contradict a NO_TRADE, may not use numbers absent from the
facts, and may not promise returns. A rejected text is replaced by the deterministic one.
"""

from __future__ import annotations

import re

from .core import REASONS

FORBIDDEN = ("guarantee", "assured", "risk-free", "risk free", "sure profit", "certain profit", "cannot lose",
             "will definitely", "100% safe")
NUM = re.compile(r"-?\d+(?:[.,]\d+)*")


def _fmt(v, d=1) -> str:
    return "n/a" if v is None else f"{v:,.{d}f}"


def deterministic(dec: dict) -> str:
    h = {"1d": "the next session", "1w": "the next 5 sessions", "1m": "the next 21 sessions"}[dec["horizon"]]
    lines = []
    if dec["decision"] == "NO_TRADE":
        why = {"no_eligible_strategy": "no strategy passed the eligibility checks",
               "no_positive_risk_adjusted_edge": "no eligible strategy had a positive risk-adjusted lower bound"}
        lines.append(f"NO_TRADE for {h} ({dec['target_day']}): " + "; ".join(why[r] for r in dec["no_trade_reasons"]) + ".")
    else:
        t = dec["ranked"][0]
        e = t["evidence"]
        lines.append(f"Selected {t['name']} for {h} ({dec['target_day']}). Regime of {', '.join(t['underlyings'])}: "
                     f"{t['regime']}. Historical outcomes: {e['observations']} ({e['regime_observations']} in this "
                     f"regime); shrunk mean {_fmt(e['shrunk_mean'])} and conservative lower bound "
                     f"{_fmt(e['lower_bound'])} per lakh of margin; CVaR 95 {_fmt(e['cvar_95'])}.")
    lines.append(f"{dec['evaluated']} strategies evaluated, {len(dec['ranked'])} eligible.")
    for x in dec["ranked"][1:4]:
        lines.append(f"#{x['rank']} {x['name']}: score {_fmt(x['evidence']['score'], 2)}.")
    for x in dec["excluded"]:
        lines.append(f"Excluded {x['name']}: " + "; ".join(REASONS.get(r, r) for r in x["reasons"]) + ".")
    if dec["reassess_when"]:
        lines.append("Reassess when " + "; or ".join(dec["reassess_when"]) + ".")
    lines.append("Historical results describe the past only and are not a forecast or a guarantee.")
    return "\n".join(lines)


def _numbers(dec: dict) -> set[str]:
    out = set()

    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)
        elif isinstance(v, bool) or v is None:
            return
        elif isinstance(v, (int, float)):
            for d in (0, 1, 2):
                out.add(f"{v:.{d}f}".rstrip("0").rstrip(".") if d else f"{v:.0f}")
            out.add(str(abs(int(v))) if float(v).is_integer() else "")
        elif isinstance(v, str):
            out.update(n.replace(",", "") for n in NUM.findall(v))
    walk(dec)
    return {n.lstrip("-") for n in out if n}


def validate(text: str, dec: dict) -> list[str]:
    """Problems found; an empty list means the text may be shown."""
    problems = []
    low = text.lower()
    for w in FORBIDDEN:
        if w in low:
            problems.append(f"forbidden claim: {w!r}")
    if dec["decision"] == "NO_TRADE" and re.search(r"\b(selected|recommend(ed)? (running|deploying)|go with)\b", low):
        problems.append("text recommends a strategy although the decision is NO_TRADE")
    keys = {r["key"].split(":", 1)[1] for r in dec["ranked"] + dec["excluded"]}
    for tok in re.findall(r"\b[a-z0-9]+(?:_[a-z0-9]+)+\b", low):
        if tok not in keys:
            problems.append(f"unknown strategy id {tok!r}")
    if dec["decision"] == "PICK":
        sel = dec["ranked"][0]
        if sel["name"].lower() not in low and sel["key"].split(":", 1)[1] not in low:
            problems.append("selected strategy not named")
    allowed = _numbers(dec) | {"1", "5", "21", "95", "100000", "1,00,000", "lakh"}
    for n in NUM.findall(text):
        k = n.replace(",", "").lstrip("-")
        if k not in allowed and k.rstrip("0").rstrip(".") not in allowed:
            problems.append(f"number not in decision facts: {n}")
    return problems


def explain(dec: dict, llm_text: str | None = None) -> dict:
    if llm_text:
        problems = validate(llm_text, dec)
        if not problems:
            return {"text": llm_text, "source": "llm_validated", "problems": []}
        return {"text": deterministic(dec), "source": "deterministic_fallback", "problems": problems}
    return {"text": deterministic(dec), "source": "deterministic", "problems": []}
