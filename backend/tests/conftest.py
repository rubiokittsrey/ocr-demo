from __future__ import annotations

import os
from pathlib import Path

import pytest

# Must be set before the cached Settings are first constructed.
os.environ.setdefault("OCR_SERVICE_TOKEN", "test-secret")

from app.config import Settings, get_settings
from app.engine import OcrEngine

# Tests run against the code's defaults, not a developer's local tuning: a
# backend/.env that moves a quality gate would otherwise move what the tests
# assert. pydantic-settings reads `env_file` from model_config at construction,
# so clearing it here covers every Settings the app builds during the session.
Settings.model_config["env_file"] = None

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


@pytest.fixture(scope="session")
def settings():
    get_settings.cache_clear()
    return get_settings()


@pytest.fixture(scope="session")
def engine(settings):
    """One engine for the whole session — construction costs 1–2 seconds."""
    instance = OcrEngine(settings)
    instance.warmup()
    return instance


@pytest.fixture(scope="session")
def sample():
    def _load(name: str) -> bytes:
        path = SAMPLES / name
        if not path.exists():
            pytest.skip(f"{name} missing — run python samples/make_samples.py")
        return path.read_bytes()

    return _load
