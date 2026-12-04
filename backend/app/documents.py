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
    # Pull this field's value out of a candidate that carries more than it.
    # OCR merges neighbouring columns when the card sets them close together —
    # the licence prints its number and expiry date on one line, and a real
    # capture returns "K07-24-001409 2028/10/23" as a single block. The pattern
    # is tried first and the whole candidate second, so it can only ever
    # recover a field, never lose one. First capture group, or the whole match.
    pattern: str | None = None
    # Find this field by its own format instead of by a label. For the rare
    # field whose label cannot be anchored to — the licence prints its organ
    # donation line sideways, so "below" and "right" mean nothing there — and
    # whose validator is discriminating enough to identify it alone. Never set
    # it on a loose validator: `name` would match half the card.
    self_anchored: bool = False
    # Optional fields are absent from many genuine cards, so a blank one is not
    # something to flag a reviewer down for.
    required: bool = True
    # Take the lines the value wraps onto, not just the first one. Only set it
    # where the card's layout is known: on an unfamiliar card, the text under a
    # value is as likely to be something else entirely.
    multiline: bool = False
    hint: str | None = None
    # Which slot of CANONICAL_ORDER this field fills, when it fills one. None
    # means the card carries something that order has no place for — a licence
    # number, a PhilSys card number — which is answered after the canonical
    # block rather than dropped.
    canonical: str | None = None
    # The value is one "SURNAME, GIVEN NAMES" line, read only to be split into
    # the type's last_name / first_name / middle_name fields. It is never
    # answered itself: the parts are the record, and a whole line kept beside
    # them would go stale the moment a reviewer corrects one.
    split_name: bool = False
    # Filled from another field's read, never from the card directly — so
    # extraction does not look for it.
    derived: bool = False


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
    # A QR code on the *back* worth decoding. Only the PhilID carries one that
    # is readable without the issuer's key; looking for one elsewhere costs a
    # decode attempt and can only find a false positive.
    has_qr: bool = False
    # Name of the field whose validator identifies the top of the label-free
    # stack. That field's own format is the anchor — a PhilHealth PIN is twelve
    # digits, and nothing else on the card is — so no coordinates are involved.
    # Front only: no type so far prints a stack on its back.
    anchor_field: str | None = None
    guidance: str | None = None

    # --- the back, for types that carry fields worth reading on one ----------
    # A second capture, not a second document type: one ID is one record, and a
    # serial number filed away from the licence number it cross-checks is worth
    # much less than one filed beside it.
    back_fields: tuple[FieldSpec, ...] = ()
    # Wording unique to the *back*. "land transportation office" is printed on
    # both faces, so it cannot tell them apart; "in case of emergency" can.
    back_markers: tuple[str, ...] = ()
    back_guidance: str | None = None
    # What to say under the second capture once it is taken, where there is
    # something worth saying about how much of that face is read. Served
    # rather than written into the review screen: the answer is different
    # for every card, and the frontend has no business knowing which.
    back_caption: str | None = None

    @property
    def has_back(self) -> bool:
        return bool(self.back_fields)

    def fields_for(self, side: str = "front") -> tuple[FieldSpec, ...]:
        return self.back_fields if side == "back" else self.fields

    def markers_for(self, side: str = "front") -> tuple[str, ...]:
        return self.back_markers if side == "back" else self.markers

    def all_fields(self) -> tuple[FieldSpec, ...]:
        """Both faces, front first — the order the review form renders in."""
        return self.fields + self.back_fields

    def ordered_fields(self) -> tuple[FieldSpec, ...]:
        """Both faces in the canonical output order — what the client renders.

        The sort is stable, so the card's own extras, and any two fields
        sharing a slot, keep the order they are printed in. Extraction still
        reads `fields_for` in card order: this order is for the answer, not
        for the read.
        """
        answered = (f for f in self.all_fields() if not f.split_name)
        return tuple(sorted(answered, key=_canonical_rank))

    def side_of(self, field_name: str) -> str:
        return "back" if any(f.name == field_name for f in self.back_fields) else "front"

    def field_map(self, side: str = "front") -> dict[str, FieldSpec]:
        return {spec.name: spec for spec in self.fields_for(side)}

    def anchor_vocabulary(self, side: str = "front") -> set[str]:
        """Every label on this face — what a value must *not* be.

        Scoped per face, not per card, and that matters: the licence's back
        prints "NAME:" for the emergency contact, and "NONE" — the Conditions
        value on the *front* — scores 75 against "name", over the 74 threshold.
        Pooling both faces' labels would filter the front's value away as a
        label belonging to the other side of the card.
        """
        return {anchor for spec in self.fields_for(side) for anchor in spec.anchors}


