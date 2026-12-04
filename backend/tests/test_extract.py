"""Extraction tests built on synthetic blocks — deterministic, no OCR involved."""

from __future__ import annotations

from app.documents import (
    _CANONICAL_ALIASES,
    CANONICAL_ORDER,
    DOCUMENTS,
    DRIVERS_LICENSE,
    PHILHEALTH,
    PHILSYS,
    _canonical_rank,
)
from app.extract import extract_fields, merge_qr_fields
from app.qr import QrRead
from app.schemas import Box, ExtractedField, TextBlock
from app.validate import mrz_check_digit


def block(id_: str, text: str, x: float, y: float, w: float, h: float = 0.04, score=0.95):
    return TextBlock(
        id=id_,
        text=text,
        score=score,
        box=Box(
            x=x,
            y=y,
            w=w,
            h=h,
            polygon=[(x, y), (x + w, y), (x + w, y + h), (x, y + h)],
        ),
    )


def test_value_to_the_right_of_label_is_taken():
    blocks = [
        block("b0", "Surname", 0.05, 0.20, 0.12),
        block("b1", "DELA CRUZ", 0.25, 0.205, 0.20),
    ]
    fields = extract_fields(blocks).fields

    assert fields["surname"].value == "DELA CRUZ"
    assert fields["surname"].block_ids == ["b1"]
    assert fields["surname"].label_block_id == "b0"


def test_value_below_label_is_taken_when_nothing_is_to_the_right():
    blocks = [
        block("b0", "Date of Birth", 0.05, 0.20, 0.18),
        block("b1", "14/03/1990", 0.05, 0.25, 0.16),
    ]
    fields = extract_fields(blocks).fields
    assert fields["birthdate"].value == "1990-03-14"


def test_ocr_mangled_label_still_matches():
    """OCR reads 'Sumame' for 'Surname' often enough to matter."""
    blocks = [
        block("b0", "Sumame", 0.05, 0.20, 0.12),
        block("b1", "DELA CRUZ", 0.25, 0.205, 0.20),
    ]
    fields = extract_fields(blocks).fields
    assert fields["surname"].value == "DELA CRUZ"


def test_ocr_mangled_birthdate_label_still_matches():
    blocks = [
        block("b0", "Bmhdate", 0.05, 0.20, 0.14),
        block("b1", "14/03/1990", 0.30, 0.205, 0.16),
    ]
    fields = extract_fields(blocks).fields
    assert fields["birthdate"].value == "1990-03-14"


def test_similar_labels_are_not_confused():
    """'date of expiry' must not be adopted as the birthdate anchor."""
    blocks = [
        block("b0", "Date of Expiry", 0.05, 0.20, 0.18),
        block("b1", "14/03/2030", 0.30, 0.205, 0.16),
    ]
    fields = extract_fields(blocks).fields

    assert fields["expiry"].value == "2030-03-14"
    assert fields["birthdate"].value is None


def test_label_matching_ignores_missing_spaces():
    """PP-OCR frequently returns 'DateofBirth' with no spaces at all."""
    blocks = [
        block("b0", "DateofBirth", 0.05, 0.20, 0.18),
        block("b1", "14/03/1990", 0.30, 0.205, 0.16),
    ]
    fields = extract_fields(blocks).fields
    assert fields["birthdate"].value == "1990-03-14"


def test_inline_label_and_value_in_one_block():
    blocks = [block("b0", "SURNAME: DELA CRUZ", 0.05, 0.20, 0.35)]
    fields = extract_fields(blocks).fields

    assert fields["surname"].value == "DELA CRUZ"
    assert fields["surname"].block_ids == ["b0"]


def test_another_fields_label_is_never_used_as_a_value():
    blocks = [
        block("b0", "Surname", 0.05, 0.20, 0.12),
        block("b1", "Given Names", 0.25, 0.205, 0.16),
        block("b2", "DELA CRUZ", 0.50, 0.205, 0.20),
    ]
    fields = extract_fields(blocks).fields
    assert fields["surname"].value == "DELA CRUZ"


def test_invalid_candidate_yields_null_with_a_warning_not_a_guess():
    blocks = [
        block("b0", "Date of Birth", 0.05, 0.20, 0.18),
        block("b1", "NOT A DATE", 0.30, 0.205, 0.18),
    ]
    fields = extract_fields(blocks).fields

    assert fields["birthdate"].value is None
    assert fields["birthdate"].confidence == 0.0
    assert fields["birthdate"].warning


def test_missing_label_yields_null_with_a_warning():
    fields = extract_fields([block("b0", "SOMETHING ELSE", 0.05, 0.2, 0.2)]).fields

    assert fields["surname"].value is None
    assert "no label" in fields["surname"].warning


def test_every_configured_field_is_present_in_the_response():
    from app.documents import GENERIC

    fields = extract_fields([block("b0", "Surname", 0.05, 0.2, 0.12)]).fields
    assert list(fields) == [spec.name for spec in GENERIC.fields]


