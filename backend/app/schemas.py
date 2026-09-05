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
    document_type: str = Field(
        description="The type the reviewer declared before capturing"
    )
    document_label: str = Field(description="Human name for that type")
    layout: str | None = Field(
        default=None,
        description="How the values were read: mrz_td1 / mrz_td3 / labels",
    )
    notes: list[str] = Field(
        default_factory=list,
        description=(
            "Machine-readable observations about the document as a whole, e.g. "
            "document_marker_missing. Advisory — never a rejection."
        ),
    )
    timing_ms: dict[str, float] = Field(default_factory=dict)


class DocumentFieldInfo(BaseModel):
    """One field on one document type, as the review form needs to render it."""

    name: str
    label: str
    required: bool = True
    hint: str | None = None


class DocumentTypeInfo(BaseModel):
    """A document type as the picker needs to offer it.

    The catalog is served rather than duplicated in the frontend: field names,
    labels, and order have to agree with what extraction actually returns, and
    two hand-maintained copies of that list will not stay in agreement.
    """

    id: str
    label: str
    description: str
    guidance: str | None = None
    fields: list[DocumentFieldInfo]


class DocumentCatalog(BaseModel):
    document_types: list[DocumentTypeInfo]
    default_id: str


class Base64ScanRequest(BaseModel):
    """Convenience path for canvas toDataURL() output."""

    image: str = Field(description="Raw base64, or a full data: URL")
    document_type: str | None = Field(
        default=None, description="Type id from /v1/document-types"
    )


class HealthResponse(BaseModel):
    status: str
