"""Readable names for the raw values the agent reports about the console."""

from __future__ import annotations

MODEL_NAMES = ("3DS", "3DS XL", "New 3DS", "2DS", "New 3DS XL", "New 2DS XL")


def model_name(model: int) -> str:
    return MODEL_NAMES[model] if model < len(MODEL_NAMES) else f"model {model}"


def luma_version(packed: int) -> str:
    if packed == 0:
        return "not detected"
    return f"{packed >> 24}.{packed >> 16 & 0xFF}.{packed >> 8 & 0xFF}"
