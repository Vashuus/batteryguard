"""Simple i18n for Energy Guardian.

Default language: English. Supported: en, es, zh.
Language selection order:
1) GUARDIA_LANG env var (en|es|zh)
2) System locale (LANG/LC_MESSAGES)
3) English fallback
"""
from __future__ import annotations

import locale
import os

from .en import STRINGS as EN
from .es import STRINGS as ES
from .zh import STRINGS as ZH

LANG_EN = "en"
LANG_ES = "es"
LANG_ZH = "zh"
SUPPORTED = (LANG_EN, LANG_ES, LANG_ZH)
CATALOGS = {LANG_EN: EN, LANG_ES: ES, LANG_ZH: ZH}


def detect_language() -> str:
    forced = (os.environ.get("GUARDIA_LANG") or os.environ.get("ENERGY_GUARDIAN_LANG") or "").strip().lower()
    if forced:
        for code in SUPPORTED:
            if forced == code or forced.startswith(code + "_") or forced.startswith(code + "-"):
                return code
    try:
        loc = locale.getlocale()[0] or locale.getdefaultlocale()[0] or ""
    except Exception:
        loc = ""
    loc = (loc or os.environ.get("LANG") or os.environ.get("LC_MESSAGES") or "").lower()
    for code in SUPPORTED:
        if loc == code or loc.startswith(code + "_") or loc.startswith(code + "-"):
            return code
    return LANG_EN


_CURRENT_LANG = detect_language()


def get_language() -> str:
    return _CURRENT_LANG


def set_language(lang: str) -> None:
    global _CURRENT_LANG
    if lang in CATALOGS:
        _CURRENT_LANG = lang


def t(key: str, **kwargs) -> str:
    catalog = CATALOGS.get(_CURRENT_LANG, EN)
    text = catalog.get(key) or EN.get(key) or key
    if kwargs:
        try:
            return text.format(**kwargs)
        except Exception:
            return text
    return text


# Labels for core codes
STATE_KEYS = {
    "unknown": "status.unknown",
    "charging": "status.charging",
    "discharging": "status.discharging",
    "empty": "status.empty",
    "full": "status.full",
    "pending_charge": "status.pending_charge",
    "pending_discharge": "status.pending_discharge",
    "idle": "status.idle",
}

PROFILE_KEYS = {
    "performance": "profile.performance",
    "balanced": "profile.balanced",
    "power-saver": "profile.power-saver",
}

TECH_KEYS = {
    "unknown": "tech.unknown",
    "lithium_ion": "tech.lithium_ion",
    "lithium_polymer": "tech.lithium_polymer",
    "lithium_iron_phosphate": "tech.lithium_iron_phosphate",
    "lead_acid": "tech.lead_acid",
    "nickel_cadmium": "tech.nickel_cadmium",
    "nickel_metal_hydride": "tech.nickel_metal_hydride",
}


def status_label(code: str) -> str:
    return t(STATE_KEYS.get(code, "status.unknown"))


def profile_label(profile: str) -> str:
    if profile in PROFILE_KEYS:
        return t(PROFILE_KEYS[profile])
    return profile


def tech_label(code: str) -> str:
    return t(TECH_KEYS.get(code or "", "tech.unknown"))


def decimal_point() -> str:
    """Decimal separator matching the active UI language."""
    return "." if _CURRENT_LANG == LANG_EN else ","
