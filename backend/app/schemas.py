"""Pydantic response models — no bare dicts cross the HTTP boundary.

The frontend's TypeScript client is typed from these shapes.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

FieldSource = Literal["ocr", "mrz", "barcode"]
ScanStatus = Literal["ok", "rejected"]


class Box(BaseModel):
    """Axis-aligned bounds plus the original polygon, all normalised to 0–1.

    Clients must not need to know what resolution the server resized to
    internally, and a native client will capture at a different size entirely.
    """

    x: float = Field(description="Left edge, 0–1 of image width")
    y: float = Field(description="Top edge, 0–1 of image height")
    w: float = Field(description="Width, 0–1")
    h: float = Field(description="Height, 0–1")
    polygon: list[tuple[float, float]] = Field(
        description="Four corners, normalised, clockwise from top-left"
    )


class TextBlock(BaseModel):
    id: str = Field(description="Stable within one response; referenced by fields")
    text: str
    score: float = Field(description="Recogniser confidence, 0–1")
    box: Box


class Quality(BaseModel):
    blur_score: float = Field(description="Laplacian variance; higher is sharper")
    glare_ratio: float = Field(
        description="Fraction of the frame covered by concentrated saturated regions"
    )
    saturated_ratio: float = Field(
        default=0.0,
        description=(
            "Raw fraction of saturated pixels, before concentration is taken into "
            "account. Diagnostic only — not gated on. Useful when calibrating."
        ),
    )
    width: int = Field(description="Pixel width the metrics were measured on")
    height: int = Field(description="Pixel height the metrics were measured on")
    passed: bool
    reasons: list[str] = Field(
        default_factory=list,
        description="Machine-readable rejection codes, e.g. image_too_blurry",
    )


class ExtractedField(BaseModel):
    value: str | None = Field(
        description="Null when nothing passed validation — never a guess"
    )
    confidence: float = 0.0
    source: FieldSource = "ocr"
    warning: str | None = None
    block_ids: list[str] = Field(
        default_factory=list,
        description="Blocks this value came from; drives the review overlay",
    )
    label_block_id: str | None = Field(
        default=None, description="The anchor label block, when one was matched"
    )


class ScanResponse(BaseModel):
    status: ScanStatus
    quality: Quality
    # Kept alongside `fields`: the frontend needs it for the overlay, and it is
    # what makes a missed extraction debuggable.
    blocks: list[TextBlock] = Field(default_factory=list)
    fields: dict[str, ExtractedField] = Field(default_factory=dict)
    document_type: str | None = Field(
        default=None, description="mrz_td1 / mrz_td3 / generic, when determined"
    )
    timing_ms: dict[str, float] = Field(default_factory=dict)


class Base64ScanRequest(BaseModel):
    """Convenience path for canvas toDataURL() output."""

    image: str = Field(description="Raw base64, or a full data: URL")


class HealthResponse(BaseModel):
    status: str