def test_far_away_block_is_not_adopted_as_a_value():
    blocks = [
        block("b0", "Surname", 0.05, 0.20, 0.12),
        block("b1", "DELA CRUZ", 0.85, 0.205, 0.14),  # beyond the right-gap limit
    ]
    fields = extract_fields(blocks).fields
    assert fields["surname"].value is None


# --- MRZ --------------------------------------------------------------------


def _td3() -> tuple[str, str]:
    line1 = "P<PHLDELA<CRUZ<<JUAN<ANTONIO<<<<<<<<<<<<<<<<".ljust(44, "<")
    number, dob, expiry, personal = "P1234567<", "900314", "300314", "".ljust(14, "<")
    line2 = (
        f"{number}{mrz_check_digit(number)}PHL"
        f"{dob}{mrz_check_digit(dob)}M"
        f"{expiry}{mrz_check_digit(expiry)}"
        f"{personal}{mrz_check_digit(personal)}"
    )
    line2 += str(mrz_check_digit(line2[0:10] + line2[13:20] + line2[21:43]))
    return line1, line2


def test_td3_mrz_is_parsed_and_beats_ocr():
    line1, line2 = _td3()
    blocks = [
        block("b0", "Surname", 0.05, 0.20, 0.12),
        block("b1", "WRONG NAME", 0.25, 0.205, 0.20),
        block("b2", line1, 0.05, 0.85, 0.90),
        block("b3", line2, 0.05, 0.91, 0.90),
    ]
    result = extract_fields(blocks)

    assert result.layout == "mrz_td3"
    fields = result.fields
    # MRZ is check-digit verified, so it wins over the label-anchored guess.
    assert fields["surname"].value == "DELA CRUZ"
    assert fields["surname"].source == "mrz"
    assert fields["given_names"].value == "JUAN ANTONIO"
    assert fields["birthdate"].value == "1990-03-14"
    assert fields["expiry"].value == "2030-03-14"
    assert fields["id_number"].value == "P1234567"
    assert fields["nationality"].value == "PHL"
    assert fields["sex"].value == "M"


def test_mrz_field_failing_its_check_digit_returns_null():
    line1, line2 = _td3()
    corrupted = line2[:19] + ("8" if line2[19] != "8" else "7") + line2[20:]

    result = extract_fields(
        [
            block("b0", line1, 0.05, 0.85, 0.90),
            block("b1", corrupted, 0.05, 0.91, 0.90),
        ]
    )

    assert result.layout == "mrz_td3"
    fields = result.fields
    assert fields["birthdate"].value is None
    assert "check digit" in fields["birthdate"].warning


def test_mrz_failure_falls_back_to_label_anchored_ocr():
    line1, line2 = _td3()
    corrupted = line2[:19] + ("8" if line2[19] != "8" else "7") + line2[20:]

    fields = extract_fields(
        [
            block("b0", "Date of Birth", 0.05, 0.20, 0.18),
            block("b1", "14/03/1990", 0.30, 0.205, 0.16),
            block("b2", line1, 0.05, 0.85, 0.90),
            block("b3", corrupted, 0.05, 0.91, 0.90),
        ]
    ).fields

    assert fields["birthdate"].value == "1990-03-14"
    assert fields["birthdate"].source == "ocr"


# --- document types ---------------------------------------------------------


def _philhealth_card() -> list[TextBlock]:
    return [
        block("b0", "PHILHEALTH", 0.05, 0.04, 0.30),
        block("b1", "PHILIPPINE HEALTH INSURANCE CORPORATION", 0.05, 0.09, 0.70),
        block("b2", "PhilHealth Identification Number", 0.05, 0.30, 0.34),
        block("b3", "12-345678901-2", 0.42, 0.305, 0.24),
        block("b4", "Name", 0.05, 0.40, 0.08),
        block("b5", "DELA CRUZ, JUAN ANTONIO", 0.18, 0.405, 0.40),
        block("b6", "Date of Birth", 0.05, 0.50, 0.18),
        block("b7", "14/03/1990", 0.30, 0.505, 0.16),
        block("b8", "Address", 0.05, 0.60, 0.12),
        block("b9", "12 MABINI ST, QUEZON CITY", 0.22, 0.605, 0.44),
    ]


def test_philhealth_card_extracts_its_own_fields():
    result = extract_fields(_philhealth_card(), PHILHEALTH)
    fields = result.fields

    assert fields["philhealth_pin"].value == "12-345678901-2"
    assert fields["full_name"].value == "DELA CRUZ, JUAN ANTONIO"
    assert fields["birthdate"].value == "1990-03-14"
    assert fields["address"].value == "12 MABINI ST, QUEZON CITY"
    assert result.notes == []


def test_declared_type_decides_which_fields_exist():
    """The response carries exactly the declared type's fields, in its order."""
    result = extract_fields(_philhealth_card(), PHILHEALTH)

    assert list(result.fields) == [spec.name for spec in PHILHEALTH.fields]
    # Present on the generic table, deliberately absent here.
    assert "surname" not in result.fields
    assert "nationality" not in result.fields


