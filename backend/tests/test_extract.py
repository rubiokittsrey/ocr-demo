"""Extraction tests built on synthetic blocks — deterministic, no OCR involved."""

from __future__ import annotations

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
    fields, _ = extract_fields(blocks)

    assert fields["surname"].value == "DELA CRUZ"
    assert fields["surname"].block_ids == ["b1"]
    assert fields["surname"].label_block_id == "b0"


def test_value_below_label_is_taken_when_nothing_is_to_the_right():
    blocks = [
        block("b0", "Date of Birth", 0.05, 0.20, 0.18),
        block("b1", "14/03/1990", 0.05, 0.25, 0.16),
    ]
    fields, _ = extract_fields(blocks)
    assert fields["birthdate"].value == "1990-03-14"


def test_ocr_mangled_label_still_matches():
    """OCR reads 'Sumame' for 'Surname' often enough to matter."""
    blocks = [
        block("b0", "Sumame", 0.05, 0.20, 0.12),
        block("b1", "DELA CRUZ", 0.25, 0.205, 0.20),
    ]
    fields, _ = extract_fields(blocks)
    assert fields["surname"].value == "DELA CRUZ"


def test_ocr_mangled_birthdate_label_still_matches():
    blocks = [
        block("b0", "Bmhdate", 0.05, 0.20, 0.14),
        block("b1", "14/03/1990", 0.30, 0.205, 0.16),
    ]
    fields, _ = extract_fields(blocks)
    assert fields["birthdate"].value == "1990-03-14"


def test_similar_labels_are_not_confused():
    """'date of expiry' must not be adopted as the birthdate anchor."""
    blocks = [
        block("b0", "Date of Expiry", 0.05, 0.20, 0.18),
        block("b1", "14/03/2030", 0.30, 0.205, 0.16),
    ]
    fields, _ = extract_fields(blocks)

    assert fields["expiry"].value == "2030-03-14"
    assert fields["birthdate"].value is None


def test_label_matching_ignores_missing_spaces():
    """PP-OCR frequently returns 'DateofBirth' with no spaces at all."""
    blocks = [
        block("b0", "DateofBirth", 0.05, 0.20, 0.18),
        block("b1", "14/03/1990", 0.30, 0.205, 0.16),
    ]
    fields, _ = extract_fields(blocks)
    assert fields["birthdate"].value == "1990-03-14"


def test_inline_label_and_value_in_one_block():
    blocks = [block("b0", "SURNAME: DELA CRUZ", 0.05, 0.20, 0.35)]
    fields, _ = extract_fields(blocks)

    assert fields["surname"].value == "DELA CRUZ"
    assert fields["surname"].block_ids == ["b0"]


def test_another_fields_label_is_never_used_as_a_value():
    blocks = [
        block("b0", "Surname", 0.05, 0.20, 0.12),
        block("b1", "Given Names", 0.25, 0.205, 0.16),
        block("b2", "DELA CRUZ", 0.50, 0.205, 0.20),
    ]
    fields, _ = extract_fields(blocks)
    assert fields["surname"].value == "DELA CRUZ"


def test_invalid_candidate_yields_null_with_a_warning_not_a_guess():
    blocks = [
        block("b0", "Date of Birth", 0.05, 0.20, 0.18),
        block("b1", "NOT A DATE", 0.30, 0.205, 0.18),
    ]
    fields, _ = extract_fields(blocks)

    assert fields["birthdate"].value is None
    assert fields["birthdate"].confidence == 0.0
    assert fields["birthdate"].warning


def test_missing_label_yields_null_with_a_warning():
    fields, _ = extract_fields([block("b0", "SOMETHING ELSE", 0.05, 0.2, 0.2)])

    assert fields["surname"].value is None
    assert "no label" in fields["surname"].warning


def test_every_configured_field_is_present_in_the_response():
    from app.extract import FIELD_ANCHORS

    fields, _ = extract_fields([block("b0", "Surname", 0.05, 0.2, 0.12)])
    assert set(fields) == set(FIELD_ANCHORS)


def test_far_away_block_is_not_adopted_as_a_value():
    blocks = [
        block("b0", "Surname", 0.05, 0.20, 0.12),
        block("b1", "DELA CRUZ", 0.85, 0.205, 0.14),  # beyond the right-gap limit
    ]
    fields, _ = extract_fields(blocks)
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
    fields, doc_type = extract_fields(blocks)

    assert doc_type == "mrz_td3"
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

    fields, doc_type = extract_fields(
        [
            block("b0", line1, 0.05, 0.85, 0.90),
            block("b1", corrupted, 0.05, 0.91, 0.90),
        ]
    )

    assert doc_type == "mrz_td3"
    assert fields["birthdate"].value is None
    assert "check digit" in fields["birthdate"].warning


def test_mrz_failure_falls_back_to_label_anchored_ocr():
    line1, line2 = _td3()
    corrupted = line2[:19] + ("8" if line2[19] != "8" else "7") + line2[20:]

    fields, _ = extract_fields(
        [
            block("b0", "Date of Birth", 0.05, 0.20, 0.18),
            block("b1", "14/03/1990", 0.30, 0.205, 0.16),
            block("b2", line1, 0.05, 0.85, 0.90),
            block("b3", corrupted, 0.05, 0.91, 0.90),
        ]
    )

    assert fields["birthdate"].value == "1990-03-14"
    assert fields["birthdate"].source == "ocr"
