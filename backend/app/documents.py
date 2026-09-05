"""What each ID type looks like: its fields, their anchors, and its markers.

The reviewer picks the document type *before* capturing, so extraction is not
guessing what card it is holding. That buys three things a generic pass cannot
have: only the fields this card actually carries appear on the review form,
label anchors are scoped to that card's vocabulary (so "PIN" cannot be adopted
by a driver's licence), and a value can be validated against a format the type
guarantees — a PhilHealth PIN is twelve digits or it is not a PIN.

This table is deliberately hardcoded. Document layouts change on the issuer's
schedule, not ours, and a database of them earns its keep only once there are
enough types that editing Python stops being the cheap option.

Adding a type: add a DocumentSpec below. Nothing else needs to change — the
catalog endpoint, the picker UI, and the review form are all driven from here.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LinePlacement:
    """Where a field sits in a label-free stack of values.

    Some cards print no field labels at all — the PhilHealth member card is a
    bare column of values under the member number. There is nothing to anchor
    to by text, so position within the column is the only structure there is.

    `line` counts down from the anchor line, which is 0. `pattern` splits one
    printed line into more than one field (a card that prints
    "MAY 10, 2001 - MALE" carries two); its first capture group is the value,
    or the whole match when it has no groups.
    """

    line: int
    pattern: str | None = None
    # Take this line and every line after it. Addresses wrap.
    to_end: bool = False


@dataclass(frozen=True)
class FieldSpec:
    """One field on one document type."""

    name: str
    label: str
    validator: str
    # Label text to fuzzy-match against OCR blocks. First entry is the one
    # named in the "no label found" warning, so make it the card's own wording.
    # May be empty on a card that prints no labels.
    anchors: tuple[str, ...] = ()
    direction: str = "right_or_below"
    # Position in the label-free stack, where the card has one.
    placement: LinePlacement | None = None
    # Optional fields are absent from many genuine cards, so a blank one is not
    # something to flag a reviewer down for.
    required: bool = True
    hint: str | None = None


@dataclass(frozen=True)
class DocumentSpec:
    id: str
    label: str
    description: str
    fields: tuple[FieldSpec, ...]
    # Text the card should carry somewhere. Used only to warn that the capture
    # may not be the type that was picked — never to reject it, because OCR
    # missing a header is far more likely than a reviewer picking wrong.
    markers: tuple[str, ...] = ()
    # ICAO 9303 machine-readable zone. Only passports and some national IDs
    # carry one; looking for it on a card that has none costs nothing but is
    # noise in the response.
    has_mrz: bool = False
    # Name of the field whose validator identifies the top of the label-free
    # stack. That field's own format is the anchor — a PhilHealth PIN is twelve
    # digits, and nothing else on the card is — so no coordinates are involved.
    anchor_field: str | None = None
    guidance: str | None = None

    def field_map(self) -> dict[str, FieldSpec]:
        return {spec.name: spec for spec in self.fields}

    def anchor_vocabulary(self) -> set[str]:
        """Every label on this card — what a value must *not* be."""
        return {anchor for spec in self.fields for anchor in spec.anchors}


# --- the types ---------------------------------------------------------------

PHILHEALTH = DocumentSpec(
    id="philhealth",
    label="PhilHealth ID",
    description="Philippine Health Insurance Corporation member card",
    markers=("philhealth", "philippine health insurance"),
    anchor_field="philhealth_pin",
    guidance=(
        "Lay the card flat with the PhilHealth logo visible. The member number "
        "and every line under it must be in frame."
    ),
    # The card prints no field labels. It is a column of values under the
    # member number:
    #
    #     18-201579227-3                              <- anchor, line 0
    #     RUBIO, KITTS REY MATABARAN                  <- line 1
    #     MAY 10, 2001 - MALE                         <- line 2, two fields
    #     PUROK 3, LOWER LIBAS, TAGANA-AN, SURIGAO    <- line 3
    #     DEL NORTE - 8403                            <- wraps
    #
    # Anchors are kept anyway: the older labelled PIC design is still in
    # circulation, and label-anchoring is tried for anything the stack misses.
    fields=(
        FieldSpec(
            name="philhealth_pin",
            label="PhilHealth number (PIN)",
            validator="philhealth_pin",
            placement=LinePlacement(line=0),
            # "PIN" alone is short enough to be matched loosely, so the longer
            # spellings are listed first and carry the warning text.
            # "philhealth no" is deliberately absent: it scores 91 against the
            # "PhilHealth" brand mark printed on every one of these cards, so it
            # matches the logo rather than a label.
            anchors=(
                "philhealth identification number",
                "identification number",
                "pin",
            ),
            hint="12 digits, e.g. 18-201579227-3",
        ),
        FieldSpec(
            name="full_name",
            label="Name",
            validator="name",
            placement=LinePlacement(line=1),
            # One name line, surname first: "RUBIO, KITTS REY MATABARAN".
            # Splitting it would invent structure the card does not print.
            anchors=("name", "member name", "pangalan"),
            hint="As printed: SURNAME, GIVEN NAMES",
        ),
        FieldSpec(
            name="birthdate",
            label="Date of birth",
            validator="birthdate",
            # Everything before the dash that a sex marker follows.
            placement=LinePlacement(
                line=2, pattern=r"^(.+?)\s*[-\u2013\u2014]\s*(?:MALE|FEMALE|M|F)\s*$"
            ),
            anchors=("date of birth", "birthdate", "petsa ng kapanganakan"),
        ),
        FieldSpec(
            name="sex",
            label="Sex",
            validator="sex",
            placement=LinePlacement(
                line=2, pattern=r"[-\u2013\u2014]\s*(MALE|FEMALE|M|F)\s*$"
            ),
            anchors=("sex", "gender", "kasarian"),
        ),
        FieldSpec(
            name="address",
            label="Address",
            validator="text",
            # Addresses wrap, so the rest of the stack belongs to this field.
            placement=LinePlacement(line=3, to_end=True),
            anchors=("address", "tirahan"),
            required=False,
        ),
    ),
)


GENERIC = DocumentSpec(
    id="generic",
    label="Other / unknown ID",
    description="Best-effort read of any labelled card, plus passport MRZ",
    has_mrz=True,
    guidance=(
        "No layout is assumed. Expect more fields to need correcting than on a "
        "recognised type."
    ),
    fields=(
        FieldSpec(
            name="surname",
            label="Surname",
            validator="name",
            anchors=("surname", "last name", "apelyido", "family name"),
        ),
        FieldSpec(
            name="given_names",
            label="Given names",
            validator="name",
            anchors=("given names", "given name", "first name", "pangalan", "forenames"),
        ),
        FieldSpec(
            name="middle_name",
            label="Middle name",
            validator="name",
            anchors=("middle name", "gitnang apelyido", "middle initial"),
            required=False,
        ),
        FieldSpec(
            name="birthdate",
            label="Date of birth",
            validator="birthdate",
            anchors=("date of birth", "birthdate", "dob", "kapanganakan", "birth date"),
        ),
        FieldSpec(
            name="sex",
            label="Sex",
            validator="sex",
            anchors=("sex", "gender", "kasarian"),
        ),
        FieldSpec(
            name="nationality",
            label="Nationality",
            validator="name",
            anchors=("nationality", "citizenship"),
            required=False,
        ),
        FieldSpec(
            name="id_number",
            label="ID number",
            validator="id_number",
            anchors=(
                "id no",
                "id number",
                "document no",
                "licence no",
                "license no",
                "card no",
                "crn",
            ),
        ),
        FieldSpec(
            name="expiry",
            label="Date of expiry",
            validator="expiry",
            anchors=("date of expiry", "expiry date", "expires", "valid until"),
            required=False,
        ),
        FieldSpec(
            name="address",
            label="Address",
            validator="text",
            anchors=("address", "tirahan", "residence"),
            required=False,
        ),
    ),
)


# Order here is the order the picker offers them in: recognised types first,
# the fallback last.
DOCUMENTS: tuple[DocumentSpec, ...] = (PHILHEALTH, GENERIC)

DEFAULT_DOCUMENT_ID = GENERIC.id

_BY_ID: dict[str, DocumentSpec] = {doc.id: doc for doc in DOCUMENTS}


def get_document(document_id: str | None) -> DocumentSpec | None:
    """The spec for an id, or None. Callers decide what an unknown id means."""
    if document_id is None:
        return _BY_ID[DEFAULT_DOCUMENT_ID]
    return _BY_ID.get(document_id)


def document_ids() -> list[str]:
    return [doc.id for doc in DOCUMENTS]
