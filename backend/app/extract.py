"""Turn OCR blocks into the fields a chosen document type carries.

The document type arrives with the image — the reviewer picked it before
capturing — so this module never guesses what card it is looking at. It reads
the field table for that type out of `documents.py` and works only within it.

Three strategies, tried in order, each filling only what the last left empty:

1. **Machine-readable zone.** Fixed-width, OCR-B, with a check digit on every
   field — deterministic parsing, not heuristics. Where an MRZ exists it beats
   OCR heuristics outright.
2. **Stacked layout.** For cards that print no field labels at all. One field's
   own format anchors the column — a PhilHealth PIN is twelve digits and nothing
   else on the card is — and the remaining fields are read off the lines below
   it in order.
3. **Label-anchored OCR.** Find the block whose text fuzzy-matches a known
   label, take the nearest block to its right (or below), and validate the
   candidate against the field's expected shape before accepting.

Fixed coordinate ROIs are deliberately not used: "the birthdate is at
(0.42, 0.31)" breaks the first time a card is redesigned, and breaks silently,
producing plausible wrong values. The stacked layout is not that: it anchors on
a value the card guarantees the shape of, and counts lines from there, so it
survives the card moving, scaling, or being photographed at an angle.

`merge_qr_fields` is a fourth source and sits outside that order, because it is
not read from either face on its own: the national ID's QR is on the back and
most of what it carries is printed on the front, so it is folded in once both
captures are in one field map. See `qr.py`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from dataclasses import field as dataclass_field

from rapidfuzz import fuzz

from .documents import GENERIC, DocumentSpec, FieldSpec, LinePlacement
from .qr import QrRead
from .schemas import Box, ExtractedField, TextBlock
from .validate import (
    VALIDATORS,
    ValidationResult,
    mrz_check_ok,
    mrz_date_to_iso,
    validate_name,
)

# Fuzzy threshold for label matching. OCR reads "Sumame" for "Surname" and
# "Bmhdate" for "Birthdate" often enough to matter, and both score below the
# 80 that suggests itself: 76.9 and 75.0 respectively. The nearest false
# positive across the anchor table is "Date of Birth" against "date of expiry"
# at 69.6, so 74 separates the two populations with room on either side.
# Re-measure this if the anchor table gains labels that resemble each other.
LABEL_MATCH_THRESHOLD = 74.0

# How closely the card's own wording must appear before we believe the capture
# is the type that was picked. Deliberately loose: this only ever warns.
MARKER_MATCH_THRESHOLD = 80.0

# Geometry tolerances, in normalised units.
_MIN_VERTICAL_OVERLAP = 0.35
_MIN_HORIZONTAL_OVERLAP = 0.25
_MAX_RIGHT_GAP = 0.45
_MAX_BELOW_GAP = 0.06
# How far a line below may overlap the label's box, as a fraction of the
# label's height, and how far below the label's top it must still start.
_BELOW_OVERLAP_ALLOWANCE = 0.45
_MIN_LINE_OFFSET = 0.35
_MAX_CANDIDATES = 3

# Blocks whose vertical spans overlap by this much are one printed line. Using
# overlap rather than a fixed y band keeps it correct when the anchor line is
# set in much larger type than the lines under it, which it usually is.
_SAME_LINE_OVERLAP = 0.5
# How far a line's left edge may drift from the anchor's and still belong to the
# same column. Generous enough for a card photographed at a slight angle, tight
# enough to exclude a signature or a logo elsewhere on the card.
_STACK_LEFT_TOLERANCE = 0.10
# How far a continuation block may sit from the end of the one it continues.
# A printed line runs on rightward; a gap wider than this is a different thing
# on the card, not the rest of the line.
_STACK_CONTINUATION_GAP = 0.15


@dataclass
class ExtractResult:
    fields: dict[str, ExtractedField]
    # How the values were actually read: "mrz_td3", "mrz_td1", "stacked", or
    # "labels". Distinct from the document type, which the reviewer declared.
    layout: str = "labels"
    # Machine-readable codes about the document as a whole, not any one field.
    notes: list[str] = dataclass_field(default_factory=list)


def extract_fields(
    blocks: list[TextBlock],
    document: DocumentSpec | None = None,
    side: str = "front",
) -> ExtractResult:
    """Extract the fields `document` declares for `side`, MRZ first, OCR after.

    Every declared field is present in the result, and fields the document does
    not declare never are — the review form renders one editable input per
    declared field, whether or not a value was found.

    The two faces of a card are extracted separately and merged by the caller.
    They share nothing: not the field table, not the label vocabulary, and not
    the blocks, because they are two photographs.
    """
    spec = document or GENERIC
    field_specs = spec.fields_for(side)
    notes = _document_notes(blocks, spec, side)

    fields: dict[str, ExtractedField] = {}
    layout = "labels"

    # Only look for an MRZ on card types that carry one, and only on the face
    # that carries it. Scanning for one on a PhilHealth card, or on the back of
    # a licence, can only ever find a false positive.
    mrz_lines = _find_mrz_lines(blocks) if spec.has_mrz and side == "front" else []
    if mrz_lines:
        mrz_fields, layout = _parse_mrz(mrz_lines)
        # The MRZ carries ICAO's field names; keep only those this type wants.
        declared = {f.name for f in field_specs}
        fields.update({k: v for k, v in mrz_fields.items() if k in declared})

    mrz_block_ids = {block.id for block, _ in mrz_lines}
    ocr_pool = [b for b in blocks if b.id not in mrz_block_ids]
    vocabulary = spec.anchor_vocabulary(side)

    # Cards that print no labels are read off their own value stack. Whatever
    # it cannot fill still goes through label anchoring below — the older,
    # labelled design of a card is usually still in circulation alongside the
    # current one, and a card only has to match one of the two.
    stacked = _stacked_fields(ocr_pool, spec) if side == "front" else {}
    for name, resolved in stacked.items():
        fields.setdefault(name, resolved)
        if fields[name].value is None and resolved.value is not None:
            fields[name] = resolved
        if fields[name] is resolved and resolved.value is not None:
            layout = "stacked"

    for field_spec in field_specs:
        if field_spec.derived:
            continue
        existing = fields.get(field_spec.name)
        if existing is not None and existing.value is not None:
            continue
        if field_spec.self_anchored:
            # No label to anchor to, by the card's own design. The field's
            # format is what finds it.
            resolved, judged = _self_anchored(field_spec, ocr_pool)
        elif not field_spec.anchors:
            # Nothing to anchor to. Keep what the stack said, including its
            # warning, rather than replacing it with "no label found".
            if existing is not None:
                fields[field_spec.name] = existing
            continue
        else:
            resolved, judged = _extract_one(field_spec, ocr_pool, vocabulary)
        if resolved.value is None and existing is not None:
            # Both strategies failed, so keep the more useful warning. A
            # validator that actually looked at a candidate says what is wrong
            # with the value; "no label found" says only that nothing was tried,
            # and an earlier strategy's complaint beats that.
            fields[field_spec.name] = resolved if judged else existing
        else:
            fields[field_spec.name] = resolved

    for field_spec in field_specs:
        if field_spec.split_name and field_spec.name in fields:
            fields.update(_split_surname_first(fields.pop(field_spec.name)))

    return ExtractResult(
        fields={f.name: fields[f.name] for f in field_specs if f.name in fields},
        layout=layout,
        notes=notes,
    )


# A split the card does not mark is a guess, so it is capped under the review
# threshold: the reviewer is asked to confirm it whatever the OCR score was.
NAME_SPLIT_GUESS_CONFIDENCE = 0.5


def _split_surname_first(line: ExtractedField) -> dict[str, ExtractedField]:
    """Split "SURNAME, FIRST MIDDLE" into last_name, first_name, middle_name.

    The comma is printed, so the surname is a read. The boundary between first
    and middle name is not: "KITTS REY MATABARAN" is as likely a two-word first
    name as a two-word middle name ("DELA CRUZ"). Philippine middle names are
    usually the mother's single-word maiden surname, so the last word is taken
    as the middle name — and both parts are flagged as the guess they are.
    """

    def part(value: str | None, confidence: float, warning: str | None) -> ExtractedField:
        return ExtractedField(
            value=value,
            confidence=confidence if value is not None else 0.0,
            source=line.source,
            warning=warning,
            block_ids=list(line.block_ids),
            label_block_id=line.label_block_id,
        )

    if line.value is None:
        missing = part(None, 0.0, line.warning)
        return {
            "last_name": missing,
            "first_name": missing.model_copy(),
            "middle_name": missing.model_copy(),
        }

    surname, comma, given = line.value.partition(",")
    if not comma:
        # The value stays in the warning, so the reviewer still has the read.
        warning = (
            f'read "{line.value}" but found no comma marking where the surname '
            "ends, so the name was not split"
        )
        return {
            "last_name": part(None, 0.0, warning),
            "first_name": part(None, 0.0, warning),
            "middle_name": part(None, 0.0, warning),
        }

    last = validate_name(surname)
    last_name = part(
        last.value,
        round(line.confidence * last.confidence_factor, 4),
        last.warning,
    )

    words = given.replace(",", " ").split()
    guess = min(line.confidence, NAME_SPLIT_GUESS_CONFIDENCE)
    if not words:
        warning = "nothing was read after the surname"
        first_name = part(None, 0.0, warning)
        middle_name = part(None, 0.0, warning)
    elif len(words) == 1:
        # Either no middle name, or OCR ran the given names together — it
        # drops the spaces in bold set text often. Either way, worth a look.
        first_name = part(
            words[0],
            guess,
            "only one given name was read; if the card prints a middle name, "
            "OCR may have run it into this one",
        )
        middle_name = part(None, 0.0, "no middle name was read after the first name")
    else:
        warning = (
            "guessed: the card does not mark where the middle name begins, so "
            "the last word was taken as the middle name"
        )
        first_name = part(" ".join(words[:-1]), guess, warning)
        middle_name = part(words[-1], guess, warning)

    return {"last_name": last_name, "first_name": first_name, "middle_name": middle_name}


# A QR payload is recovered exactly or not at all — Reed-Solomon leaves no room
# for a plausible misread — so its values carry the same confidence the rest of
# the pipeline caps at rather than an OCR score they never had.
QR_CONFIDENCE = 0.99


def merge_qr_fields(
    fields: dict[str, ExtractedField],
    read: QrRead,
    spec: DocumentSpec,
) -> list[str]:
    """Fold a decoded QR payload into the fields both faces were read into.

    Mutates `fields` and returns any notes for the response.

    The QR wins where it speaks, for the same reason the MRZ does: it is a
    transcription that cannot be slightly wrong. What it cannot do is confirm
    the card — the signature is not checked here (see `qr.py`) — so a
    disagreement between print and payload is reported rather than tidied away,
    and it is the printed value the reviewer is shown in the warning.

    Note that this crosses the two captures: the QR is on the back, and most of
    what it carries — the name, the birth date, the card number — is printed on
    the front. That is the whole reason it is worth reading, and the reason it
    is merged here, after both faces are in one map, rather than inside either
    side's extraction.
    """
    notes: list[str] = []
    if read.note:
        notes.append(read.note)
    if not read.ok:
        return notes

    declared = {field.name: field for field in spec.all_fields()}
    disagreed = False
    rejected = False

    for name, raw in read.values.items():
        field_spec = declared.get(name)
        if field_spec is None:
            # The payload carries something this type does not declare. Not an
            # error: the table above is what the response is allowed to answer.
            continue

        result = VALIDATORS[field_spec.validator](raw)
        existing = fields.get(name)

        if not result.ok:
            # A payload that decoded cleanly and still holds an invalid value is
            # a genuine oddity, so say so — but never at the cost of a printed
            # value that did validate.
            rejected = True
            if existing is None or existing.value is None:
                fields[name] = ExtractedField(
                    value=None,
                    confidence=0.0,
                    source="barcode",
                    warning=f"the QR code's value failed validation: {result.warning}",
                )
            continue

        warning = None
        if existing is not None and _disagrees(existing.value, result.value):
            disagreed = True
            warning = f'the printed value reads "{existing.value}"'

        fields[name] = ExtractedField(
            value=result.value,
            confidence=round(QR_CONFIDENCE * result.confidence_factor, 4),
            source="barcode",
            warning=warning,
        )

    notes.append("qr_read")
    if disagreed:
        notes.append("qr_disagrees_with_print")
    if rejected:
        notes.append("qr_value_rejected")
    return notes


def _disagrees(printed: str | None, from_qr: str) -> bool:
    """True when print and payload differ about something that matters.

    Not a string comparison: PP-OCR drops the spaces inside wide-set bold text,
    which is exactly how these cards set their names, so "DELACRUZ" against
    "DELA CRUZ" is the recogniser's spacing and not the card's content. Flagging
    it would fire on nearly every genuine scan and teach the reviewer to ignore
    the one warning here that is worth reading.
    """
    if printed is None:
        return False
    return _normalise(printed) != _normalise(from_qr)


def _document_notes(
    blocks: list[TextBlock], spec: DocumentSpec, side: str = "front"
) -> list[str]:
    """Warn — never reject — when the capture lacks that face's own wording.

    A reviewer picking the wrong type is the failure this catches, and it is a
    cheap check. On the back it catches a second one: photographing the same
    face twice, which is easy to do and otherwise silent. It stays advisory
    because the opposite failure is more common: OCR missing a stylised header
    on a card that is exactly what was declared.
    """
    markers = spec.markers_for(side)
    code = "back_marker_missing" if side == "back" else "document_marker_missing"
    if not markers:
        return []

    haystack = "".join(_normalise(block.text) for block in blocks)
    if not haystack:
        return []

    found = any(
        float(fuzz.partial_ratio(_normalise(marker), haystack))
        >= MARKER_MATCH_THRESHOLD
        for marker in markers
    )
    return [] if found else [code]


# --- stacked layout (label-free cards) --------------------------------------


@dataclass
class _Line:
    """One printed line: every block sitting at the same height, left to right."""

    text: str
    block_ids: list[str]
    x: float
    y: float
    score: float


def _stacked_fields(
    blocks: list[TextBlock], spec: DocumentSpec
) -> dict[str, ExtractedField]:
    """Read a column of unlabelled values, anchored by one field's own format.

    Returns only the fields this document places, and only what it could
    resolve; the caller falls back to label anchoring for the rest.
    """
    if spec.anchor_field is None:
        return {}

    placed = [f for f in spec.fields if f.placement is not None]
    if not placed:
        return {}

    anchor = _find_anchor(blocks, spec)
    if anchor is None:
        anchor_label = spec.field_map()[spec.anchor_field].label.lower()
        return {
            field.name: ExtractedField(
                value=None,
                confidence=0.0,
                source="ocr",
                warning=(
                    f"no {anchor_label} was found on the card"
                    if field.name == spec.anchor_field
                    # The whole stack hangs off the anchor, so its absence is
                    # the one fact worth reporting on every other field.
                    else f"the {anchor_label} anchors every other value, and it "
                    "could not be found"
                ),
            )
            for field in placed
        }

    stack = _column_below(blocks, anchor)
    resolved: dict[str, ExtractedField] = {}

    for field in placed:
        assert field.placement is not None  # filtered above
        resolved[field.name] = _read_placed_field(field, field.placement, stack)

    return resolved


def _read_placed_field(
    field: FieldSpec, placement: LinePlacement, stack: list[_Line]
) -> ExtractedField:
    line_index = placement.line

    if line_index >= len(stack):
        return ExtractedField(
            value=None,
            confidence=0.0,
            source="ocr",
            warning=f"the card has no line {line_index} under the member number",
        )

    chosen = stack[line_index:] if placement.to_end else [stack[line_index]]
    text = " ".join(line.text for line in chosen)
    block_ids = [bid for line in chosen for bid in line.block_ids]
    score = min(line.score for line in chosen)

    if placement.pattern is not None:
        match = re.search(placement.pattern, text, re.IGNORECASE)
        if match is None:
            return ExtractedField(
                value=None,
                confidence=0.0,
                source="ocr",
                warning=f"{text!r} is not shaped like a {field.label.lower()}",
                block_ids=block_ids,
            )
        text = match.group(1) if match.groups() else match.group(0)

    result = VALIDATORS[field.validator](text)
    if not result.ok:
        return ExtractedField(
            value=None,
            confidence=0.0,
            source="ocr",
            warning=result.warning,
            block_ids=block_ids,
        )

    return ExtractedField(
        value=result.value,
        # No label was matched, so there is no label confidence to fold in.
        # Position in the stack is structural, not probabilistic.
        confidence=round(min(score * result.confidence_factor, 0.99), 4),
        source="ocr",
        block_ids=block_ids,
    )


def _group_lines(blocks: list[TextBlock]) -> list[_Line]:
    """Merge blocks sitting at the same height into one line, left to right.

    OCR splits a printed line wherever the spacing widens, so "MAY 10, 2001 -
    MALE" can arrive as two or three blocks. Reassembling them is what lets a
    line be matched as the single string the card actually prints.
    """
    ordered = sorted(blocks, key=lambda b: (b.box.y, b.box.x))
    groups: list[list[TextBlock]] = []

    for block in ordered:
        for group in groups:
            if any(_vertical_overlap(other.box, block.box) >= _SAME_LINE_OVERLAP
                   for other in group):
                group.append(block)
                break
        else:
            groups.append([block])

    lines: list[_Line] = []
    for group in groups:
        group.sort(key=lambda b: b.box.x)
        lines.append(
            _Line(
                text=" ".join(b.text for b in group),
                block_ids=[b.id for b in group],
                x=min(b.box.x for b in group),
                y=min(b.box.y for b in group),
                score=min(b.score for b in group),
            )
        )

    lines.sort(key=lambda line: line.y)
    return lines


def _find_anchor(blocks: list[TextBlock], spec: DocumentSpec) -> TextBlock | None:
    """The topmost block whose text passes the anchor field's own validator.

    Matched on single blocks rather than assembled lines: the anchor has to be
    located before there is any column to assemble lines within, and a value
    with a format strict enough to anchor on is not one OCR tends to split.
    """
    anchor_spec = spec.field_map().get(spec.anchor_field or "")
    if anchor_spec is None:
        return None

    validator = VALIDATORS[anchor_spec.validator]
    matches = [b for b in blocks if validator(b.text).ok]
    if not matches:
        return None
    return min(matches, key=lambda b: b.box.y)


def _column_below(blocks: list[TextBlock], anchor: TextBlock) -> list[_Line]:
    """The anchor line plus the lines under it sharing its left edge.

    Filtering to the column *before* assembling lines is what stops an unrelated
    block at the same height — a photo placeholder, a second column, a logo —
    from being merged into a stack line and dragging its left edge out of the
    column with it.

    The left-edge test keeps a signature or a card footer out. Nothing above the
    anchor is considered at all, which is what excludes the issuer header.
    """
    top = anchor.box.y - anchor.box.h * 0.5
    below = [block for block in blocks if block.box.y >= top]

    # Seeds are the blocks that start where the anchor starts — the left edge
    # of the column.
    seeds = [
        block
        for block in below
        if abs(block.box.x - anchor.box.x) <= _STACK_LEFT_TOLERANCE
    ]
    chosen: dict[str, TextBlock] = {block.id: block for block in seeds}

    # A printed line runs on rightward, and OCR splits it wherever the spacing
    # widens, so a block sharing a seed's line and sitting to its right is the
    # rest of that line. A block to a seed's *left* at the same height belongs
    # to something else on the card — a photo panel, a signature — and stays out.
    for block in below:
        if block.id in chosen:
            continue
        for seed in seeds:
            if (
                _vertical_overlap(seed.box, block.box) >= _SAME_LINE_OVERLAP
                and block.box.x >= seed.box.x
                and block.box.x - (seed.box.x + seed.box.w)
                <= _STACK_CONTINUATION_GAP
            ):
                chosen[block.id] = block
                break

    return _group_lines(list(chosen.values()))


# --- fields that are their own anchor ---------------------------------------


def _self_anchored(
    spec: FieldSpec, blocks: list[TextBlock]
) -> tuple[ExtractedField, bool]:
    """Find a field by its own format, with no label involved at all.

    The same idea as the stacked layout's anchor, for a single field rather than
    a column: where the card gives a value no anchorable label — the licence
    sets its organ-donation line sideways, so "right" and "below" describe
    nothing — a validator strict enough to identify the value is the only honest
    way to reach it. Reading order breaks ties.
    """
    validator = VALIDATORS[spec.validator]

    for block in sorted(blocks, key=lambda b: (b.box.y, b.box.x)):
        result = validator(block.text)
        if not result.ok:
            continue
        return (
            ExtractedField(
                value=result.value,
                # No label was matched, so there is no label confidence to fold
                # in — the same reasoning as the stacked layout.
                confidence=round(
                    min(block.score * result.confidence_factor, 0.99), 4
                ),
                source="ocr",
                block_ids=[block.id],
            ),
            True,
        )

    return (
        ExtractedField(
            value=None,
            confidence=0.0,
            source="ocr",
            warning=f"nothing on this side reads as {spec.label.lower()}",
        ),
        False,
    )


# --- label-anchored extraction ---------------------------------------------


def _extract_one(
    spec: FieldSpec, blocks: list[TextBlock], vocabulary: set[str]
) -> tuple[ExtractedField, bool]:
    """Resolve one field by label anchoring.

    Returns the field and whether any candidate was actually put to a validator.
    That second value is what lets the caller choose between two failures: a
    rejected candidate is a more useful complaint than "nothing was found".
    """
    validator = VALIDATORS[spec.validator]
    labels = list(spec.anchors)
    direction = spec.direction

    label_block, ratio, inline_text = _find_label_block(blocks, labels, vocabulary)
    if label_block is None:
        return (
            ExtractedField(
                value=None,
                confidence=0.0,
                source="ocr",
                warning=f"no label matching {labels[0]!r} found on the card",
            ),
            False,
        )

    label_confidence = ratio / 100.0
    attempts: list[ValidationResult] = []

    def accept(
        result: ValidationResult, seed: TextBlock, seed_text: str
    ) -> ExtractedField:
        """Build the field, taking in any lines the value wrapped onto."""
        used = [seed]
        if spec.multiline:
            continuation = _wrapped_continuation(seed, blocks, vocabulary)
            if continuation:
                joined = " ".join([seed_text, *(b.text for b in continuation)])
                extended = validator(joined)
                # Only take the longer read if it still validates. A
                # continuation that breaks the value was never part of it.
                if extended.ok:
                    result = extended
                    used = [seed, *continuation]

        return ExtractedField(
            value=result.value,
            confidence=_confidence(
                label_confidence, min(b.score for b in used), result
            ),
            source="ocr",
            block_ids=[b.id for b in used],
            label_block_id=label_block.id,
        )

    # A single block often carries both parts: "SURNAME: DELA CRUZ".
    if inline_text:
        for text in _readings(inline_text, spec.pattern):
            result = validator(text)
            attempts.append(result)
            if result.ok:
                return accept(result, label_block, text), True

    for candidate in _candidates(label_block, blocks, direction, vocabulary):
        for text in _readings(candidate.text, spec.pattern):
            result = validator(text)
            attempts.append(result)
            if result.ok:
                return accept(result, candidate, text), True

    warning = next(
        (a.warning for a in attempts if a.warning),
        "no text found next to label",
    )
    return (
        ExtractedField(
            value=None,
            confidence=0.0,
            source="ocr",
            warning=warning,
            label_block_id=label_block.id,
        ),
        bool(attempts),
    )


def _readings(text: str, pattern: str | None) -> list[str]:
    """What to try for a candidate: the pattern's catch first, then the whole.

    Ordered, not either/or. A pattern exists to rescue a value out of a block
    that carries more than one field, which OCR produces whenever a card sets
    two columns close together. Falling through to the whole text is what keeps
    a pattern from ever costing a field: one that does not match changes
    nothing.
    """
    if pattern is None:
        return [text]

    match = re.search(pattern, text)
    if match is None:
        return [text]

    caught = match.group(1) if match.groups() else match.group(0)
    return [caught, text] if caught != text else [text]


def _confidence(
    label_confidence: float, block_score: float, result: ValidationResult
) -> float:
    combined = label_confidence * block_score * result.confidence_factor
    return round(min(combined, 0.99), 4)


def _find_label_block(
    blocks: list[TextBlock], labels: list[str], vocabulary: Iterable[str] = ()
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
                    if inline and not _begins_with_label(inline, vocabulary):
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
    vocabulary: Iterable[str],
) -> list[TextBlock]:
    """Blocks to the right of the label, then below it, nearest first."""
    label_box = label_block.box
    right: list[tuple[float, TextBlock]] = []
    below: list[tuple[float, TextBlock]] = []

    for block in blocks:
        if block.id == label_block.id:
            continue
        # Another field's label is never this field's value.
        if _is_any_label(block, vocabulary):
            continue

        box = block.box
        if _vertical_overlap(label_box, box) >= _MIN_VERTICAL_OVERLAP:
            gap = box.x - (label_box.x + label_box.w)
            if -0.01 <= gap <= _MAX_RIGHT_GAP:
                right.append((gap, block))
                continue

        if _horizontal_overlap(label_box, box) >= _MIN_HORIZONTAL_OVERLAP:
            gap = box.y - (label_box.y + label_box.h)
            # A card photographed at an angle puts the next line's box slightly
            # inside the label's, so the gap goes negative on captures that are
            # otherwise perfectly readable. The allowance is a fraction of the
            # label's own height rather than a fixed number, because that is
            # what it scales with. The block still has to start below where the
            # label starts, which is what keeps its own line out.
            starts_lower = box.y > label_box.y + label_box.h * _MIN_LINE_OFFSET
            close_enough = (
                -label_box.h * _BELOW_OVERLAP_ALLOWANCE <= gap <= _MAX_BELOW_GAP
            )
            if starts_lower and close_enough:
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


def _wrapped_continuation(
    start: TextBlock, blocks: list[TextBlock], vocabulary: Iterable[str]
) -> list[TextBlock]:
    """The lines a value wrapped onto, below the block already accepted.

    An address is the case this exists for: one label, two printed lines, and
    taking only the first drops half of it silently — the failure this codebase
    is built to avoid. Walking downward stops at the next label, because that is
    what the card itself uses to end a field.
    """
    found: list[TextBlock] = []
    current = start
    seen = {start.id}

    while True:
        nearest: tuple[float, TextBlock] | None = None
        for block in blocks:
            if block.id in seen:
                continue
            if _horizontal_overlap(current.box, block.box) < _MIN_HORIZONTAL_OVERLAP:
                continue
            gap = block.box.y - (current.box.y + current.box.h)
            if not -0.005 <= gap <= _MAX_BELOW_GAP:
                continue
            if nearest is None or gap < nearest[0]:
                nearest = (gap, block)

        # Nothing below, or the next thing down is the next field's label.
        if nearest is None or _is_any_label(nearest[1], vocabulary):
            return found

        found.append(nearest[1])
        seen.add(nearest[1].id)
        current = nearest[1]


def _begins_with_label(text: str, vocabulary: Iterable[str]) -> bool:
    """True when what followed a matched label is itself another label.

    A row of labels printed over a row of values — the licence prints two of
    them — can reach OCR as a single block. Matching one label at the head of it
    would otherwise leave the *rest of the label row* standing as the value, and
    "Sex Date of Birth Weight Height" is a perfectly plausible name to every
    validator that looks at it.
    """
    normalised = _normalise(text)
    if not normalised:
        return False

    return any(
        float(fuzz.ratio(normalised[: len(target)], target)) >= LABEL_MATCH_THRESHOLD
        for target in (_normalise(label) for label in vocabulary)
        if target
    )


def _is_any_label(block: TextBlock, vocabulary: Iterable[str]) -> bool:
    """True when the block is a label for any field on this document type.

    Scoped to the type on purpose: a licence's "licence no" is not a label on a
    PhilHealth card, so it must not be excluded as a candidate value there.
    """
    normalised = _normalise(block.text)
    if not normalised:
        return False

    return any(
        float(fuzz.ratio(normalised, _normalise(label))) >= LABEL_MATCH_THRESHOLD
        for label in vocabulary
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
