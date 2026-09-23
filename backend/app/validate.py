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
    {"O": "0", "o": "0", "Q": "0", "I": "1", "l": "1", "S": "5", "B": "8"}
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


# --- LTO driver's licence ---------------------------------------------------

# The licence number is a 3–2–6 group: agency code, year of issue, sequence —
# "K07-24-001409". The agency code is a letter and two digits; the year is the
# last two digits of the issuing year. Nothing else on the card has this shape.
_LTO_LICENCE_RE = re.compile(r"^([A-Z])(\d{2})(\d{2})(\d{6})$")

# Every DL code the current card can print, from the legend on its own back.
# The old numeric restriction codes (1–8) are a different, superseded scheme and
# are deliberately not accepted here: a card printing those is the old design,
# and reading it against this table would be reading the wrong card.
_DL_CODES = frozenset(
    {"A", "A1", "B", "B1", "B2", "C", "D", "BE", "CE"}
)
# Applied only to a token that failed, so a good read is never touched.
_DL_FIXUPS = str.maketrans({"8": "B", "I": "1", "l": "1", "|": "1"})

# Conditions are numbered 1–5 on the back of the current card. A card that
# carries a condition outside that range is either a newer legend than this
# table knows or a misread, and both are for the reviewer to settle.
_MAX_CONDITION = 5

_BLOOD_GROUPS = frozenset({"A", "B", "AB", "O"})
_RH_WORDS = {"POS": "+", "POSITIVE": "+", "NEG": "-", "NEGATIVE": "-"}

_MIN_WEIGHT_KG, _MAX_WEIGHT_KG = 20.0, 400.0
_MIN_HEIGHT_M, _MAX_HEIGHT_M = 0.50, 2.50


def validate_lto_license_no(text: str) -> ValidationResult:
    """Eleven characters in a 3–2–6 group, returned hyphenated.

    Knowing the card is a licence is what makes this checkable at all: the
    generic `id_number` accepts anything 6–24 characters, so it cannot tell
    "K07-24-001409" from a misread of it.
    """
    cleaned = re.sub(r"[^A-Za-z0-9]", "", text).upper()
    if not cleaned:
        return _fail("no text found next to label")

    factor = 1.0
    match = _LTO_LICENCE_RE.match(cleaned)
    if match is None and len(cleaned) == 11:
        # Everything after the leading letter is numeric, and that is exactly
        # the run where OCR trades O for 0 and S for 5.
        repaired = cleaned[0] + cleaned[1:].translate(_DIGIT_FIXUPS)
        match = _LTO_LICENCE_RE.match(repaired)
        factor = 0.9

    if match is None:
        return _fail(
            "licence numbers are a letter, two digits, then 2 and 6 more "
            f"(K07-24-001409); this reads {cleaned!r}"
        )

    agency = match.group(1) + match.group(2)
    year, sequence = match.group(3), match.group(4)
    return ValidationResult(
        value=f"{agency}-{year}-{sequence}", confidence_factor=factor
    )


def validate_lto_agency_code(text: str) -> ValidationResult:
    """The issuing office code: one letter, two digits. Also the licence prefix."""
    cleaned = re.sub(r"[^A-Za-z0-9]", "", text).upper()
    if not cleaned:
        return _fail("no text found next to label")

    factor = 1.0
    if not re.fullmatch(r"[A-Z]\d{2}", cleaned) and len(cleaned) == 3:
        cleaned, factor = cleaned[0] + cleaned[1:].translate(_DIGIT_FIXUPS), 0.9

    if not re.fullmatch(r"[A-Z]\d{2}", cleaned):
        return _fail(f"{cleaned!r} is not an agency code (a letter and two digits)")
    return ValidationResult(value=cleaned, confidence_factor=factor)


def validate_blood_type(text: str) -> ValidationResult:
    """ABO group with optional Rh, canonicalised to the printed form: "A+".

    Not free text: `validate_free_text` strips a trailing "-" as punctuation,
    which silently turns O- into O.
    """
    cleaned = re.sub(r"[^A-Za-z0-9+\-]", "", text).upper()
    if not cleaned:
        return _fail("no text found next to label")

    rh = ""
    for word, symbol in _RH_WORDS.items():
        if cleaned.endswith(word):
            cleaned, rh = cleaned[: -len(word)], symbol
            break
    else:
        if cleaned and cleaned[-1] in "+-":
            cleaned, rh = cleaned[:-1], cleaned[-1]

    factor = 1.0
    if cleaned == "0":
        # Group O against a card full of digits is the one substitution OCR
        # makes here, and it makes it in both directions.
        cleaned, factor = "O", 0.9

    if cleaned not in _BLOOD_GROUPS:
        return _fail(f"{cleaned!r} is not a blood group")
    return ValidationResult(value=f"{cleaned}{rh}", confidence_factor=factor)


