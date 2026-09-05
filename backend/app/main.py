"""Routes, lifespan, and threadpool dispatch.

Two rules shape this module:

* Inference never runs on the event loop. Handlers are `async def` for the
  upload read; the OCR call goes through `run_in_threadpool`. Inline it and one
  scan blocks every other in-flight request for its full duration.
* Models load in `lifespan`, never per request. Constructing RapidOCR costs
  1–2 seconds.
"""

from __future__ import annotations

import base64
import binascii
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware

from .config import Settings, get_settings
from .documents import (
    DEFAULT_DOCUMENT_ID,
    DOCUMENTS,
    DocumentSpec,
    document_ids,
    get_document,
)
from .engine import OcrEngine
from .extract import extract_fields
from .preprocess import (
    DecodeError,
    decode_image,
    downscale_for_measurement,
    measure_quality,
    normalise_size,
)
from .schemas import (
    Base64ScanRequest,
    DocumentCatalog,
    DocumentFieldInfo,
    DocumentTypeInfo,
    HealthResponse,
    ScanResponse,
)

_engine: OcrEngine | None = None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    global _engine
    engine = OcrEngine(get_settings())
    # Warmup is CPU-bound, so it must not block the loop either.
    await run_in_threadpool(engine.warmup)
    _engine = engine
    yield
    _engine = None


app = FastAPI(
    title="ID OCR Service",
    version="1.0.0",
    summary="Image in, structured fields out.",
    lifespan=lifespan,
)

# Prototype only: React calls this service directly. Once Express fronts it,
# FastAPI is unreachable from the internet and this block goes away.
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["X-Service-Token", "Content-Type"],
)


def require_service_token(
    settings: Annotated[Settings, Depends(get_settings)],
    x_service_token: Annotated[str | None, Header()] = None,
) -> None:
    """Service-to-service shared secret. No cookies, no sessions.

    Session handling here would bake in an assumption the mobile client cannot
    satisfy.
    """
    if x_service_token is None or not secrets.compare_digest(
        x_service_token, settings.service_token
    ):
        raise HTTPException(status_code=401, detail="invalid service token")


def get_engine() -> OcrEngine:
    if _engine is None:
        raise HTTPException(status_code=503, detail="models are still loading")
    return _engine


def _process(
    data: bytes, document: DocumentSpec, engine: OcrEngine, settings: Settings
) -> ScanResponse:
    """The whole pipeline as a plain sync function.

    Performs no I/O and knows nothing about HTTP, which is what makes it
    trivially unit-testable.
    """
    timings: dict[str, float] = {}

    started = time.perf_counter()
    decoded = decode_image(data)
    image = normalise_size(decoded, settings)
    timings["preprocess"] = round((time.perf_counter() - started) * 1000, 1)

    started = time.perf_counter()
    # Measured on a never-upscaled copy: interpolation overshoot would otherwise
    # invent glare and suppress sharpness on low-resolution captures.
    quality = measure_quality(downscale_for_measurement(decoded, settings), settings)
    timings["quality"] = round((time.perf_counter() - started) * 1000, 1)

    # Gate before OCR, not after. A rejected frame costs nothing and tells the
    # client what to re-prompt for; a confident misread costs a reviewer's
    # attention and sometimes slips through.
    if not quality.passed:
        return ScanResponse(
            status="rejected",
            quality=quality,
            document_type=document.id,
            document_label=document.label,
            timing_ms=timings,
        )

    started = time.perf_counter()
    blocks = engine.run(image)
    timings["ocr"] = round((time.perf_counter() - started) * 1000, 1)

    started = time.perf_counter()
    extracted = extract_fields(blocks, document)
    timings["extract"] = round((time.perf_counter() - started) * 1000, 1)

    return ScanResponse(
        status="ok",
        quality=quality,
        blocks=blocks,
        fields=extracted.fields,
        document_type=document.id,
        document_label=document.label,
        layout=extracted.layout,
        notes=extracted.notes,
        timing_ms=timings,
    )


def _resolve_document(document_type: str | None) -> DocumentSpec:
    """Unknown types are a 400, not a silent fall back to generic.

    A client that sends a stale id would otherwise get a plausible response
    against the wrong field table, which is the failure mode this whole feature
    exists to remove.
    """
    document = get_document(document_type)
    if document is None:
        raise HTTPException(
            status_code=400,
            detail=f"unknown document_type; expected one of {document_ids()}",
        )
    return document


async def _run(
    data: bytes, document_type: str | None, settings: Settings
) -> ScanResponse:
    if not data:
        raise HTTPException(status_code=400, detail="empty upload")
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="image too large")

    document = _resolve_document(document_type)
    engine = get_engine()
    try:
        return await run_in_threadpool(_process, data, document, engine, settings)
    except DecodeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post(
    "/v1/scan",
    response_model=ScanResponse,
    dependencies=[Depends(require_service_token)],
    summary="Scan an ID from a multipart upload",
)
async def scan(
    settings: Annotated[Settings, Depends(get_settings)],
    file: Annotated[UploadFile, File()],
    document_type: Annotated[str, Form()] = DEFAULT_DOCUMENT_ID,
) -> ScanResponse:
    data = await file.read()  # I/O-bound, so it stays on the loop
    return await _run(data, document_type, settings)


@app.post(
    "/v1/scan/base64",
    response_model=ScanResponse,
    dependencies=[Depends(require_service_token)],
    summary="Scan an ID from canvas toDataURL() output",
)
async def scan_base64(
    payload: Base64ScanRequest,
    settings: Annotated[Settings, Depends(get_settings)],
) -> ScanResponse:
    raw = payload.image
    if raw.startswith("data:"):
        _, _, raw = raw.partition(",")

    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="image is not valid base64") from exc

    return await _run(data, payload.document_type, settings)


@app.get(
    "/v1/document-types",
    response_model=DocumentCatalog,
    dependencies=[Depends(require_service_token)],
    summary="The ID types this service can read, and the fields each carries",
)
async def document_types() -> DocumentCatalog:
    """Served, not duplicated client-side — see DocumentTypeInfo."""
    return DocumentCatalog(
        default_id=DEFAULT_DOCUMENT_ID,
        document_types=[
            DocumentTypeInfo(
                id=doc.id,
                label=doc.label,
                description=doc.description,
                guidance=doc.guidance,
                fields=[
                    DocumentFieldInfo(
                        name=spec.name,
                        label=spec.label,
                        required=spec.required,
                        hint=spec.hint,
                    )
                    for spec in doc.fields
                ],
            )
            for doc in DOCUMENTS
        ],
    )


@app.get("/healthz", response_model=HealthResponse, summary="Liveness")
async def healthz() -> HealthResponse:
    return HealthResponse(status="alive")


@app.get("/readyz", response_model=HealthResponse, summary="Readiness")
async def readyz() -> HealthResponse:
    if _engine is None:
        raise HTTPException(status_code=503, detail="models are still loading")
    return HealthResponse(status="ready")
