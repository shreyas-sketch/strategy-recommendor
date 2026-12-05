"""Deterministic strategy selector (ADR-003). No network calls and no wall-clock reads in this package
except in `service.py`, which assembles inputs; everything else is a pure function of its inputs."""

ENGINE_VERSION = "selector-0.1"
HORIZONS = ("1d", "1w", "1m")