def validate_dl_codes(text: str) -> ValidationResult:
    """The vehicle categories this licence covers, e.g. "A,A1,B,B1,B2".

    Order is kept as printed rather than sorted: the card is the record, and a
    reviewer comparing the two should not have to reconcile a reordering.
    """
    cleaned = re.sub(r"[^A-Za-z0-9,/;\s|]", "", text).upper()
    tokens = [t for t in re.split(r"[,/;\s]+", cleaned) if t]
    if not tokens:
        return _fail("no text found next to label")

    factor = 1.0
    resolved: list[str] = []
    for token in tokens:
        if token in _DL_CODES:
            resolved.append(token)
            continue
        repaired = token.translate(_DL_FIXUPS)
        if repaired in _DL_CODES:
            resolved.append(repaired)
            factor = 0.9
            continue
        return _fail(f"{token!r} is not a DL code")

    return ValidationResult(value=",".join(resolved), confidence_factor=factor)


def validate_conditions(text: str) -> ValidationResult:
    """"NONE", or the numbered conditions the card's own legend defines."""
    cleaned = re.sub(r"[^A-Za-z0-9,/;\s]", "", text).upper()
    if not cleaned.strip():
        return _fail("no text found next to label")

    if re.fullmatch(r"N[O0]NE", cleaned.replace(" ", "")):
        return ValidationResult(value="NONE")

    tokens = [t for t in re.split(r"[,/;\s]+", cleaned) if t]
    factor = 1.0
    resolved: list[str] = []
    for token in tokens:
        if not token.isdigit():
            repaired = token.translate(_DIGIT_FIXUPS)
            if not repaired.isdigit():
                return _fail(f"{token!r} is neither a condition number nor NONE")
            token, factor = repaired, 0.9
        if not 1 <= int(token) <= _MAX_CONDITION:
            return _fail(
                f"condition {token} is outside the card's legend "
                f"(1–{_MAX_CONDITION})"
            )
        resolved.append(str(int(token)))

    return ValidationResult(value=",".join(resolved), confidence_factor=factor)


def _decimal(text: str) -> float | None:
    cleaned = re.sub(r"[^0-9.]", "", text.replace(",", "."))
    if not re.fullmatch(r"\d+(\.\d+)?", cleaned or ""):
        return None
    return float(cleaned)


def validate_weight_kg(text: str) -> ValidationResult:
    """Kilogrammes, as printed. Trailing units are dropped, not required."""
    value = _decimal(text)
    if value is None:
        return _fail("matched text is not a weight")
    if not _MIN_WEIGHT_KG <= value <= _MAX_WEIGHT_KG:
        return _fail(f"{value:g} kg is outside the plausible range")
    return ValidationResult(value=f"{value:g}")


def validate_height_cm(text: str) -> ValidationResult:
    """Centimetres, whole — though the card prints metres: 1.60, not 160.

    Reading and answering differ here on purpose. The licence is the only type
    that carries a height and it prints metres, so that is what is parsed; the
    record this service answers with is in centimetres, so that is what comes
    back. Converting at the edge keeps one unit in the output whatever a future
    card prints.

    A decimal point is the first thing OCR loses on a small serif numeral, so a
    three-digit reading in centimetre range is read as centimetres rather than
    rejected. That is reversing a known recogniser failure, and it costs
    confidence.
    """
    value = _decimal(text)
    if value is None:
        return _fail("matched text is not a height")

    factor = 1.0
    if _MIN_HEIGHT_M * 100 <= value <= _MAX_HEIGHT_M * 100 and value.is_integer():
        value, factor = value / 100.0, 0.9

    if not _MIN_HEIGHT_M <= value <= _MAX_HEIGHT_M:
        return _fail(f"{value:g} m is outside the plausible range")
    # Rounded, not truncated: 1.605 m is 161 cm, and the card never prints more
    # precision than the centimetre this lands on.
    return ValidationResult(value=f"{round(value * 100)}", confidence_factor=factor)


def validate_lto_serial_no(text: str) -> ValidationResult:
    """The serial number printed on the back — digits, and nothing else.

    Length is not pinned to the nine digits the card in hand shows: one card is
    not enough to know the run length LTO uses, and a validator that is wrong
    about that rejects genuine cards. Digits-only is what can be asserted.
    """
    cleaned = re.sub(r"[^A-Za-z0-9]", "", text)
    if not cleaned:
        return _fail("no text found next to label")

    factor = 1.0
    if not cleaned.isdigit():
        repaired = cleaned.translate(_DIGIT_FIXUPS)
        if not repaired.isdigit():
            return _fail("matched text is not a serial number")
        cleaned, factor = repaired, 0.9

    if not 6 <= len(cleaned) <= 14:
        return _fail(f"serial number length {len(cleaned)} is outside the expected range")
    return ValidationResult(value=cleaned, confidence_factor=factor)