def test_pin_is_canonicalised_regardless_of_how_the_card_grouped_it():
    blocks = [
        block("b0", "PHILHEALTH", 0.05, 0.04, 0.30),
        block("b1", "PIN", 0.05, 0.30, 0.06),
        block("b2", "12 3456 78901 2", 0.14, 0.305, 0.28),
    ]
    fields = extract_fields(blocks, PHILHEALTH).fields
    assert fields["philhealth_pin"].value == "12-345678901-2"


def test_a_wrong_length_number_is_null_not_a_guess():
    """The generic id_number validator would happily accept this."""
    blocks = [
        block("b0", "PHILHEALTH", 0.05, 0.04, 0.30),
        block("b1", "PhilHealth Identification Number", 0.05, 0.30, 0.34),
        block("b2", "12-3456-789", 0.42, 0.305, 0.20),
    ]
    fields = extract_fields(blocks, PHILHEALTH).fields

    assert fields["philhealth_pin"].value is None
    assert "12 digits" in fields["philhealth_pin"].warning


def test_missing_marker_is_noted_but_does_not_stop_extraction():
    blocks = [
        block("b0", "Name", 0.05, 0.40, 0.08),
        block("b1", "DELA CRUZ, JUAN", 0.18, 0.405, 0.30),
    ]
    result = extract_fields(blocks, PHILHEALTH)

    assert result.notes == ["document_marker_missing"]
    assert result.fields["full_name"].value == "DELA CRUZ, JUAN"


def test_ocr_mangled_marker_still_counts_as_present():
    """The header is stylised, so it is read imperfectly more often than not."""
    blocks = [
        block("b0", "PhiIHealth", 0.05, 0.04, 0.30),
        block("b1", "Name", 0.05, 0.40, 0.08),
        block("b2", "DELA CRUZ, JUAN", 0.18, 0.405, 0.30),
    ]
    assert extract_fields(blocks, PHILHEALTH).notes == []


def test_mrz_is_ignored_on_a_type_that_carries_none():
    line1, line2 = _td3()
    blocks = [
        *_philhealth_card(),
        block("c0", line1, 0.05, 0.85, 0.90),
        block("c1", line2, 0.05, 0.91, 0.90),
    ]
    result = extract_fields(blocks, PHILHEALTH)

    assert not result.layout.startswith("mrz")
    assert result.fields["birthdate"].source == "ocr"


def test_optional_fields_are_declared_as_optional():
    """The review form uses this to avoid flagging a blank the card lacks."""
    optional = {spec.name for spec in PHILHEALTH.fields if not spec.required}
    assert optional == {"address"}


# --- stacked layout (label-free cards) --------------------------------------


def _stacked_card() -> list[TextBlock]:
    """The current PhilHealth card: no field labels, just a column of values."""
    return [
        block("h0", "REPUBLIC OF THE PHILIPPINES", 0.11, 0.08, 0.35),
        block("h1", "Philippine Health Insurance Corporation", 0.11, 0.11, 0.36),
        block("h2", "PhilHealth", 0.78, 0.07, 0.16),
        block("s0", "18-201579227-3", 0.43, 0.30, 0.34, 0.05),
        block("s1", "RUBIO, KITTS REY MATABARAN", 0.43, 0.375, 0.42),
        block("s2", "MAY 10, 2001 - MALE", 0.43, 0.43, 0.24),
        block("s3", "PUROK 3, LOWER LIBAS, TAGANA-AN, SURIGAO", 0.43, 0.475, 0.55),
        block("s4", "DEL NORTE - 8403", 0.43, 0.52, 0.20),
        block("x0", "Signature", 0.17, 0.90, 0.09),
    ]


def test_label_free_card_is_read_from_its_value_stack():
    result = extract_fields(_stacked_card(), PHILHEALTH)
    fields = result.fields

    assert result.layout == "stacked"
    assert fields["philhealth_pin"].value == "18-201579227-3"
    assert fields["full_name"].value == "RUBIO, KITTS REY MATABARAN"
    assert fields["birthdate"].value == "2001-05-10"
    assert fields["sex"].value == "M"
    # The address wraps, so the rest of the stack belongs to it.
    assert fields["address"].value == (
        "PUROK 3, LOWER LIBAS, TAGANA-AN, SURIGAO DEL NORTE - 8403"
    )


def test_one_printed_line_can_carry_two_fields():
    """The card prints "MAY 10, 2001 - MALE" as a single line."""
    fields = extract_fields(_stacked_card(), PHILHEALTH).fields

    assert fields["birthdate"].value == "2001-05-10"
    assert fields["sex"].value == "M"
    # Both cite the same block, which is what the overlay needs to highlight.
    assert fields["birthdate"].block_ids == fields["sex"].block_ids == ["s2"]