# --- the canonical output order ----------------------------------------------
# Every type answers in this order, limited to the fields that type actually
# carries. Declared once here rather than per card: the review form, the
# confirmed list and the scan response all take their order from it, and a
# record read off a licence should reach the consuming system laid out the same
# way as one read off a PhilID.
#
# Fields a card carries that have no slot here — a PhilHealth PIN, a licence
# number, an expiry date — follow the canonical block in printed order. Nothing
# the card provides is thrown away, and nothing it does not provide is invented.
CANONICAL_ORDER: tuple[str, ...] = (
    "first_name",
    "middle_name",
    "last_name",
    "suffix",
    "address",
    "place_of_birth",
    "date_of_birth",
    "gender",
    "nationality",
    "height_cm",
    "weight",
    "blood_type",
    "contact_person_name",
    "contact_person_address",
    "contact_person_phone_no",
)

# The PhilHealth card prints the name as one line — "RUBIO, KITTS REY
# MATABARAN" — and answers it as one field, sorted where the name group starts.
# The licence prints the same line but answers it split (see `split_name`).
_CANONICAL_ALIASES: dict[str, str] = {"full_name": "first_name"}

_CANONICAL_INDEX: dict[str, int] = {
    name: position for position, name in enumerate(CANONICAL_ORDER)
}


def _canonical_rank(spec: FieldSpec) -> int:
    """Sort key: canonical fields in the declared order, the rest after."""
    if spec.canonical is None:
        return len(CANONICAL_ORDER)
    return _CANONICAL_INDEX[_CANONICAL_ALIASES.get(spec.canonical, spec.canonical)]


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
            canonical="full_name",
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
            canonical="date_of_birth",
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
            canonical="gender",
            validator="sex",
            placement=LinePlacement(
                line=2, pattern=r"[-\u2013\u2014]\s*(MALE|FEMALE|M|F)\s*$"
            ),
            anchors=("sex", "gender", "kasarian"),
        ),
        FieldSpec(
            name="address",
            label="Address",
            canonical="address",
            validator="text",
            # Addresses wrap, so the rest of the stack belongs to this field.
            placement=LinePlacement(line=3, to_end=True),
            anchors=("address", "tirahan"),
            required=False,
        ),
    ),
)


