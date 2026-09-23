"""The PhilID's QR code: the one machine-readable thing on any of these cards.

The licence's PDF417 decodes to 1024 bytes of encrypted payload that nothing
without LTO's key can use. The PhilID's QR is the opposite — plain JSON, signed
but not encrypted, readable by anyone who can see the card:

    {"DateIssued": "2022-11-04", "Issuer": "PSA",
     "subject": {"Suffix": "", "lName": ..., "fName": ..., "mName": ...,
                 "sex": ..., "BF": ..., "DOB": ..., "POB": ..., "PCN": ...},
     "signature": "...", "alg": "Ed25519"}

Two things follow from that, and they pull in opposite directions.

**It is a better transcription than OCR.** Reed-Solomon means the payload is
recovered exactly or not at all; there is no such thing as a QR that reads
"0" as "O". Where it covers a field, it outranks the print, the way the MRZ
already outranks OCR elsewhere in this pipeline.

**It is not evidence the card is genuine.** The payload carries a PSA
signature and this module does not check it — verifying Ed25519 needs a crypto
dependency and PSA's public key, and the key in circulation comes from
PhilSys Check rather than from a PSA publication, so a stale one would mark
every real card as forged. Unverified, the QR is *self-asserted*: anyone can
print a card with a QR that agrees with it perfectly. What the cross-check
below actually catches is a card whose print and QR disagree — a tampered
genuine card, or a careless forgery — never a consistent fake.

Only the physical card's payload (PhilSys calls it version 1) is read here.
The ePhilID paper printout carries a different one — base45, deflate, CBOR —
and is a different document with a different capture flow.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any

import numpy as np
import zxingcpp

# Payload key -> the field name this document type declares for it. Reading is
# scoped to this table: a key the card's own field list has no home for is left
# in `raw` rather than invented into the response.
#
# Deliberately absent: "BF", the best-capture finger indices. It is holder
# biometric metadata, it is printed nowhere on the card, and a reviewer cannot
# check it against anything — so the scan has no business surfacing it.
_SUBJECT_FIELDS = {
    "lName": "last_name",
    "fName": "given_names",
    "mName": "middle_name",
    "Suffix": "suffix",
    "sex": "sex",
    "DOB": "birthdate",
    "POB": "place_of_birth",
    "PCN": "pcn",
}
_TOP_LEVEL_FIELDS = {"DateIssued": "date_issued"}


@dataclass(frozen=True)
class QrRead:
    """What one back capture's QR code yielded.

    `values` are raw strings straight out of the payload — unvalidated, because
    they go through the same validators the printed values do. A QR that says
    the birthdate is "1996-13-45" should fail exactly where a misread of the
    print would.
    """

    values: dict[str, str] = dataclass_field(default_factory=dict)
    # The payload as parsed, for the fields no document type declares.
    raw: dict[str, Any] = dataclass_field(default_factory=dict)
    # A signature was present. Not verified — see the module docstring.
    signed: bool = False
    # Machine-readable observation for the response, when something is off.
    note: str | None = None

    @property
    def ok(self) -> bool:
        return bool(self.values)


def read_philsys_qr(*images: np.ndarray) -> QrRead:
    """Decode the first PhilID QR found across `images`, in the order given.

    More than one image because resolution is the usual reason a decode fails:
    the OCR pipeline works on a downscaled copy, and a QR that is too coarse
    there can still be intact in the capture it was made from. Trying the small
    one first keeps the common case cheap.
    """
    note: str | None = None
    for image in images:
        text = _decode(image)
        if text is None:
            continue
        read = _parse(text)
        if read.ok:
            return read
        # Something was there but it was not a PhilID payload. Keep looking in
        # the higher-resolution copies — a partial decode is possible — but
        # remember what the first one looked like.
        note = note or read.note
    return QrRead(note=note or "qr_not_found")


def _decode(image: np.ndarray) -> str | None:
    """The QR's text, or None. Never raises: an unreadable code is a fact."""
    try:
        results = zxingcpp.read_barcodes(
            image, formats=zxingcpp.BarcodeFormat.QRCode
        )
    except Exception:  # pragma: no cover - defensive; the decoder is C++
        return None
    for result in results:
        if result.text:
            return str(result.text)
    return None


def _parse(text: str) -> QrRead:
    try:
        payload = json.loads(text)
    except ValueError:
        # An ePhilID printout, or a QR belonging to something else entirely.
        return QrRead(note="qr_not_philsys")
    if not isinstance(payload, dict):
        return QrRead(note="qr_not_philsys")

    subject = payload.get("subject")
    if not isinstance(subject, dict):
        return QrRead(raw=payload, note="qr_not_philsys")

    values: dict[str, str] = {}
    for key, name in _TOP_LEVEL_FIELDS.items():
        value = _text(payload.get(key))
        if value:
            values[name] = value
    for key, name in _SUBJECT_FIELDS.items():
        value = _text(subject.get(key))
        if value:
            values[name] = value

    if not values:
        return QrRead(raw=payload, note="qr_not_philsys")

    signed = bool(_text(payload.get("signature")))
    return QrRead(
        values=values,
        raw=payload,
        signed=signed,
        # Every PSA-issued payload carries one. Its absence says the QR was
        # made by someone else, which is worth a reviewer's eye even though a
        # present signature proves nothing on its own.
        note=None if signed else "qr_payload_unsigned",
    )


def _text(value: Any) -> str:
    """Payload values are strings; anything else is treated as absent."""
    return value.strip() if isinstance(value, str) else ""