def validate_organ_donation(text: str) -> ValidationResult:
    """The donor line, reduced to the choice it records.

    This is the one field on either face with no usable label: the card sets it
    sideways under a rotated heading, so there is no block to the right of or
    below anything. Its own wording is what identifies it — nothing else on the
    licence says DONATE — which is why its spec is `self_anchored`.
    """
    # Letters only, and no word boundaries relied on anywhere below. PP-OCR
    # drops the spaces inside wide-set text often enough to matter, and this is
    # the one field where that would not merely look untidy: "\bNOT\b" finds
    # nothing in "IWILLNOTDONATEANYORGAN", and the field inverts to the opposite
    # of what the card says. A wrong value here is worse than no value.
    compact = re.sub(r"[^A-Z]", "", text.upper())
    if not compact:
        return _fail("no text found next to label")

    # "DONATION" is the heading and does not contain "DONATE", so the heading
    # cannot be mistaken for the line underneath it.
    index = -1
    for marker in ("DONATE", "DONOR"):
        index = compact.find(marker)
        if index != -1:
            break
    if index == -1:
        return _fail("matched text does not mention organ donation")

    # The negation is the entire content of this field, and it always sits
    # ahead of the verb: "I WILL NOT DONATE", "I AM NOT A DONOR".
    declines = "NOT" in compact[:index]
    return ValidationResult(value="WILL NOT DONATE" if declines else "WILL DONATE")


def validate_phone_ph(text: str) -> ValidationResult:
    """A Philippine contact number, normalised to its local form.

    +63 and 0 are the same number written two ways; storing both shapes means
    two records of one person disagree on a field neither of them got wrong.
    """
    cleaned = re.sub(r"[^0-9+]", "", text)
    if not cleaned:
        return _fail("no text found next to label")

    if cleaned.startswith("+63"):
        cleaned = "0" + cleaned[3:]
    elif cleaned.startswith("63") and len(cleaned) == 12:
        cleaned = "0" + cleaned[2:]
    cleaned = cleaned.lstrip("+")

    if not cleaned.isdigit():
        return _fail("matched text is not a phone number")
    # Mobile numbers are 11 digits; landlines with an area code are shorter.
    if not 7 <= len(cleaned) <= 13:
        return _fail(f"phone number length {len(cleaned)} is implausible")
    if cleaned.startswith("09") and len(cleaned) != 11:
        return _fail("mobile numbers are 11 digits, e.g. 09171234567")

    return ValidationResult(value=cleaned)


# --- PhilSys national ID -----------------------------------------------------

# What the card prints under "Kalagayang Sibil / Marital Status". The field is
# optional on the card and left blank on many of them, so an unrecognised word
# is a misread rather than a state this table forgot.
_MARITAL_STATUSES = frozenset(
    {"SINGLE", "MARRIED", "WIDOWED", "WIDOW", "WIDOWER", "SEPARATED", "ANNULLED",
     "DIVORCED"}
)


def validate_philsys_pcn(text: str) -> ValidationResult:
    """The PhilSys Card Number: sixteen digits, printed 4-4-4-4.

    This is the *card* number, not the PhilSys Number. The permanent 12-digit
    PSN is microprinted on the back precisely so it is not casually captured,
    and RA 11055 puts penalties behind collecting it. A validator that accepted
    twelve digits here would quietly file the one number this card is designed
    not to hand over, so the length check is doing more than catching misreads.

    Returned hyphenated regardless of how the capture grouped it, so two scans
    of one card produce one string.
    """
    cleaned = re.sub(r"[^A-Za-z0-9]", "", text)
    if not cleaned:
        return _fail("no text found next to label")

    factor = 1.0
    if not cleaned.isdigit():
        repaired = cleaned.translate(_DIGIT_FIXUPS)
        if not repaired.isdigit():
            return _fail("matched text is not a 16-digit PhilSys card number")
        cleaned, factor = repaired, 0.9

    if len(cleaned) != 16:
        return _fail(f"PhilSys card numbers are 16 digits; this has {len(cleaned)}")

    grouped = "-".join(cleaned[index : index + 4] for index in range(0, 16, 4))
    return ValidationResult(value=grouped, confidence_factor=factor)


def validate_issue_date(text: str) -> ValidationResult:
    """A date the card was issued on, so it cannot be in the future."""
    return validate_date(text, allow_future=False)


def validate_marital_status(text: str) -> ValidationResult:
    """One of the civil statuses the card prints, or nothing."""
    cleaned = re.sub(r"[^A-Za-z]", "", text).upper()
    if not cleaned:
        return _fail("no text found next to label")
    if cleaned in _MARITAL_STATUSES:
        return ValidationResult(value=cleaned)
    return _fail("matched text is not a civil status the card prints")



VALIDATORS: dict[str, Callable[[str], ValidationResult]] = {
    "name": validate_name,
    "date": validate_date,
    "birthdate": validate_birthdate,
    "expiry": validate_expiry,
    "id_number": validate_id_number,
    "philhealth_pin": validate_philhealth_pin,
    "sex": validate_sex,
    "text": validate_free_text,
    "lto_license_no": validate_lto_license_no,
    "lto_agency_code": validate_lto_agency_code,
    "blood_type": validate_blood_type,
    "dl_codes": validate_dl_codes,
    "conditions": validate_conditions,
    "weight_kg": validate_weight_kg,
    "height_cm": validate_height_cm,
    "lto_serial_no": validate_lto_serial_no,
    "organ_donation": validate_organ_donation,
    "phone_ph": validate_phone_ph,
    "philsys_pcn": validate_philsys_pcn,
    "issue_date": validate_issue_date,
    "marital_status": validate_marital_status,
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