DRIVERS_LICENSE = DocumentSpec(
    id="drivers_license",
    label="Driver's License",
    description="LTO driver's licence (Land Transportation Office)",
    markers=("land transportation office", "driver's license"),
    guidance=(
        "Photograph the front of the licence, flat and filling the frame. The "
        "back carries the serial number and emergency contact; neither is read "
        "here, so only the front needs capturing."
    ),
    # Unlike the PhilHealth card, this one labels everything — but it prints the
    # labels in rows *above* their values, never beside them:
    #
    #     Nationality  Sex  Date of Birth  Weight (kg)  Height(m)
    #     PHL          M    1996/10/23     57           1.60
    #
    # so every field here anchors downward. Left at "right_or_below", the block
    # to the right of "Nationality" is "Sex" — the next label on the same row —
    # and the one after that is a value belonging to a different field.
    fields=(
        FieldSpec(
            name="full_name",
            label="Name",
            canonical="full_name",
            validator="name",
            direction="below",
            # Just the one anchor, and deliberately the whole printed phrase.
            # Adding "last name" as a shorter alternative would let the label
            # row match as a *prefix* of itself, leaving "First Name, Middle
            # Name" standing as the value — which validates as a name.
            anchors=("last name, first name, middle name",),
            # The comma marks where the surname ends, so that part is a read.
            # Nothing marks where the middle name begins — see
            # `_split_surname_first` — so that part is a flagged guess.
            split_name=True,
        ),
        FieldSpec(
            name="first_name",
            label="First name",
            canonical="first_name",
            validator="name",
            derived=True,
            hint="Split from the name line — check against the card",
        ),
        FieldSpec(
            name="middle_name",
            label="Middle name",
            canonical="middle_name",
            validator="name",
            derived=True,
            # Not everyone has one.
            required=False,
            hint="Split from the name line — check against the card",
        ),
        FieldSpec(
            name="last_name",
            label="Last name",
            canonical="last_name",
            validator="name",
            derived=True,
            hint="Everything before the comma",
        ),
        FieldSpec(
            name="nationality",
            label="Nationality",
            canonical="nationality",
            validator="name",
            direction="below",
            anchors=("nationality",),
            hint="Three letters, e.g. PHL",
        ),
        FieldSpec(
            name="sex",
            label="Sex",
            canonical="gender",
            validator="sex",
            direction="below",
            anchors=("sex",),
        ),
        FieldSpec(
            name="birthdate",
            label="Date of birth",
            canonical="date_of_birth",
            validator="birthdate",
            direction="below",
            anchors=("date of birth",),
            # The row this sits in — nationality, sex, birthdate, weight,
            # height — is the one most likely to reach OCR merged.
            pattern=r"\d{4}[/\-.]\d{1,2}[/\-.]\d{1,2}",
            hint="The card prints YYYY/MM/DD",
        ),
        FieldSpec(
            name="weight_kg",
            label="Weight (kg)",
            canonical="weight",
            validator="weight_kg",
            direction="below",
            anchors=("weight (kg)", "weight"),
            required=False,
        ),
        FieldSpec(
            name="height_cm",
            label="Height (cm)",
            canonical="height_cm",
            validator="height_cm",
            direction="below",
            # The anchors are the card's wording, which is metres. Only the
            # answer is converted — see validate_height_cm.
            anchors=("height (m)", "height"),
            required=False,
            hint="The card prints metres; this is the same height in cm",
        ),
        FieldSpec(
            name="address",
            label="Address",
            canonical="address",
            validator="text",
            direction="below",
            # The address is the only field on the card that wraps, and it wraps
            # on most licences: the line under it belongs to it, up to the next
            # printed label.
            multiline=True,
            anchors=("address",),
            required=False,
        ),
        FieldSpec(
            name="license_no",
            label="License number",
            validator="lto_license_no",
            direction="below",
            anchors=("license no", "licence no", "license number"),
            # Printed on the same line as the expiration date, and a real
            # capture of this card returns both as one block.
            pattern=r"[A-Za-z0-9]{3}-\d{2}-\d{6}",
            hint="Agency code, year, sequence — e.g. K07-24-001409",
        ),
        FieldSpec(
            name="expiry",
            label="Expiration date",
            validator="expiry",
            direction="below",
            anchors=("expiration date", "expiry date"),
            # The other half of that merged block.
            pattern=r"\d{4}[/\-.]\d{1,2}[/\-.]\d{1,2}",
        ),
        FieldSpec(
            name="agency_code",
            label="Agency code",
            validator="lto_agency_code",
            direction="below",
            anchors=("agency code",),
            # It repeats the first three characters of the licence number, so a
            # disagreement between the two is worth a reviewer's eye.
            hint="Issuing office, e.g. K07",
        ),
        FieldSpec(
            name="blood_type",
            label="Blood type",
            canonical="blood_type",
            validator="blood_type",
            direction="below",
            anchors=("blood type",),
            required=False,
        ),
        FieldSpec(
            name="eyes_color",
            label="Eyes color",
            validator="text",
            direction="below",
            anchors=("eyes color", "eye color"),
            required=False,
        ),
        FieldSpec(
            name="dl_codes",
            label="DL codes",
            validator="dl_codes",
            direction="below",
            # Only the current card's wording. A licence printing "Restrictions"
            # is the superseded numeric scheme, which this table cannot read and
            # should not pretend to.
            anchors=("dl codes",),
            hint="Vehicle categories, e.g. A,A1,B,B1,B2",
        ),
        FieldSpec(
            name="conditions",
            label="Conditions",
            validator="conditions",
            direction="below",
            anchors=("conditions",),
            hint="NONE, or the numbers printed on the card",
        ),
    ),
    # The back. Most of it is the DL-code and condition legends, which are the
    # same boilerplate on every card and belong to nobody — these four are the
    # only things on it that describe the holder.
    #
    # The PDF417 block is deliberately not among them. It decodes cleanly, but
    # its 1024 bytes are encrypted: 7.8 bits of entropy per byte, no compression
    # header, and not one of the card's own values anywhere inside it. Without
    # LTO's key it is noise, so the text is all there is to read.
    back_markers=("in case of emergency", "organ donation"),
    back_guidance=(
        "Now the back, same lighting. The serial number and the emergency "
        "contact are what is read from it — the code tables are the same on "
        "every card and the barcode is encrypted, so neither is used."
    ),
    back_caption=(
        "Most of this face is the code tables, which are the same on every "
        "card. The barcode is encrypted and is not read."
    ),
    back_fields=(
        FieldSpec(
            name="serial_number",
            label="Serial number",
            validator="lto_serial_no",
            # Printed upright, label above value, like everything on the front.
            direction="below",
            anchors=("serial number", "serial no"),
        ),
        FieldSpec(
            name="organ_donation",
            label="Organ donation",
            validator="organ_donation",
            # Set sideways under a rotated heading, so no geometry reaches it
            # from its label. Its own wording is the anchor — see the validator.
            self_anchored=True,
            required=False,
        ),
        # The emergency block is printed sideways too, but each line arrives as
        # a single "LABEL: VALUE" block, which the inline path reads without
        # needing any geometry at all.
        FieldSpec(
            name="emergency_name",
            label="Emergency contact",
            canonical="contact_person_name",
            validator="name",
            anchors=("name",),
            required=False,
        ),
        FieldSpec(
            name="emergency_address",
            label="Emergency contact address",
            canonical="contact_person_address",
            validator="text",
            anchors=("address",),
            required=False,
        ),
        FieldSpec(
            name="emergency_phone",
            label="Emergency contact number",
            canonical="contact_person_phone_no",
            validator="phone_ph",
            anchors=("tel no", "telephone no", "contact no"),
            required=False,
            hint="e.g. 09171234567",
        ),
    ),
)


