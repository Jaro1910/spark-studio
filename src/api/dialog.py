from __future__ import annotations

from src.common.config import load_config

DIALOG_FIELDS: tuple[str, ...] = ("gender_a", "gender_b")

GENDER_CHOICES: list[str] = ["female", "male"]


def get_dialog_settings() -> dict:
    cfg = load_config()
    dlg = cfg.get("dialog", {})
    return {key: dlg.get(key) for key in DIALOG_FIELDS}


def get_gender_choices() -> list[str]:
    return GENDER_CHOICES