def test_a_line_split_across_blocks_is_reassembled():
    """OCR splits a printed line wherever the spacing widens."""
    blocks = [b for b in _stacked_card() if b.id != "s2"] + [
        block("s2a", "MAY 10, 2001", 0.43, 0.43, 0.15),
        block("s2b", "- MALE", 0.60, 0.431, 0.07),
    ]
    fields = extract_fields(blocks, PHILHEALTH).fields

    assert fields["birthdate"].value == "2001-05-10"
    assert fields["sex"].value == "M"


def test_a_block_beside_the_stack_does_not_join_its_lines():
    """A photo placeholder level with the address must not derail the column.

    Grouping blocks into lines globally would merge the two, and the merged
    line's left edge would then fall outside the column entirely.
    """
    blocks = [*_stacked_card(), block("p0", "PHOTO", 0.17, 0.478, 0.09)]
    fields = extract_fields(blocks, PHILHEALTH).fields

    assert fields["address"].value == (
        "PUROK 3, LOWER LIBAS, TAGANA-AN, SURIGAO DEL NORTE - 8403"
    )


def test_the_issuer_header_is_never_part_of_the_stack():
    """Nothing above the anchor is considered, whatever its left edge."""
    blocks = [*_stacked_card(), block("h3", "MEMBER COPY", 0.43, 0.20, 0.18)]
    fields = extract_fields(blocks, PHILHEALTH).fields

    assert fields["full_name"].value == "RUBIO, KITTS REY MATABARAN"


def test_a_misread_digit_in_the_anchor_still_finds_the_stack():
    """The PIN's own validator repairs O/I/S/B, so the anchor survives them."""
    blocks = [b for b in _stacked_card() if b.id != "s0"] + [
        block("s0", "1B-2O1579227-3", 0.43, 0.30, 0.34, 0.05)
    ]
    fields = extract_fields(blocks, PHILHEALTH).fields

    assert fields["philhealth_pin"].value == "18-201579227-3"
    # A repaired anchor is worth less than a clean one.
    assert fields["philhealth_pin"].confidence < 0.95
    assert fields["full_name"].value == "RUBIO, KITTS REY MATABARAN"


def test_without_the_anchor_every_placed_field_says_why():
    blocks = [b for b in _stacked_card() if b.id != "s0"]
    fields = extract_fields(blocks, PHILHEALTH).fields

    assert fields["philhealth_pin"].value is None
    assert "was found on the card" in fields["philhealth_pin"].warning
    # The stack hangs off the anchor, so its absence explains every other blank.
    assert "anchors every other value" in fields["full_name"].warning


def test_a_labelled_card_still_works_through_the_label_fallback():
    """The older labelled PIC design is still in circulation."""
    result = extract_fields(_philhealth_card(), PHILHEALTH)

    assert result.fields["full_name"].value == "DELA CRUZ, JUAN ANTONIO"
    assert result.fields["birthdate"].value == "1990-03-14"


def test_stacked_values_carry_no_label_block():
    """There is no label to highlight, so the overlay must not claim one."""
    fields = extract_fields(_stacked_card(), PHILHEALTH).fields

    assert fields["full_name"].label_block_id is None
    assert fields["full_name"].block_ids == ["s1"]


# --- driver's licence: labels printed above their values --------------------

# The licence's geometry, at the proportions a photographed card actually has.
# Its labels come in rows of up to five with the values on the line beneath, so
# these coordinates are the thing under test — anchoring rightward from
# "Nationality" lands on "Sex", the next label along.
_LICENCE_ROWS = (
    ("Last Name, First Name, Middle Name", 0.345, 0.360, 0.300, 0.020),
    ("DELA CRUZ, JUAN ANTONIO REYES", 0.345, 0.390, 0.455, 0.030),
    ("Nationality", 0.345, 0.437, 0.090, 0.020),
    ("Sex", 0.470, 0.437, 0.030, 0.020),
    ("Date of Birth", 0.545, 0.437, 0.100, 0.020),
    ("Weight (kg)", 0.710, 0.437, 0.090, 0.020),
    ("Height(m)", 0.840, 0.437, 0.080, 0.020),
    ("PHL", 0.345, 0.473, 0.050, 0.024),
    ("M", 0.475, 0.473, 0.015, 0.024),
    ("1990/03/14", 0.545, 0.473, 0.105, 0.024),
    ("68", 0.720, 0.473, 0.025, 0.024),
    ("1.72", 0.840, 0.473, 0.055, 0.024),
    ("Address", 0.345, 0.520, 0.060, 0.020),
    ("123 MABINI ST, BARANGAY SAN ROQUE,", 0.345, 0.553, 0.560, 0.027),
    ("QUEZON CITY, METRO MANILA, 1109", 0.345, 0.590, 0.520, 0.027),
    ("License No.", 0.345, 0.623, 0.105, 0.020),
    ("Expiration Date", 0.570, 0.623, 0.130, 0.020),
    ("Agency Code", 0.750, 0.623, 0.110, 0.020),
    ("N02-24-123456", 0.345, 0.650, 0.190, 0.026),
    ("2028/03/14", 0.570, 0.650, 0.130, 0.026),
    ("N02", 0.790, 0.650, 0.040, 0.026),
    ("Blood Type", 0.345, 0.690, 0.095, 0.020),
    ("Eyes Color", 0.500, 0.690, 0.095, 0.020),
    ("O+", 0.345, 0.717, 0.040, 0.026),
    ("BLACK", 0.500, 0.717, 0.090, 0.026),
    ("DL Codes", 0.345, 0.763, 0.080, 0.020),
    ("Conditions", 0.500, 0.763, 0.095, 0.020),
    ("A,A1,B,B1,B2", 0.345, 0.790, 0.140, 0.026),
    ("NONE", 0.500, 0.790, 0.060, 0.026),
)