PHILSYS = DocumentSpec(
    id="philsys",
    label="Philippine National ID",
    description="PhilID / PhilSys card (Philippine Statistics Authority)",
    markers=("pambansang pagkakakilanlan", "philippine identification card"),
    guidance=(
        "Photograph the front flat and filling the frame. The back carries the "
        "sex, blood type, place of birth and the QR code, and the QR is worth "
        "capturing: it repeats most of the front in machine-readable form."
    ),
    # Bilingual labels, Filipino first, each printed *above* its value in one
    # left-aligned column — so every field anchors downward, as on the licence.
    # The anchor is the whole printed pair ("Apelyido/Last Name"): the slash is
    # stripped before matching, so it matches the card exactly, and the
    # English-only alternative catches a capture where OCR split the pair.
    fields=(
        FieldSpec(
            name="pcn",
            label="PhilSys card number",
            validator="philsys_pcn",
            # The card prints no label for it at all: it stands alone above the
            # photograph. Sixteen digits in four groups is a shape nothing else
            # on this card has, which is what makes self-anchoring safe here.
            self_anchored=True,
            hint="Sixteen digits, e.g. 1234-5678-9012-3456",
        ),
        FieldSpec(
            name="last_name",
            label="Last name",
            canonical="last_name",
            validator="name",
            direction="below",
            anchors=("apelyido/last name", "last name"),
        ),
        FieldSpec(
            name="given_names",
            label="Given names",
            canonical="first_name",
            validator="name",
            direction="below",
            anchors=("mga pangalan/given names", "given names"),
        ),
        FieldSpec(
            name="middle_name",
            label="Middle name",
            canonical="middle_name",
            validator="name",
            direction="below",
            anchors=("gitnang apelyido/middle name", "middle name"),
            # Not every holder has one, and the card leaves the line blank.
            required=False,
        ),
        FieldSpec(
            name="suffix",
            label="Suffix",
            canonical="suffix",
            validator="name",
            # Nothing to anchor to, by design: the card prints no suffix line.
            # The QR carries one, so the field exists to receive it — and with
            # no anchor it is the one declared field that can be absent from a
            # response rather than empty in it, which is what keeps the review
            # form from showing an input nothing could ever have filled.
            required=False,
            hint="JR, III — read from the QR code, not the print",
        ),
        FieldSpec(
            name="birthdate",
            label="Date of birth",
            canonical="date_of_birth",
            validator="birthdate",
            direction="below",
            anchors=("petsa ng kapanganakan/date of birth", "date of birth"),
            hint="The card spells the month: OCTOBER 23, 1996",
        ),
        FieldSpec(
            name="address",
            label="Address",
            canonical="address",
            validator="text",
            direction="below",
            # Printed across the foot of the card and wrapping onto a second
            # line on most of them.
            multiline=True,
            anchors=("tirahan/address", "address"),
            required=False,
        ),
    ),
    back_markers=("if found please return to the nearest psa office", "psa gov ph"),
    back_guidance=(
        "Now the back, same lighting, with the QR code fully inside the frame "
        "and unglared. Four more fields are printed there, and the QR repeats "
        "the name, birth date and card number the front carries."
    ),
    back_caption=(
        "The QR code is read as well as the print. Where it covers a field it "
        "is used in preference — it cannot be misread the way text can."
    ),
    back_fields=(
        FieldSpec(
            name="date_issued",
            label="Date of issue",
            validator="issue_date",
            direction="below",
            anchors=("araw ng pagkakaloob/date of issue", "date of issue"),
        ),
        FieldSpec(
            name="sex",
            label="Sex",
            canonical="gender",
            validator="sex",
            direction="below",
            anchors=("kasarian/sex", "sex"),
        ),
        FieldSpec(
            name="blood_type",
            label="Blood type",
            canonical="blood_type",
            validator="blood_type",
            direction="below",
            anchors=("uri ng dugo/blood type", "blood type"),
            required=False,
        ),
        FieldSpec(
            name="marital_status",
            label="Marital status",
            validator="marital_status",
            direction="below",
            anchors=("kalagayang sibil/marital status", "marital status"),
            # Optional on the card itself, not merely hard to read.
            required=False,
        ),
        FieldSpec(
            name="place_of_birth",
            label="Place of birth",
            canonical="place_of_birth",
            validator="text",
            direction="below",
            multiline=True,
            anchors=("lugar ng kapanganakan/place of birth", "place of birth"),
        ),
    ),
    # The back's QR code, unlike the licence's PDF417, is readable: plain JSON,
    # signed but not encrypted. See qr.py for what it carries and what it does
    # not.
    has_qr=True,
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
            canonical="last_name",
            validator="name",
            anchors=("surname", "last name", "apelyido", "family name"),
        ),
        FieldSpec(
            name="given_names",
            label="Given names",
            canonical="first_name",
            validator="name",
            anchors=("given names", "given name", "first name", "pangalan", "forenames"),
        ),
        FieldSpec(
            name="middle_name",
            label="Middle name",
            canonical="middle_name",
            validator="name",
            anchors=("middle name", "gitnang apelyido", "middle initial"),
            required=False,
        ),
        FieldSpec(
            name="birthdate",
            label="Date of birth",
            canonical="date_of_birth",
            validator="birthdate",
            anchors=("date of birth", "birthdate", "dob", "kapanganakan", "birth date"),
        ),
        FieldSpec(
            name="sex",
            label="Sex",
            canonical="gender",
            validator="sex",
            anchors=("sex", "gender", "kasarian"),
        ),
        FieldSpec(
            name="nationality",
            label="Nationality",
            canonical="nationality",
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
            canonical="address",
            validator="text",
            anchors=("address", "tirahan", "residence"),
            required=False,
        ),
    ),
)


# Order here is the order the picker offers them in: recognised types first,
# the fallback last.
DOCUMENTS: tuple[DocumentSpec, ...] = (PHILHEALTH, DRIVERS_LICENSE, PHILSYS, GENERIC)

DEFAULT_DOCUMENT_ID = GENERIC.id

_BY_ID: dict[str, DocumentSpec] = {doc.id: doc for doc in DOCUMENTS}


def get_document(document_id: str | None) -> DocumentSpec | None:
    """The spec for an id, or None. Callers decide what an unknown id means."""
    if document_id is None:
        return _BY_ID[DEFAULT_DOCUMENT_ID]
    return _BY_ID.get(document_id)


def document_ids() -> list[str]:
    return [doc.id for doc in DOCUMENTS]
