from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.validate import (
    mrz_check_digit,
    mrz_check_ok,
    mrz_date_to_iso,
    validate_birthdate,
    validate_date,
    validate_id_number,
    validate_name,
    validate_philhealth_pin,
    validate_sex,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("14/03/1990", "1990-03-14"),
        ("14-03-1990", "1990-03-14"),
        ("1990-03-14", "1990-03-14"),
        ("14 Mar 1990", "1990-03-14"),
        ("14031990", "1990-03-14"),
        (" 14/03/1990 ", "1990-03-14"),
    ],
)
def test_dates_parse_to_iso(raw, expected):
    assert validate_date(raw).value == expected


@pytest.mark.parametrize("raw", ["32/03/1990", "not a date", "", "14/13/1990", "1234"])
def test_impossible_dates_are_rejected(raw):
    result = validate_date(raw)
    assert result.value is None
    assert result.warning


def test_year_outside_plausible_range_is_rejected():
    assert validate_date("14/03/1802").value is None
    assert validate_date("14/03/2400").value is None


def test_birthdate_cannot_be_in_the_future():
    tomorrow = date.today() + timedelta(days=1)
    result = validate_birthdate(tomorrow.strftime("%d/%m/%Y"))
    assert result.value is None
    assert "future" in result.warning


def test_names_reject_digits():
    result = validate_name("JUAN 123")
    assert result.value is None
    assert "digits" in result.warning


def test_names_are_uppercased_and_whitespace_collapsed():
    assert validate_name("  dela   cruz ").value == "DELA CRUZ"


def test_id_number_length_is_checked():
    assert validate_id_number("12345").value is None
    assert validate_id_number("1234-5678-9012").value == "1234-5678-9012"


def test_id_number_repairs_common_digit_confusions_at_lower_confidence():
    result = validate_id_number("I234-5678-9O12")
    assert result.value == "1234-5678-9012"
    assert result.confidence_factor < 1.0


def test_sex_markers():
    assert validate_sex("M").value == "M"
    assert validate_sex("Female").value == "F"
    assert validate_sex("banana").value is None


# --- ICAO 9303 --------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        ("D23145890734", 9),  # ICAO 9303 worked example
        ("340712", 7),
        ("950712", 2),
    ],
)
def test_check_digit_matches_icao_examples(field, expected):
    assert mrz_check_digit(field) == expected


def test_filler_check_digit_is_treated_as_unchecked():
    assert mrz_check_ok("ABC<<<", "<")


def test_wrong_check_digit_fails():
    assert not mrz_check_ok("340712", "3")


def test_mrz_dates_resolve_the_century_by_role():
    # A birthdate cannot be in the future, so 90 means 1990.
    assert mrz_date_to_iso("900314", prefer_past=True) == "1990-03-14"
    # An expiry is not decades past, so 30 means 2030.
    assert mrz_date_to_iso("300314", prefer_past=False) == "2030-03-14"


def test_invalid_mrz_date_returns_none():
    assert mrz_date_to_iso("991345", prefer_past=True) is None
    assert mrz_date_to_iso("ABCDEF", prefer_past=True) is None


def test_philhealth_pin_is_canonicalised():
    assert validate_philhealth_pin("12-345678901-2").value == "12-345678901-2"
    assert validate_philhealth_pin("123456789012").value == "12-345678901-2"
    assert validate_philhealth_pin("12 3456 78901 2").value == "12-345678901-2"


def test_philhealth_pin_rejects_the_wrong_length():
    """The whole point of a typed document: 11 digits is not a near miss."""
    result = validate_philhealth_pin("12-3456789-1")
    assert result.value is None
    assert "12 digits" in result.warning


def test_philhealth_pin_repairs_letters_ocr_confuses_for_digits():
    result = validate_philhealth_pin("I2-34S678901-2")
    assert result.value == "12-345678901-2"
    # A repaired value is worth less than a clean read.
    assert result.confidence_factor < 1.0


def test_philhealth_pin_rejects_text_that_is_not_a_number():
    assert validate_philhealth_pin("QUEZON CITY").value is None
