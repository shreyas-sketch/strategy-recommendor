"""Risk policy and selector configuration.

`RiskPolicy` holds the owner's numerical limits. None of them are invented: every field defaults to
None ("not set"), and an unset required field blocks publication (OQ-6). Statistical calibration
(`calibration.py`) only *proposes* values; an admin approves a policy version explicitly.

`SelectorConfig` holds technical settings of the method itself (shrinkage, bootstrap size, minimum
sample sizes). Its defaults are engineering choices, labelled as such in every decision, and are
not approvals of any risk limit.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields

REQUIRED_FOR_PUBLICATION = (
    "capital_per_participant", "max_margin_utilisation", "max_daily_loss", "max_drawdown", "max_cvar_95",
    "min_history", "min_regime_observations", "max_data_age_sessions",
)


@dataclass(frozen=True)
class RiskPolicy:
    version: int | None = None
    status: str = "unset"                          # unset | proposed | approved | retired
    capital_per_participant: float | None = None   # ₹
    total_deployable_capital: float | None = None  # ₹
    max_margin_utilisation: float | None = None    # fraction of capital, 0..1
    max_daily_loss: float | None = None            # per lakh of margin (positive number = loss size)
    max_drawdown: float | None = None              # per lakh of margin (positive)
    max_cvar_95: float | None = None               # per lakh of margin (positive)
    min_history: dict | None = None                # {"1d": 40, "1w": 12, "1m": 6}
    min_regime_observations: dict | None = None    # {"1d": 15, ...}
    max_data_age_sessions: int | None = None
    max_portfolio_exposure: float | None = None
    approved_by: str | None = None
    approved_at: str | None = None

    @classmethod
    def from_dict(cls, d: dict | None) -> "RiskPolicy":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (d or {}).items() if k in names})

    def as_dict(self) -> dict:
        return asdict(self)

    def missing(self) -> list[str]:
        return [k for k in REQUIRED_FOR_PUBLICATION if getattr(self, k) is None]

    @property
    def approved(self) -> bool:
        return self.status == "approved" and not self.missing()


@dataclass(frozen=True)
class SelectorConfig:
    shrink_k: float = 20.0                  # pseudo-observations pulling a regime mean to the overall mean
    lower_quantile: float = 0.10            # conservative end of the bootstrap interval
    tail_penalty: float = 0.02              # score -= tail_penalty * |CVaR 95|
    bootstrap: int = 400
    seed: int = 7
    # Technical sample-size floors used in shadow mode until the owner approves values (OQ-6/OQ-7).
    min_history: dict = field(default_factory=lambda: {"1d": 40, "1w": 12, "1m": 6})
    min_regime_observations: dict = field(default_factory=lambda: {"1d": 15, "1w": 6, "1m": 3})
    window_sessions: dict = field(default_factory=lambda: {"1d": 1, "1w": 5, "1m": 21})   # rolling sessions (OQ-7)
    max_data_age_sessions: int = 0          # 0 = the last completed session must be present
    min_score: float = 0.0                  # NO_TRADE unless the risk-adjusted lower bound exceeds this

    def as_dict(self) -> dict:
        return asdict(self)
