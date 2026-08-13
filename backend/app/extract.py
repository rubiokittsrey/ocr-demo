"""Turn OCR blocks into structured fields.

Two strategies, tried in order:

1. **Machine-readable zone.** Fixed-width, OCR-B, with a check digit on every
   field — deterministic parsing, not heuristics. Where an MRZ exists it beats
   OCR heuristics outright.
2. **Label-anchored OCR.** Find the block whose text fuzzy-matches a known
   label, take the nearest block to its right (or below), and validate the
   candidate against the field's expected shape before accepting.

Fixed coordinate ROIs are deliberately not used: "the birthdate is at
(0.42, 0.31)" breaks the first time a card is redesigned, and breaks silently,
producing plausible wrong values.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from rapidfuzz import fuzz

from .schemas import Box, ExtractedField, TextBlock
from .validate import (
    VALIDATORS,
    ValidationResult,
    mrz_check_ok,
    mrz_date_to_iso,
)

# Fuzzy threshold for label matching. OCR reads "Sumame" for "Surname" and
# "Bmhdate" for "Birthdate" often enough to matter, and both score below the
# 80 that suggests itself: 76.9 and 75.0 respectively. The nearest false
# positive across the anchor table is "Date of Birth" against "date of expiry"
# at 69.6, so 74 separates the two populations with room on either side.
# Re-measure this if the anchor table gains labels that resemble each other.
LABEL_MATCH_THRESHOLD = 74.0

# Geometry tolerances, in normalised units.
_MIN_VERTICAL_OVERLAP = 0.35
_MIN_HORIZONTAL_OVERLAP = 0.25
_MAX_RIGHT_GAP = 0.45
_MAX_BELOW_GAP = 0.06
_MAX_CANDIDATES = 3


# The anchor table is data, not code, so adding a document type is a config
# change. Order here is the order fields appear in the review form.
FIELD_ANCHORS: dict[str, dict[str, Any]] = {
    "surname": {
        "labels": ["surname", "last name", "apelyido", "family name"],
        "direction": "right_or_below",
        "validator": "name",
    },
    "given_names": {
        "labels": ["given names", "given name", "first name", "pangalan", "forenames"],
        "direction": "right_or_below",
        "validator": "name",
    },
    "middle_name": {
        "labels": ["middle name", "gitnang apelyido", "middle initial"],
        "direction": "right_or_below",
        "validator": "name",
    },
    "birthdate": {
        "labels": ["date of birth", "birthdate", "dob", "kapanganakan", "birth date"],
        "direction": "right_or_below",
        "validator": "birthdate",
    },
    "sex": {
        "labels": ["sex", "gender", "kasarian"],
        "direction": "right_or_below",
        "validator": "sex",
    },
    "nationality": {
        "labels": ["nationality", "citizenship"],
        "direction": "right_or_below",
        "validator": "name",
    },
    "id_number": {
        "labels": [
            "id no",
            "id number",
            "document no",
            "licence no",
            "license no",
            "card no",
            "crn",
        ],
        "direction": "right_or_below",
        "validator": "id_number",
    },
    "expiry": {
        "labels": ["date of expiry", "expiry date", "expires", "valid until"],
        "direction": "right_or_below",
        "validator": "expiry",
    },
    "address": {
        "labels": ["address", "tirahan", "residence"],
        "direction": "right_or_below",
        "validator": "text",
    },
}


def extract_fields(blocks: list[TextBlock]) -> tuple[dict[str, ExtractedField], str]:
    """Extract every configured field, MRZ first and OCR as fallback.

    Returns the fields plus the detected document type. Fields that could not
    be resolved are still present, with a null value and a warning — the review
    form renders one editable input per configured field either way.
    """
    mrz_lines = _find_mrz_lines(blocks)
    fields: dict[str, ExtractedField] = {}
    document_type = "generic"

    if mrz_lines:
        mrz_fields, document_type = _parse_mrz(mrz_lines)
        fields.update(mrz_fields)

    mrz_block_ids = {block.id for block, _ in mrz_lines}
    ocr_pool = [b for b in blocks if b.id not in mrz_block_ids]

    for name, spec in FIELD_ANCHORS.items():
        existing = fields.get(name)
        if existing is not None and existing.value is not None:
            continue
        resolved = _extract_one(name, spec, ocr_pool)
        # Keep an MRZ warning only if OCR did not do better.
        if resolved.value is None and existing is not None:
            fields[name] = existing
        else:
            fields[name] = resolved

    return {name: fields[name] for name in FIELD_ANCHORS if name in fields}, document_type


# --- label-anchored extraction ---------------------------------------------


def _extract_one(
    name: str, spec: dict[str, Any], blocks: list[TextBlock]
) -> ExtractedField:
    validator = VALIDATORS[spec["validator"]]
    labels: list[str] = spec["labels"]
    direction: str = spec.get("direction", "right_or_below")

    label_block, ratio, inline_text = _find_label_block(blocks, labels)
    if label_block is None:
        return ExtractedField(
            value=None,
            confidence=0.0,
            source="ocr",
            warning=f"no label matching {labels[0]!r} found on the card",
        )

    label_confidence = ratio / 100.0
    attempts: list[ValidationResult] = []

    # A single block often carries both parts: "SURNAME: DELA CRUZ".
    if inline_text:
        result = validator(inline_text)
        attempts.append(result)
        if result.ok:
            return ExtractedField(
                value=result.value,
                confidence=_confidence(label_confidence, label_block.score, result),
                source="ocr",
                block_ids=[label_block.id],
                label_block_id=label_block.id,
            )

    for candidate in _candidates(label_block, blocks, direction, labels):
        result = validator(candidate.text)
        attempts.append(result)
        if result.ok:
            return ExtractedField(
                value=result.value,
                confidence=_confidence(label_confidence, candidate.score, result),
                source="ocr",
                block_ids=[candidate.id],
                label_block_id=label_block.id,
            )

    warning = next(
        (a.warning for a in attempts if a.warning),
        "no text found next to label",
    )
    return ExtractedField(
        value=None,
        confidence=0.0,
        source="ocr",
        warning=warning,
        label_block_id=label_block.id,
    )


def _confidence(
    label_confidence: float, block_score: float, result: ValidationResult
) -> float:
    combined = label_confidence * block_score * result.confidence_factor
    return round(min(combined, 0.99), 4)


def _find_label_block(
    blocks: list[TextBlock], labels: list[str]
) -> tuple[TextBlock | None, float, str | None]:
    """Best fuzzy label match, with any inline value text that followed it."""
    best: tuple[TextBlock | None, float, str | None] = (None, 0.0, None)

    for block in blocks:
        normalised = _normalise(block.text)
        if not normalised:
            continue

        for label in labels:
            target = _normalise(label)

            ratio = float(fuzz.ratio(normalised, target))
            if ratio > best[1] and ratio >= LABEL_MATCH_THRESHOLD:
                best = (block, ratio, None)

            # Whole-block match is cleaner, so only consider the inline form
            # when the block is longer than the label itself.
            if len(normalised) > len(target) + 1:
                prefix_ratio = float(fuzz.ratio(normalised[: len(target)], target))
                if prefix_ratio >= LABEL_MATCH_THRESHOLD and prefix_ratio > best[1]:
                    inline = _strip_label_prefix(block.text, target)
                    if inline:
                        best = (block, prefix_ratio, inline)

    return best


def _strip_label_prefix(text: str, target: str) -> str | None:
    """Drop the leading label characters, keeping the value that followed."""
    consumed = 0
    seen = 0
    for index, char in enumerate(text):
        if char.isalnum():
            seen += 1
        if seen >= len(target):
            consumed = index + 1
            break
    remainder = text[consumed:].strip(" :;,.-\t")
    return remainder or None


def _candidates(
    label_block: TextBlock,
    blocks: list[TextBlock],
    direction: str,
    own_labels: list[str],
) -> list[TextBlock]:
    """Blocks to the right of the label, then below it, nearest first."""
    label_box = label_block.box
    right: list[tuple[float, TextBlock]] = []
    below: list[tuple[float, TextBlock]] = []

    for block in blocks:
        if block.id == label_block.id:
            continue
        # Another field's label is never this field's value.
        if _is_any_label(block, own_labels):
            continue

        box = block.box
        if _vertical_overlap(label_box, box) >= _MIN_VERTICAL_OVERLAP:
            gap = box.x - (label_box.x + label_box.w)
            if -0.01 <= gap <= _MAX_RIGHT_GAP:
                right.append((gap, block))
                continue

        if _horizontal_overlap(label_box, box) >= _MIN_HORIZONTAL_OVERLAP:
            gap = box.y - (label_box.y + label_box.h)
            if -0.005 <= gap <= _MAX_BELOW_GAP:
                below.append((gap, block))

    right.sort(key=lambda pair: pair[0])
    below.sort(key=lambda pair: pair[0])

    if direction == "right":
        ordered = right
    elif direction == "below":
        ordered = below
    else:
        ordered = right + below

    return [block for _, block in ordered[:_MAX_CANDIDATES]]


def _is_any_label(block: TextBlock, own_labels: Iterable[str]) -> bool:
    """True when the block is a label for this or any other configured field."""
    normalised = _normalise(block.text)
    if not normalised:
        return False

    known = set(own_labels)
    for spec in FIELD_ANCHORS.values():
        known.update(spec["labels"])

    return any(
        float(fuzz.ratio(normalised, _normalise(label))) >= LABEL_MATCH_THRESHOLD
        for label in known
    )


def _normalise(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _vertical_overlap(a: Box, b: Box) -> float:
    span = min(a.h, b.h)
    if span <= 0:
        return 0.0
    overlap = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
    return max(overlap, 0.0) / span


def _horizontal_overlap(a: Box, b: Box) -> float:
    span = min(a.w, b.w)
    if span <= 0:
        return 0.0
    overlap = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    return max(overlap, 0.0) / span


# --- machine-readable zone --------------------------------------------------

_MRZ_CHARSET = re.compile(r"^[A-Z0-9<]+$")


def _find_mrz_lines(blocks: list[TextBlock]) -> list[tuple[TextBlock, str]]:
    """Blocks that look like MRZ lines, in top-to-bottom order."""
    candidates: list[tuple[TextBlock, str]] = []
    for block in blocks:
        text = re.sub(r"\s+", "", block.text.upper())
        if len(text) < 25 or "<" not in text:
            continue
        if not _MRZ_CHARSET.match(text):
            continue
        candidates.append((block, text))

    candidates.sort(key=lambda pair: pair[0].box.y)

    td3 = [c for c in candidates if 42 <= len(c[1]) <= 46]
    if len(td3) >= 2:
        return td3[:2]

    td1 = [c for c in candidates if 28 <= len(c[1]) <= 32]
    if len(td1) >= 3:
        return td1[:3]

    return []


def _parse_mrz(
    lines: list[tuple[TextBlock, str]],
) -> tuple[dict[str, ExtractedField], str]:
    if len(lines) == 2:
        return _parse_td3(lines), "mrz_td3"
    return _parse_td1(lines), "mrz_td1"


def _mrz_field(
    value: str | None,
    block_ids: list[str],
    score: float,
    *,
    warning: str | None = None,
) -> ExtractedField:
    return ExtractedField(
        value=value,
        # MRZ is check-digit verified, so confidence tracks the recogniser alone.
        confidence=round(min(score, 0.99), 4) if value else 0.0,
        source="mrz",
        warning=warning,
        block_ids=block_ids if value else [],
    )


def _parse_td3(lines: list[tuple[TextBlock, str]]) -> dict[str, ExtractedField]:
    (block1, l1), (block2, l2) = lines
    l1 = _pad(l1, 44)
    l2 = _pad(l2, 44)
    ids = [block1.id, block2.id]
    score = min(block1.score, block2.score)

    fields: dict[str, ExtractedField] = {}
    fields.update(_mrz_names(l1[5:44], [block1.id], block1.score))

    fields["id_number"] = _checked(
        l2[0:9].replace("<", ""), l2[0:9], l2[9], ids, score, "document number"
    )
    fields["nationality"] = _mrz_field(l2[10:13].replace("<", "") or None, ids, score)
    fields["birthdate"] = _checked_date(
        l2[13:19], l2[19], ids, score, prefer_past=True, label="date of birth"
    )
    fields["sex"] = _mrz_field(
        l2[20] if l2[20] in {"M", "F"} else None,
        ids,
        score,
        warning=None if l2[20] in {"M", "F"} else "MRZ sex marker unreadable",
    )
    fields["expiry"] = _checked_date(
        l2[21:27], l2[27], ids, score, prefer_past=False, label="date of expiry"
    )
    return fields


def _parse_td1(lines: list[tuple[TextBlock, str]]) -> dict[str, ExtractedField]:
    (block1, l1), (block2, l2), (block3, l3) = lines
    l1 = _pad(l1, 30)
    l2 = _pad(l2, 30)
    l3 = _pad(l3, 30)
    ids = [block1.id, block2.id, block3.id]
    score = min(block1.score, block2.score, block3.score)

    fields: dict[str, ExtractedField] = {}
    fields.update(_mrz_names(l3, [block3.id], block3.score))

    fields["id_number"] = _checked(
        l1[5:14].replace("<", ""), l1[5:14], l1[14], ids, score, "document number"
    )
    fields["birthdate"] = _checked_date(
        l2[0:6], l2[6], ids, score, prefer_past=True, label="date of birth"
    )
    fields["sex"] = _mrz_field(
        l2[7] if l2[7] in {"M", "F"} else None,
        ids,
        score,
        warning=None if l2[7] in {"M", "F"} else "MRZ sex marker unreadable",
    )
    fields["expiry"] = _checked_date(
        l2[8:14], l2[14], ids, score, prefer_past=False, label="date of expiry"
    )
    fields["nationality"] = _mrz_field(l2[15:18].replace("<", "") or None, ids, score)
    return fields


def _checked(
    value: str,
    checked_field: str,
    check_digit: str,
    ids: list[str],
    score: float,
    label: str,
) -> ExtractedField:
    if not value:
        return _mrz_field(None, ids, score, warning=f"MRZ {label} is empty")
    if not mrz_check_ok(checked_field, check_digit):
        return _mrz_field(
            None, ids, score, warning=f"MRZ {label} failed its check digit"
        )
    return _mrz_field(value, ids, score)


def _checked_date(
    raw: str,
    check_digit: str,
    ids: list[str],
    score: float,
    *,
    prefer_past: bool,
    label: str,
) -> ExtractedField:
    if not mrz_check_ok(raw, check_digit):
        return _mrz_field(
            None, ids, score, warning=f"MRZ {label} failed its check digit"
        )
    iso = mrz_date_to_iso(raw, prefer_past=prefer_past)
    if iso is None:
        return _mrz_field(None, ids, score, warning=f"MRZ {label} is not a valid date")
    return _mrz_field(iso, ids, score)


def _mrz_names(
    field: str, ids: list[str], score: float
) -> dict[str, ExtractedField]:
    """Split the ICAO name field: SURNAME<<GIVEN<NAMES."""
    parts = field.split("<<", 1)
    surname = parts[0].replace("<", " ").strip()
    given = parts[1].replace("<", " ").strip() if len(parts) > 1 else ""
    given = re.sub(r"\s+", " ", given)

    return {
        "surname": _mrz_field(
            surname or None,
            ids,
            score,
            warning=None if surname else "MRZ surname is empty",
        ),
        "given_names": _mrz_field(
            given or None,
            ids,
            score,
            warning=None if given else "MRZ given names are empty",
        ),
    }


def _pad(line: str, width: int) -> str:
    """Normalise a near-correct MRZ line to its nominal width."""
    return line[:width].ljust(width, "<")
