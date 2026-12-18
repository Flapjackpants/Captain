"""Paths, settings persistence, and logging setup."""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

APP_NAME = "Captain"

DEFAULTS: dict[str, Any] = {
    "whisper_model": "large-v3-turbo",
    "whisper_model_chosen": False,  # True once the user picks a model in Settings
    "whisper_device": "auto",
    "whisper_compute_type": "int8",
    "language": None,  # autodetect
    "speech_detection": "standard",  # "standard" | "sensitive" | "off"
    "silence_min_duration": 0.1,   # legacy; Trim Silence uses SILENCE_DISPLAY_MIN
    "silence_keep_after": 0.20,    # silence kept after a word's end when trimming; protects word tails
    "silence_keep_before": 0.03,   # silence kept before a word's start when trimming
    "repeat_mode": "smart",        # "smart" (similar phrases) | "exact" (identical phrases)
    "repeat_sensitivity": "balanced",  # smart mode: conservative | balanced | aggressive
    "repeat_min_ngram": 4,         # shortest phrase treated as a retake
    "repeat_max_ngram": 8,
    "repeat_min_pause": 0.35,      # pause between copies to count as a retake
    "new_timeline_suffix": " [Captain]",
    # "replace_in_place" (non-ripple) | "replace_ripple" | "new_timeline"
    "apply_mode": "replace_in_place",
    # Transcript / script typography
    "transcript_font_family": "",  # empty = Qt default
    "transcript_font_size": 14,
    "transcript_word_spacing": 0,
    "transcript_word_pad_x": 1,
    "transcript_word_pad_y": 2,
    "caption_settings": {},
}

APPLY_MODES = frozenset({"replace_in_place", "replace_ripple", "new_timeline"})
WHISPER_MODELS: tuple[str, ...] = ("small", "medium", "large-v3-turbo", "large-v3", "crisperwhisper")
REPEAT_MODES: tuple[str, ...] = ("smart", "exact")
REPEAT_SENSITIVITIES: tuple[str, ...] = ("conservative", "balanced", "aggressive")
SPEECH_DETECTIONS: tuple[str, ...] = ("standard", "sensitive", "off")


def normalize_apply_mode(mode: Any) -> str:
    """Return a valid apply_mode; unknown values fall back to the default."""
    if mode in APPLY_MODES:
        return str(mode)
    return str(DEFAULTS["apply_mode"])


def normalize_repeat_mode(mode: Any) -> str:
    """Return a valid repeat_mode; unknown or unhashable values fall back."""
    if isinstance(mode, str) and mode in REPEAT_MODES:
        return mode
    return str(DEFAULTS["repeat_mode"])


def normalize_repeat_sensitivity(level: Any) -> str:
    """Return a valid repeat_sensitivity; unknown or unhashable values fall back."""
    if isinstance(level, str) and level in REPEAT_SENSITIVITIES:
        return level
    return str(DEFAULTS["repeat_sensitivity"])


def normalize_speech_detection(value: Any) -> str:
    """Return a valid speech_detection; unknown or unhashable values fall back."""
    if isinstance(value, str) and value in SPEECH_DETECTIONS:
        return value
    return str(DEFAULTS["speech_detection"])


def data_dir() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    d = base / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def sessions_dir() -> Path:
    d = data_dir() / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def models_dir() -> Path:
    d = data_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _config_path() -> Path:
    return data_dir() / "config.json"


def load_config() -> dict[str, Any]:
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(_config_path().read_text()))
    except (OSError, ValueError):
        pass
    if cfg.get("whisper_model") == "small" and not cfg.get("whisper_model_chosen"):
        cfg["whisper_model"] = DEFAULTS["whisper_model"]
    cfg["apply_mode"] = normalize_apply_mode(cfg.get("apply_mode"))
    cfg["repeat_mode"] = normalize_repeat_mode(cfg.get("repeat_mode"))
    cfg["repeat_sensitivity"] = normalize_repeat_sensitivity(cfg.get("repeat_sensitivity"))
    cfg["speech_detection"] = normalize_speech_detection(cfg.get("speech_detection"))
    return cfg


def save_config(cfg: dict[str, Any]) -> None:
    _config_path().write_text(json.dumps(cfg, indent=2))


def setup_logging() -> logging.Logger:
    log_path = data_dir() / "captain.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(log_path), logging.StreamHandler()],
    )
    return logging.getLogger(APP_NAME)
