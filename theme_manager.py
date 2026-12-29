from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path
import customtkinter as ctk


REQUIRED_SECTIONS: tuple[str, ...] = ("CTkScrollbar", "CTkScrollableFrame")


def _load_base_theme(base_name: str = "blue") -> dict:
    base_file = Path(ctk.__file__).resolve().parent / "assets" / "themes" / f"{base_name}.json"
    if not base_file.exists():
        return {}
    return json.loads(base_file.read_text(encoding="utf-8"))


def _deep_merge_missing(target: dict, defaults: dict) -> dict:
    merged = dict(target)
    for key, value in defaults.items():
        if key not in merged:
            merged[key] = value
        elif isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = _deep_merge_missing(merged[key], value)
    return merged


def resolve_theme_file(theme_path: Path, fallback_base: str = "blue") -> str:
    """Valida o JSON do tema; se for inválido cai no fallback e, se faltar seção, preenche em cache."""
    if not theme_path.exists():
        return fallback_base

    raw_text = theme_path.read_text(encoding="utf-8")
    try:
        user_theme = json.loads(raw_text)
    except Exception:
        return fallback_base

    if not isinstance(user_theme, dict):
        return fallback_base

    if all(section in user_theme for section in REQUIRED_SECTIONS):
        return str(theme_path)

    try:
        base_theme = _load_base_theme(fallback_base)
        patched = _deep_merge_missing(user_theme, base_theme)
        digest = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()[:12]
        cache_path = Path(tempfile.gettempdir()) / f"zold_zip_{theme_path.stem}_{digest}.json"
        cache_path.write_text(json.dumps(patched, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(cache_path)
    except Exception:
        return fallback_base


def apply_theme(theme_path: Path, appearance_mode: str = "dark", fallback_base: str = "blue") -> None:
    ctk.set_appearance_mode(appearance_mode)
    ctk.set_default_color_theme(resolve_theme_file(theme_path, fallback_base=fallback_base))