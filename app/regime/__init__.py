"""Two-session market-regime engine: classifies completed sessions as TRENDING or CONSOLIDATING from
their OHLC, predicts the upcoming session's regime from empirical, shrinkage-based frequencies, and
selects strategies by their own historical P&L in that regime. See docs/regime_engine.md."""

MODEL_VERSION = "regime-0.1"
TRENDING, CONSOLIDATING = "TRENDING", "CONSOLIDATING"
