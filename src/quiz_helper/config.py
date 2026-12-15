"""Shared project paths anchored at the repository root."""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = PROJECT_ROOT / ".env"
CACHE_DIR = PROJECT_ROOT / ".cache"

SEARCH_MODES = ("fast", "balanced", "best")
DEFAULT_SEARCH_MODE = "fast"
DEFAULT_SEMANTIC_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
SEARCH_MODE_PATH = Path("/tmp/quiz_search_mode.txt")


def get_search_mode(mode: str | None = None) -> str:
    """Return validated search mode ('fast', 'balanced', or 'best')."""
    if mode:
        candidate = mode.strip().lower()
        return candidate if candidate in SEARCH_MODES else DEFAULT_SEARCH_MODE

    if SEARCH_MODE_PATH.exists():
        try:
            file_mode = SEARCH_MODE_PATH.read_text(encoding="utf-8").strip().lower()
            if file_mode in SEARCH_MODES:
                return file_mode
        except OSError:
            pass

    env_mode = (os.environ.get("QUIZ_SEARCH_MODE") or "").strip().lower()
    return env_mode if env_mode in SEARCH_MODES else DEFAULT_SEARCH_MODE


def get_semantic_model() -> str:
    """Return configured FastEmbed semantic model identifier."""
    return (os.environ.get("QUIZ_SEMANTIC_MODEL") or DEFAULT_SEMANTIC_MODEL).strip()
