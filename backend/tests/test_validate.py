from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.validate import (
    mrz_check_digit,
    mrz_check_ok,
    mrz_date_to_iso,
    validate_birthdate,
    validate_blood_type,
    validate_conditions,
    validate_date,
    validate_dl_codes,
    validate_free_text,
    validate_height_cm,
    validate_id_number,
    validate_issue_date,
    validate_lto_agency_code,
    validate_lto_license_no,
    validate_lto_serial_no,
    validate_marital_status,
    validate_name,
    validate_organ_donation,
    validate_philhealth_pin,
    validate_philsys_pcn,
    validate_phone_ph,
    validate_sex,
    validate_weight_kg,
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


# --- driver's licence -------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("K07-24-001409", "K07-24-001409"),
        ("N02-24-123456", "N02-24-123456"),
        # However the card grouped it, one scan and the next agree.
        ("N0224123456", "N02-24-123456"),
        (" n02 24 123456 ", "N02-24-123456"),
    ],
)
def test_licence_numbers_canonicalise(raw, expected):
    assert validate_lto_license_no(raw).value == expected


def test_licence_number_repairs_the_digit_run_but_pays_for_it():
    """Everything after the leading letter is numeric — O is a zero there."""
    result = validate_lto_license_no("NO2-24-I23456")
    assert result.value == "N02-24-123456"
    assert result.confidence_factor < 1.0


@pytest.mark.parametrize(
    "raw", ["", "12345", "N02-24-12345", "N02-24-1234567", "NN2-24-123456", "garbage"]
)
def test_implausible_licence_numbers_are_rejected(raw):
    result = validate_lto_license_no(raw)
    assert result.value is None
    assert result.warning


def test_agency_code_is_a_letter_and_two_digits():
    assert validate_lto_agency_code("K07").value == "K07"
    assert validate_lto_agency_code("k07").value == "K07"
    assert validate_lto_agency_code("K7").value is None
    assert validate_lto_agency_code("KK7").value is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("A+", "A+"),
        ("O-", "O-"),
        ("AB+", "AB+"),
        ("O", "O"),
        ("o pos", "O+"),
        ("A NEGATIVE", "A-"),
        ("0+", "O+"),
    ],
)
def test_blood_types_canonicalise(raw, expected):
    assert validate_blood_type(raw).value == expected


def test_negative_blood_type_keeps_its_sign():
    """Free text would strip the trailing '-' as punctuation and return 'O'."""
    assert validate_free_text("O-").value == "O"
    assert validate_blood_type("O-").value == "O-"


@pytest.mark.parametrize("raw", ["", "C+", "XYZ", "1"])
def test_implausible_blood_types_are_rejected(raw):
    assert validate_blood_type(raw).value is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("A,A1,B,B1,B2", "A,A1,B,B1,B2"),
        ("A A1 B B1 B2", "A,A1,B,B1,B2"),
        ("BE,CE", "BE,CE"),
        # Printed order is kept: the card is the record being checked against.
        ("B2,A", "B2,A"),
    ],
)
def test_dl_codes_canonicalise(raw, expected):
    assert validate_dl_codes(raw).value == expected


def test_dl_codes_repair_the_substitutions_ocr_actually_makes():
    result = validate_dl_codes("A,AI,B,81,B2")
    assert result.value == "A,A1,B,B1,B2"
    assert result.confidence_factor < 1.0


@pytest.mark.parametrize("raw", ["", "A3", "Z", "1,2,3"])
def test_codes_outside_the_cards_legend_are_rejected(raw):
    result = validate_dl_codes(raw)
    assert result.value is None
    assert result.warning


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("NONE", "NONE"), ("none", "NONE"), ("N0NE", "NONE"), ("1", "1"), ("1,3", "1,3")],
)
def test_conditions_canonicalise(raw, expected):
    assert validate_conditions(raw).value == expected


@pytest.mark.parametrize("raw", ["", "9", "0", "NON3NSE"])
def test_conditions_outside_the_legend_are_rejected(raw):
    assert validate_conditions(raw).value is None


@pytest.mark.parametrize(("raw", "expected"), [("57", "57"), ("68 kg", "68")])
def test_weights_parse(raw, expected):
    assert validate_weight_kg(raw).value == expected


@pytest.mark.parametrize("raw", ["", "5", "900", "abc"])
def test_implausible_weights_are_rejected(raw):
    assert validate_weight_kg(raw).value is None


@pytest.mark.parametrize(("raw", "expected"), [("1.60", "160"), ("1,72", "172")])
def test_heights_parse_as_metres_and_answer_in_centimetres(raw, expected):
    """The card prints metres. The record is centimetres."""
    assert validate_height_cm(raw).value == expected


