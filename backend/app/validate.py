"""Field validators and ICAO 9303 check-digit arithmetic.

The governing rule: return null rather than guessing. A null field with a
warning is far better than a confident wrong string, because a reviewer skims a
plausible-looking value and stops on an empty one.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime

# Digits are their own value, A–Z are 10–35, filler is 0.
_MRZ_WEIGHTS = (7, 3, 1)

_DATE_FORMATS = (
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%Y/%m/%d",
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%d %b %Y",
    "%b %d %Y",
    "%d %B %Y",
    "%B %d %Y",
    # Cards that spell the month usually punctuate it: "MAY 10, 2001".
    "%b %d, %Y",
    "%B %d, %Y",
    "%d/%m/%y",
)

_MIN_YEAR = 1900
_MAX_FUTURE_YEARS = 30

# OCR reliably confuses these inside otherwise-numeric strings.
_DIGIT_FIXUPS = str.maketrans(
    {"O": "0", "o": "0", "I": "1", "l": "1", "S": "5", "B": "8"}
)


@dataclass(frozen=True)
class ValidationResult:
    value: str | None
    warning: str | None = None
    # Multiplies the OCR score; a repaired value is worth slightly less.
    confidence_factor: float = 1.0

    @property
    def ok(self) -> bool:
        return self.value is not None


def _fail(warning: str) -> ValidationResult:
    return ValidationResult(value=None, warning=warning)


def validate_name(text: str) -> ValidationResult:
    """Names must not contain digits, and must retain real letters."""
    cleaned = re.sub(r"\s+", " ", text).strip(" :;,.-")
    if not cleaned:
        return _fail("no text found next to label")
    if any(ch.isdigit() for ch in cleaned):
        return _fail("matched text contains digits, not a name")

    letters = sum(ch.isalpha() for ch in cleaned)
    if letters < 2:
        return _fail("matched text has too few letters for a name")
    if letters / len(cleaned) < 0.6:
        return _fail("matched text is mostly punctuation, not a name")

    return ValidationResult(value=cleaned.upper())


def validate_date(text: str, *, allow_future: bool = True) -> ValidationResult:
    """Parse against several formats and reject impossible values.

    Returns ISO YYYY-MM-DD so the frontend renders one shape regardless of how
    the card printed it.
    """
    cleaned = re.sub(r"\s+", " ", text).strip(" :;,.-")
    if not cleaned:
        return _fail("no text found next to label")

    # Cards print dates in many separators; normalise before format matching.
    candidate = cleaned.replace("–", "-").replace("—", "-")

    # PP-OCR drops spaces inside wide-set or bold text often enough to matter,
    # so "MAY 10, 2001" arrives as "MAY10,2001". Restoring the letter/digit and
    # post-comma boundaries is reversing a known recogniser behaviour, not
    # guessing at content: no character is added, removed, or reordered.
    candidate = re.sub(r"(?<=[A-Za-z])(?=\d)", " ", candidate)
    candidate = re.sub(r"(?<=\d)(?=[A-Za-z])", " ", candidate)
    candidate = re.sub(r",(?=\S)", ", ", candidate)

    parsed: date | None = None
    for fmt in _DATE_FORMATS:
        try:
            parsed = datetime.strptime(candidate, fmt).date()
            break
        except ValueError:
            continue

    if parsed is None:
        compact = re.fullmatch(r"(\d{2})(\d{2})(\d{4})", candidate)
        if compact:
            try:
                parsed = date(
                    int(compact.group(3)), int(compact.group(2)), int(compact.group(1))
                )
            except ValueError:
                parsed = None

    if parsed is None:
        return _fail("matched text failed date validation")

    today = date.today()
    if parsed.year < _MIN_YEAR:
        return _fail(f"date year {parsed.year} is implausibly early")
    if parsed.year > today.year + _MAX_FUTURE_YEARS:
        return _fail(f"date year {parsed.year} is implausibly far ahead")
    if not allow_future and parsed > today:
        return _fail("date is in the future")

    return ValidationResult(value=parsed.isoformat())


def validate_birthdate(text: str) -> ValidationResult:
    return validate_date(text, allow_future=False)


def validate_expiry(text: str) -> ValidationResult:
    return validate_date(text, allow_future=True)


def validate_id_number(text: str) -> ValidationResult:
    """Check length and character class; repair common digit confusions."""
    cleaned = re.sub(r"[\s:]+", "", text).strip(" :;,.")
    if not cleaned:
        return _fail("no text found next to label")

    # Keep separators cards actually print, drop everything else.
    cleaned = re.sub(r"[^A-Za-z0-9\-]", "", cleaned)
    if not (6 <= len(cleaned) <= 24):
        return _fail(f"ID number length {len(cleaned)} is outside the expected range")

    digits_or_dashes = re.fullmatch(r"[0-9\-]+", cleaned)
    factor = 1.0
    if not digits_or_dashes:
        repaired = cleaned.translate(_DIGIT_FIXUPS)
        if re.fullmatch(r"[0-9\-]+", repaired):
            cleaned, factor = repaired, 0.9

    if not re.fullmatch(r"[A-Z0-9\-]+", cleaned.upper()):
        return _fail("matched text is not a plausible ID number")
    if sum(ch.isalnum() for ch in cleaned) < 6:
        return _fail("ID number has too few alphanumeric characters")

    return ValidationResult(value=cleaned.upper(), confidence_factor=factor)


def validate_philhealth_pin(text: str) -> ValidationResult:
    """The PhilHealth PIN is exactly twelve digits, printed NN-NNNNNNNNN-N.

    Knowing the document type is what makes this validator usable at all: a
    generic `id_number` accepts anything 6–24 characters, so it cannot tell a
    misread PIN from a good one. Twelve digits either are there or are not.

    Returns the canonical hyphenated form regardless of how the card grouped it,
    so two scans of the same card produce the same string.
    """
    cleaned = re.sub(r"[^A-Za-z0-9]", "", text)
    if not cleaned:
        return _fail("no text found next to label")

    factor = 1.0
    if not cleaned.isdigit():
        repaired = cleaned.translate(_DIGIT_FIXUPS)
        if not repaired.isdigit():
            return _fail("matched text is not a 12-digit PhilHealth number")
        # A repaired value is worth slightly less: the reviewer should look.
        cleaned, factor = repaired, 0.9

    if len(cleaned) != 12:
        return _fail(
            f"PhilHealth numbers are 12 digits; this has {len(cleaned)}"
        )

    formatted = f"{cleaned[0:2]}-{cleaned[2:11]}-{cleaned[11]}"
    return ValidationResult(value=formatted, confidence_factor=factor)


def validate_sex(text: str) -> ValidationResult:
    cleaned = re.sub(r"[^A-Za-z]", "", text).upper()
    if cleaned.startswith("M"):
        return ValidationResult(value="M")
    if cleaned.startswith("F"):
        return ValidationResult(value="F")
    if cleaned.startswith("X"):
        return ValidationResult(value="X")
    return _fail("matched text is not a recognised sex marker")


def validate_free_text(text: str) -> ValidationResult:
    cleaned = re.sub(r"\s+", " ", text).strip(" :;,.-")
    if not cleaned:
        return _fail("no text found next to label")
    return ValidationResult(value=cleaned.upper())


VALIDATORS: dict[str, Callable[[str], ValidationResult]] = {
    "name": validate_name,
    "date": validate_date,
    "birthdate": validate_birthdate,
    "expiry": validate_expiry,
    "id_number": validate_id_number,
    "philhealth_pin": validate_philhealth_pin,
    "sex": validate_sex,
    "text": validate_free_text,
}


# --- ICAO 9303 -------------------------------------------------------------


def mrz_char_value(char: str) -> int:
    if char.isdigit():
        return int(char)
    if "A" <= char <= "Z":
        return ord(char) - ord("A") + 10
    if char == "<":
        return 0
    raise ValueError(f"character {char!r} is not valid in an MRZ")


def mrz_check_digit(field: str) -> int:
    """Weighted 7-3-1 modulo 10 over the field."""
    total = 0
    for index, char in enumerate(field):
        total += mrz_char_value(char) * _MRZ_WEIGHTS[index % 3]
    return total % 10


def mrz_check_ok(field: str, expected: str) -> bool:
    """A filler check digit means the issuer left the field unchecked."""
    if expected == "<":
        return True
    if not expected.isdigit():
        return False
    try:
        return mrz_check_digit(field) == int(expected)
    except ValueError:
        return False


def mrz_date_to_iso(raw: str, *, prefer_past: bool) -> str | None:
    """Expand a YYMMDD MRZ date, resolving the century by field role.

    Birthdates cannot be in the future; expiry dates are assumed not to be
    decades in the past.
    """
    if not re.fullmatch(r"\d{6}", raw):
        return None

    yy, mm, dd = int(raw[0:2]), int(raw[2:4]), int(raw[4:6])
    today = date.today()
    century = today.year // 100 * 100
    year = century + yy

    if prefer_past and year > today.year:
        year -= 100
    if not prefer_past and year < today.year - 10:
        year += 100

    try:
        return date(year, mm, dd).isoformat()
    except ValueError:
        return None