def licence_blocks(*, extra=(), drop=()):
    rows = [row for row in _LICENCE_ROWS if row[0] not in drop]
    rows.extend(extra)
    return [block(f"l{i}", text, x, y, w, h) for i, (text, x, y, w, h) in enumerate(rows)]


def test_licence_reads_every_field_off_the_rows_below_its_labels():
    fields = extract_fields(licence_blocks(), DRIVERS_LICENSE).fields

    assert fields["last_name"].value == "DELA CRUZ"
    assert fields["first_name"].value == "JUAN ANTONIO"
    assert fields["middle_name"].value == "REYES"
    assert fields["nationality"].value == "PHL"
    assert fields["sex"].value == "M"
    assert fields["birthdate"].value == "1990-03-14"
    assert fields["weight_kg"].value == "68"
    assert fields["height_cm"].value == "172"
    assert fields["license_no"].value == "N02-24-123456"
    assert fields["expiry"].value == "2028-03-14"
    assert fields["agency_code"].value == "N02"
    assert fields["blood_type"].value == "O+"
    assert fields["eyes_color"].value == "BLACK"
    assert fields["dl_codes"].value == "A,A1,B,B1,B2"
    assert fields["conditions"].value == "NONE"


def test_licence_label_does_not_adopt_the_next_label_on_its_row():
    """"Sex" sits to the right of "Nationality"; "M" sits under it."""
    fields = extract_fields(licence_blocks(), DRIVERS_LICENSE).fields

    nationality = fields["nationality"]
    assert nationality.value == "PHL"
    # The block it came from is the one on the line below, not the row's next
    # label and not that label's value.
    assert len(nationality.block_ids) == 1


def test_licence_address_keeps_the_line_it_wraps_onto():
    address = extract_fields(licence_blocks(), DRIVERS_LICENSE).fields["address"]

    assert address.value is not None
    assert "MABINI" in address.value
    assert "1109" in address.value
    assert len(address.block_ids) == 2


def test_licence_address_stops_at_the_next_label():
    """The wrap must not run on into the licence number below it."""
    address = extract_fields(licence_blocks(), DRIVERS_LICENSE).fields["address"]

    assert "N02-24-123456" not in address.value
    assert "EXPIRATION" not in address.value


def test_licence_conditions_value_is_not_mistaken_for_a_label():
    """NONE scores 75 against "name" — which is why "name" is not an anchor here.

    Were it one, the conditions value would be filtered out as another field's
    label and the field would come back empty.
    """
    fields = extract_fields(licence_blocks(), DRIVERS_LICENSE).fields
    assert fields["conditions"].value == "NONE"


def test_merged_label_row_yields_nothing_rather_than_the_rest_of_the_row():
    """PP-OCR occasionally returns a whole label row as one block.

    Matching "Nationality" at the head of it would leave "Sex Date of Birth
    Weight (kg) Height(m)" standing as the value — and that passes a name
    validator. Empty is the only acceptable answer.
    """
    merged = (
        ("Nationality Sex Date of Birth Weight (kg) Height(m)",
         0.345, 0.437, 0.575, 0.020),
        ("PHL M 1990/03/14 68 1.72", 0.345, 0.473, 0.550, 0.024),
    )
    fields = extract_fields(
        licence_blocks(
            extra=merged,
            drop={"Nationality", "Sex", "Date of Birth", "Weight (kg)",
                  "Height(m)", "PHL", "M", "1990/03/14", "68", "1.72"},
        ),
        DRIVERS_LICENSE,
    ).fields

    for name in ("nationality", "sex", "birthdate", "weight_kg", "height_cm"):
        assert fields[name].value is None, name
        assert fields[name].warning


def test_licence_field_table_is_bounded_to_the_licence():
    result = extract_fields(licence_blocks(), DRIVERS_LICENSE)

    assert list(result.fields) == [
        f.name for f in DRIVERS_LICENSE.fields if not f.split_name
    ]
    # The generic table's names are not this card's.
    assert "surname" not in result.fields
    assert "id_number" not in result.fields


# --- the licence's name line, split -----------------------------------------