def test_height_printed_without_its_decimal_point_is_rescaled():
    """A decimal point is the first thing OCR loses on a small numeral."""
    result = validate_height_cm("160")
    assert result.value == "160"
    assert result.confidence_factor < 1.0


@pytest.mark.parametrize("raw", ["", "9", "800", "abc"])
def test_implausible_heights_are_rejected(raw):
    assert validate_height_cm(raw).value is None


# --- the back of the licence ------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("I WILL NOT DONATE ANY ORGAN", "WILL NOT DONATE"),
        ("I WILL DONATE ANY ORGAN", "WILL DONATE"),
        ("I AM NOT AN ORGAN DONOR", "WILL NOT DONATE"),
    ],
)
def test_organ_donation_reads_the_choice(raw, expected):
    assert validate_organ_donation(raw).value == expected


def test_organ_donation_survives_ocr_dropping_the_spaces():
    """The failure this guards is inversion, not untidiness.

    PP-OCR returns wide-set text with no spaces often enough to matter. A word
    boundary finds no NOT in "IWILLNOTDONATEANYORGAN", and the field would come
    back as the exact opposite of what the card says.
    """
    assert validate_organ_donation("IWILLNOTDONATEANYORGAN").value == "WILL NOT DONATE"
    assert validate_organ_donation("IWILLDONATEANYORGAN").value == "WILL DONATE"


def test_organ_donation_heading_is_not_the_value():
    """"DONATION" is the heading; "DONATE" is the line under it."""
    assert validate_organ_donation("III. ORGAN DONATION:").value is None


@pytest.mark.parametrize("raw", ["", "BE TRAILERS 3500KGS", "SERIAL NUMBER"])
def test_unrelated_text_is_not_an_organ_donation_line(raw):
    assert validate_organ_donation(raw).value is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("09653355981", "09653355981"),
        ("TEL. NO.: 0965 335 5981", "09653355981"),
        # One number written two ways must not become two records.
        ("+639653355981", "09653355981"),
        ("639653355981", "09653355981"),
        ("086-826-1234", "0868261234"),
    ],
)
def test_phone_numbers_normalise_to_the_local_form(raw, expected):
    assert validate_phone_ph(raw).value == expected


@pytest.mark.parametrize("raw", ["", "0912", "091712345678901", "0917123456"])
def test_implausible_phone_numbers_are_rejected(raw):
    result = validate_phone_ph(raw)
    assert result.value is None
    assert result.warning


def test_serial_numbers_are_digits():
    assert validate_lto_serial_no("386851927").value == "386851927"
    # Repaired from the substitutions OCR makes in a run of digits.
    repaired = validate_lto_serial_no("38685I927")
    assert repaired.value == "386851927"
    assert repaired.confidence_factor < 1.0


@pytest.mark.parametrize("raw", ["", "12345", "NOT A SERIAL"])
def test_implausible_serial_numbers_are_rejected(raw):
    assert validate_lto_serial_no(raw).value is None


# --- PhilSys national ID -----------------------------------------------------


def test_philsys_pcn_is_returned_in_the_card_s_own_grouping():
    for text in ("3921-4408-7716-2085", "3921 4408 7716 2085", "3921440877162085"):
        assert validate_philsys_pcn(text).value == "3921-4408-7716-2085"


def test_philsys_pcn_repairs_letters_the_recogniser_confuses_for_digits():
    result = validate_philsys_pcn("392l-44O8-77I6-2085")
    assert result.value == "3921-4408-7716-2085"
    # Worth slightly less than a clean read: the reviewer should look.
    assert result.confidence_factor < 1.0


def test_a_twelve_digit_number_is_not_a_card_number():
    """The length check is a privacy boundary, not just a misread catcher.

    Twelve digits is the shape of the PhilSys Number, which is microprinted on
    the back precisely so it is not casually captured. Accepting it here would
    quietly file the one number the card is designed not to hand over.
    """
    result = validate_philsys_pcn("618294683409")
    assert result.value is None
    assert "16 digits" in result.warning


def test_marital_status_takes_only_what_the_card_prints():
    assert validate_marital_status("SINGLE").value == "SINGLE"
    assert validate_marital_status("married").value == "MARRIED"
    assert validate_marital_status("WIDOWED").value == "WIDOWED"
    assert validate_marital_status("SIBIL").value is None


def test_an_issue_date_cannot_be_in_the_future():
    assert validate_issue_date("04 NOVEMBER 2022").value == "2022-11-04"
    assert validate_issue_date("04 NOVEMBER 2099").value is None
