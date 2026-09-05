"""Extraction tests built on synthetic blocks — deterministic, no OCR involved."""

from __future__ import annotations

from app.documents import PHILHEALTH
from app.extract import extract_fields
from app.schemas import Box, TextBlock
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