def _licence_name(text: str):
    blocks = licence_blocks(
        drop={"DELA CRUZ, JUAN ANTONIO REYES"},
        extra=((text, 0.345, 0.390, 0.455, 0.030),),
    )
    return extract_fields(blocks, DRIVERS_LICENSE).fields


def test_licence_name_line_is_answered_as_its_parts_not_whole():
    """The parts are the record; the whole line would go stale on an edit."""
    fields = _licence_name("RUBIO, KITTS REY MATABARAN")

    assert "full_name" not in fields
    assert fields["last_name"].value == "RUBIO"
    assert fields["first_name"].value == "KITTS REY"
    assert fields["middle_name"].value == "MATABARAN"
    # All three point at the line they came from, for the review overlay.
    assert fields["last_name"].block_ids == fields["first_name"].block_ids


def test_licence_surname_is_a_read_but_the_middle_name_is_a_flagged_guess():
    fields = _licence_name("RUBIO, KITTS REY MATABARAN")

    # The comma is printed, so the surname is as trustworthy as the read.
    assert fields["last_name"].warning is None
    assert fields["last_name"].confidence > 0.85
    # Nothing marks where the middle name begins, so the split is held under
    # the review threshold whatever the OCR score was.
    for name in ("first_name", "middle_name"):
        assert fields[name].confidence < 0.85, name
        assert "guessed" in fields[name].warning, name


def test_licence_name_without_a_comma_is_not_split_at_all():
    """Without the comma there is no read of the surname, only a guess."""
    fields = _licence_name("RUBIO KITTS REY MATABARAN")

    for name in ("last_name", "first_name", "middle_name"):
        assert fields[name].value is None, name
        # The read survives in the warning, so the reviewer can still type it.
        assert "RUBIO KITTS REY MATABARAN" in fields[name].warning, name


def test_licence_name_with_one_given_word_leaves_the_middle_name_blank():
    """OCR runs bold set words together, so one word may really be two."""
    fields = _licence_name("RUBIO,KITTSREYMATABARAN")

    assert fields["last_name"].value == "RUBIO"
    assert fields["first_name"].value == "KITTSREYMATABARAN"
    assert fields["first_name"].confidence < 0.85
    assert "run it into this one" in fields["first_name"].warning
    assert fields["middle_name"].value is None


def test_licence_name_parts_are_blank_when_the_line_is_not_found():
    fields = extract_fields(
        licence_blocks(drop={"DELA CRUZ, JUAN ANTONIO REYES"}), DRIVERS_LICENSE
    ).fields

    for name in ("last_name", "first_name", "middle_name"):
        assert fields[name].value is None, name
        assert fields[name].warning, name


# --- the back of the licence ------------------------------------------------

# The back's own geometry. Two things here are not on the front: the serial
# number is labelled upright while the donor and emergency blocks are printed
# sideways, and OCR returns those as one "LABEL: VALUE" block each — which is
# why they are read inline rather than by any geometry.
_BACK_ROWS = (
    ("I. DL CODES", 0.240, 0.170, 0.120, 0.022),
    ("A MOTORCYCLE", 0.240, 0.195, 0.150, 0.020),
    ("BE TRAILERS 3500KGS", 0.240, 0.320, 0.200, 0.020),
    ("II.CONDITIONS:", 0.240, 0.380, 0.140, 0.022),
    ("1.WEAR CORRECTIVE LENSES", 0.250, 0.410, 0.230, 0.020),
    ("Serial Number", 0.700, 0.410, 0.130, 0.022),
    ("512340987", 0.700, 0.450, 0.120, 0.028),
    # Rotated text: tall, narrow boxes down the left edge, each carrying its
    # own label.
    ("III ORGAN DONATION:", 0.040, 0.610, 0.022, 0.160),
    ("I WILL NOT DONATE ANY ORGAN", 0.060, 0.480, 0.022, 0.230),
    ("IV.IN CASE OF EMERGENCY NOTIFY:", 0.090, 0.450, 0.022, 0.260),
    ("NAME:MARIA S DELA CRUZ", 0.120, 0.540, 0.022, 0.200),
    ("ADDRESS:123 MABINI ST QUEZON CITY", 0.150, 0.410, 0.022, 0.300),
    ("TEL.NO.:09171234567", 0.180, 0.570, 0.022, 0.180),
)


def back_blocks(*, extra=(), drop=()):
    rows = [row for row in _BACK_ROWS if row[0] not in drop]
    rows.extend(extra)
    return [block(f"k{i}", t, x, y, w, h) for i, (t, x, y, w, h) in enumerate(rows)]


def test_back_reads_the_fields_the_holder_actually_owns():
    fields = extract_fields(back_blocks(), DRIVERS_LICENSE, side="back").fields

    assert fields["serial_number"].value == "512340987"
    assert fields["organ_donation"].value == "WILL NOT DONATE"
    assert fields["emergency_name"].value == "MARIA S DELA CRUZ"
    assert fields["emergency_address"].value == "123 MABINI ST QUEZON CITY"
    assert fields["emergency_phone"].value == "09171234567"


