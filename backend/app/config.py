"""Environment-driven settings.

Everything tunable lives here so the quality gates can be recalibrated (§10)
without touching code.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="OCR_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Service-to-service shared secret. No end-user auth lives in this service.
    service_token: str = "change-me"

    max_upload_bytes: int = 8 * 1024 * 1024

    # Bounds concurrent inferences; balance against OMP_NUM_THREADS (§9.3).
    max_concurrent_inferences: int = 2

    # Long-edge clamp. Downscaling caps cost on 12 MP phone photos; upscaling
    # small crops measurably helps small print, which wants ~20px of text height.
    max_long_edge: int = 2000
    min_long_edge: int = 1200

    text_score_threshold: float = 0.30

    # Quality gates, both evaluated before OCR runs.
    blur_threshold: float = 100.0
    # Applies to concentrated glare, not raw brightness, so it is not comparable
    # to the 0.035 that suited the old global pixel count. Measured: a clean scan
    # of a pale UMID card sits at 0.033, a synthetic highlight at 0.118, a
    # heavily glare-hit capture at 0.153. Still provisional — n is 2 real images.
    # Set it properly from the calibration set (README, §10).
    glare_threshold: float = 0.10

    # Fields below this are flagged for the reviewer's attention.
    review_confidence_threshold: float = 0.85

    # Prototype-only. Removed once Express fronts this service.
    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]


@lru_cache
def get_settings() -> Settings:
    """Cached so Depends(get_settings) does not re-parse the environment."""
    return Settings()
