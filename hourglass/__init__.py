"""Hourglass Protocol: time budgets as sand (simulation only)."""

from .core import (
    AGING_THRESHOLD_TICKS,
    POLICIES,
    SCENARIOS,
    Grain,
    HourglassConfig,
    generate_workload,
    simulate,
)

__all__ = [
    "AGING_THRESHOLD_TICKS",
    "POLICIES",
    "SCENARIOS",
    "Grain",
    "HourglassConfig",
    "generate_workload",
    "simulate",
]