def test_back_carries_only_the_back_fields():
    result = extract_fields(back_blocks(), DRIVERS_LICENSE, side="back")

    assert list(result.fields) == [f.name for f in DRIVERS_LICENSE.back_fields]
    # The front's table is not consulted for this capture at all.
    assert "license_no" not in result.fields
    assert "full_name" not in result.fields


def test_organ_donation_is_found_with_no_label_at_all():
    """Its heading is rotated away from it, so nothing anchors by geometry.

    Dropping the heading entirely must change nothing — the line is found by
    its own wording.
    """
    fields = extract_fields(
        back_blocks(drop={"III ORGAN DONATION:"}), DRIVERS_LICENSE, side="back"
    ).fields
    assert fields["organ_donation"].value == "WILL NOT DONATE"


def test_legend_text_is_not_mistaken_for_the_donor_line():
    """Most of the back is boilerplate; only one line mentions donating."""
    donation = extract_fields(
        back_blocks(drop={"I WILL NOT DONATE ANY ORGAN"}),
        DRIVERS_LICENSE,
        side="back",
    ).fields["organ_donation"]

    assert donation.value is None
    assert donation.warning


def test_each_face_has_its_own_label_vocabulary():
    """The back's "NAME:" must not reach across to the front.

    "NONE" — the Conditions value on the front — scores 75 against the anchor
    "name", over the 74 threshold. Were the two faces' labels pooled, the
    front's value would be filtered away as a label belonging to the back.
    """
    assert "name" in DRIVERS_LICENSE.anchor_vocabulary("back")
    assert "name" not in DRIVERS_LICENSE.anchor_vocabulary("front")

    front = extract_fields(licence_blocks(), DRIVERS_LICENSE, side="front").fields
    assert front["conditions"].value == "NONE"


def test_no_field_name_is_used_on_both_faces():
    """Both faces merge into one field map, so the names have to be distinct."""
    for document in DOCUMENTS:
        names = [spec.name for spec in document.all_fields()]
        assert len(names) == len(set(names)), document.id


def test_every_type_answers_in_the_canonical_order():
    """One order for every card, limited to the slots that card fills.

    The guard a new type needs: the catalog, the review form and the response
    all render `ordered_fields()`, so a type added with a slot misspelled or
    claimed twice would quietly answer in a shape nothing else uses.
    """
    for document in DOCUMENTS:
        ordered = document.ordered_fields()

        ranks = [_canonical_rank(spec) for spec in ordered]
        assert ranks == sorted(ranks), document.id

        slots = [spec.canonical for spec in ordered if spec.canonical]
        # Every slot named is one the order actually has, and no two fields on
        # a card claim the same one.
        assert all(
            _CANONICAL_ALIASES.get(slot, slot) in CANONICAL_ORDER for slot in slots
        ), document.id
        assert len(slots) == len(set(slots)), document.id

        # What the card carries that the order has no slot for is kept, after
        # the canonical block, in the order the card prints it.
        extras = [spec.name for spec in ordered if spec.canonical is None]
        printed = [
            spec.name for spec in document.all_fields() if spec.canonical is None
        ]
        assert extras == printed, document.id

        # Nothing is lost on the way: the answer carries every declared field
        # but a name line that is answered as its parts instead.
        assert {spec.name for spec in ordered} == {
            spec.name for spec in document.all_fields() if not spec.split_name
        }, document.id


def test_merged_licence_and_expiry_block_is_split_by_pattern():
    """A real capture returns these two as one block — they share a line.

    Without the pattern both fields come back empty: the licence validator
    rejects the pair, and so does the date validator.
    """
    merged = (("K07-24-001409 2028/10/23", 0.345, 0.650, 0.372, 0.026),)
    fields = extract_fields(
        licence_blocks(
            extra=merged, drop={"N02-24-123456", "2028/03/14"}
        ),
        DRIVERS_LICENSE,
    ).fields

    assert fields["license_no"].value == "K07-24-001409"
    assert fields["expiry"].value == "2028-10-23"


def test_a_pattern_never_costs_a_field_it_would_have_read():
    """An unmatched pattern falls through to the whole candidate."""
    fields = extract_fields(
        licence_blocks(
            extra=(("14 March 1990", 0.545, 0.473, 0.140, 0.024),),
            drop={"1990/03/14"},
        ),
        DRIVERS_LICENSE,
    ).fields

    assert fields["birthdate"].value == "1990-03-14"


# --- the national ID, and the QR code on its back ----------------------------


