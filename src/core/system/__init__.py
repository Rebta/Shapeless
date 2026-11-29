"""System hardware probing, AI tier gating, smart GPU/CPU ratio calculator, and environment checks."""
from __future__ import annotations

from core.system.hardware_profiler import (
    AI_TIER_IDS,
    HardwareProfile,
    TierEvaluation,
    check_agy_cli,
    check_kwin_environment,
    compute_smart_hybrid_ratio,
    evaluate_ai_tiers,
    probe_hardware,
    test_agy_connection,
)

__all__ = [
    "AI_TIER_IDS",
    "HardwareProfile",
    "TierEvaluation",
    "check_agy_cli",
    "check_kwin_environment",
    "compute_smart_hybrid_ratio",
    "evaluate_ai_tiers",
    "probe_hardware",
    "test_agy_connection",
]