def _philsys_front_blocks():
    """The front's column: a bilingual label, its value under it, repeating."""
    return [
        block("b0", "3921-4408-7716-2085", 0.07, 0.24, 0.35, 0.06),
        block("b1", "Apelyido/Last Name", 0.40, 0.30, 0.16, 0.03),
        block("b2", "DELA CRUZ", 0.40, 0.35, 0.16, 0.045),
        block("b3", "Mga Pangalan/Given Names", 0.40, 0.42, 0.23, 0.03),
        block("b4", "JUAN ANTONIO", 0.40, 0.47, 0.21, 0.045),
        block("b5", "Gitnang Apelyido/Middle Name", 0.40, 0.54, 0.25, 0.03),
        block("b6", "REYES", 0.40, 0.59, 0.10, 0.045),
        block("b7", "Petsa ng Kapanganakan/Date of Birth", 0.40, 0.66, 0.30, 0.03),
        block("b8", "MARCH 14, 1990", 0.40, 0.71, 0.22, 0.045),
    ]


def test_the_national_id_anchors_downward_through_its_bilingual_labels():
    fields = extract_fields(_philsys_front_blocks(), PHILSYS).fields

    assert fields["last_name"].value == "DELA CRUZ"
    assert fields["given_names"].value == "JUAN ANTONIO"
    assert fields["middle_name"].value == "REYES"
    assert fields["birthdate"].value == "1990-03-14"


def test_the_card_number_is_found_without_a_label():
    """It is printed alone above the photograph — there is no label to anchor to.

    Sixteen digits in four groups is a shape nothing else on the card has, which
    is what makes finding it by its own format safe here.
    """
    fields = extract_fields(_philsys_front_blocks(), PHILSYS).fields

    assert fields["pcn"].value == "3921-4408-7716-2085"
    assert fields["pcn"].label_block_id is None


def test_a_national_id_label_is_never_read_as_its_neighbour_s_value():
    """"Last Name" and "Middle Name" are one word apart and stacked together."""
    fields = extract_fields(_philsys_front_blocks(), PHILSYS).fields

    assert "MIDDLE" not in (fields["last_name"].value or "")
    assert "GITNANG" not in (fields["middle_name"].value or "")


def _read(**values):
    return QrRead(values=values, raw={}, signed=True)


def test_the_qr_fills_fields_from_the_other_capture():
    """The point of reading it: it is on the back and speaks about the front."""
    fields = {}

    notes = merge_qr_fields(fields, _read(pcn="3921440877162085"), PHILSYS)

    assert fields["pcn"].value == "3921-4408-7716-2085"
    assert fields["pcn"].source == "barcode"
    assert notes == ["qr_read"]


def test_the_qr_outranks_the_print_and_says_when_they_differ():
    fields = {
        "last_name": ExtractedField(value="DELA CRVZ", confidence=0.8, source="ocr")
    }

    notes = merge_qr_fields(fields, _read(last_name="DELA CRUZ"), PHILSYS)

    assert fields["last_name"].value == "DELA CRUZ"
    assert fields["last_name"].source == "barcode"
    # The reviewer is told what the card itself says, not just that something
    # disagreed.
    assert fields["last_name"].warning == 'the printed value reads "DELA CRVZ"'
    assert "qr_disagrees_with_print" in notes


def test_dropped_spaces_are_not_reported_as_a_disagreement():
    """PP-OCR drops the spaces inside bold set text; the card did not.

    Flagging this would fire on nearly every genuine scan and teach the reviewer
    to ignore the one warning here worth reading.
    """
    fields = {
        "last_name": ExtractedField(value="DELACRUZ", confidence=0.9, source="ocr")
    }

    notes = merge_qr_fields(fields, _read(last_name="DELA CRUZ"), PHILSYS)

    assert fields["last_name"].value == "DELA CRUZ"
    assert fields["last_name"].warning is None
    assert notes == ["qr_read"]


def test_a_payload_value_goes_through_the_same_validator_as_the_print():
    """A QR is not a licence to skip validation — only to skip guessing."""
    fields = {}

    merge_qr_fields(fields, _read(sex="MALE", birthdate="1990-03-14"), PHILSYS)

    assert fields["sex"].value == "M"
    assert fields["birthdate"].value == "1990-03-14"


def test_an_invalid_payload_value_never_displaces_a_printed_one():
    fields = {
        "pcn": ExtractedField(
            value="3921-4408-7716-2085", confidence=0.9, source="ocr"
        )
    }

    notes = merge_qr_fields(fields, _read(pcn="not-a-number"), PHILSYS)

    assert fields["pcn"].value == "3921-4408-7716-2085"
    assert fields["pcn"].source == "ocr"
    assert "qr_value_rejected" in notes


def test_a_payload_key_this_type_does_not_declare_is_dropped():
    fields = {}

    merge_qr_fields(fields, _read(licence_no="N02-24-123456"), PHILSYS)

    assert fields == {}


def test_an_unread_qr_leaves_the_printed_fields_alone():
    fields = {"pcn": ExtractedField(value="3921-4408-7716-2085", source="ocr")}

    notes = merge_qr_fields(fields, QrRead(note="qr_not_found"), PHILSYS)

    assert fields["pcn"].source == "ocr"
    assert notes == ["qr_not_found"]
