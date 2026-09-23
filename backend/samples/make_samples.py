"""Generate synthetic ID captures for the Phase 3 verification.

These are stand-ins so the pipeline can be exercised end to end. They are NOT a
substitute for the calibration set described in §10 — the quality thresholds can
only be set from 30–50 real captures of the actual documents.

    python samples/make_samples.py
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

import cv2
import numpy as np
import zxingcpp
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.validate import mrz_check_digit

HERE = Path(__file__).resolve().parent

CARD_W, CARD_H = 1600, 1010  # roughly ID-1 aspect at a plausible capture size

_FONT_CANDIDATES = {
    "sans": [
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ],
    "sans_bold": [
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ],
    "mono": [
        "/System/Library/Fonts/Supplemental/Courier New Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    ],
}


def _font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    for path in _FONT_CANDIDATES[kind]:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    raise SystemExit(f"no {kind} font found; add one to _FONT_CANDIDATES")


def _blank_card() -> Image.Image:
    card = Image.new("RGB", (CARD_W, CARD_H), (238, 240, 236))
    draw = ImageDraw.Draw(card)
    # Faint guilloche-ish texture so the card is not a flat white field.
    for y in range(0, CARD_H, 14):
        draw.line([(0, y), (CARD_W, y)], fill=(231, 234, 230), width=1)
    draw.rectangle([12, 12, CARD_W - 12, CARD_H - 12], outline=(120, 130, 140), width=3)
    return card


def _label_value(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    label: str,
    value: str,
    *,
    value_dx: int = 0,
    value_dy: int = 44,
) -> None:
    draw.text((x, y), label, font=_font("sans", 30), fill=(90, 100, 112))
    draw.text(
        (x + value_dx, y + value_dy),
        value,
        font=_font("sans_bold", 42),
        fill=(20, 26, 34),
    )


def build_good() -> Image.Image:
    card = _blank_card()
    draw = ImageDraw.Draw(card)

    draw.text(
        (60, 45),
        "REPUBLIC OF THE PHILIPPINES",
        font=_font("sans_bold", 34),
        fill=(28, 60, 96),
    )
    draw.text(
        (60, 92), "NATIONAL IDENTIFICATION CARD", font=_font("sans", 28),
        fill=(70, 84, 100),
    )

    # Portrait placeholder, so the layout is not pure text.
    draw.rectangle([1180, 150, 1520, 590], fill=(206, 212, 218))
    draw.text((1250, 350), "PHOTO", font=_font("sans", 34), fill=(140, 150, 160))

    _label_value(draw, 60, 170, "Surname", "DELA CRUZ")
    _label_value(draw, 60, 290, "Given Names", "JUAN ANTONIO")
    _label_value(draw, 60, 410, "Middle Name", "REYES")
    _label_value(draw, 60, 530, "Date of Birth", "14/03/1990")
    _label_value(draw, 480, 530, "Sex", "M")
    _label_value(draw, 700, 530, "Nationality", "FILIPINO")
    _label_value(draw, 60, 650, "ID Number", "1234-5678-9012")
    _label_value(draw, 700, 650, "Date of Expiry", "14/03/2030")
    _label_value(draw, 60, 770, "Address", "123 MABINI ST QUEZON CITY")

    return card


def build_philhealth() -> Image.Image:
    """A PhilHealth member card, laid out the way the printed one is.

    Critically: it prints no field labels. The values are a bare column under
    the member number, which is what the stacked strategy exists to read. The
    date and sex share one line; the address wraps onto a second.
    """
    card = Image.new("RGB", (CARD_W, CARD_H), (126, 196, 62))
    draw = ImageDraw.Draw(card)
    for y in range(0, CARD_H, 14):
        draw.line([(0, y), (CARD_W, y)], fill=(120, 189, 58), width=1)

    draw.text(
        (170, 60), "REPUBLIC OF THE PHILIPPINES", font=_font("sans_bold", 40),
        fill=(20, 30, 20),
    )
    draw.text(
        (170, 112), "Philippine Health Insurance Corporation",
        font=_font("sans", 32), fill=(24, 36, 24),
    )
    draw.text((1180, 60), "PhilHealth", font=_font("sans_bold", 48), fill=(20, 30, 20))

    draw.rectangle([100, 300, 570, 790], fill=(240, 242, 244))
    draw.text((280, 520), "PHOTO", font=_font("sans", 34), fill=(140, 150, 160))
    draw.text((260, 920), "Signature", font=_font("sans", 30), fill=(60, 80, 60))

    # The value stack. No labels anywhere — this is the point of the sample.
    stack_x = 650
    draw.text(
        (stack_x, 310), "18-201579227-3", font=_font("sans_bold", 62),
        fill=(16, 24, 16),
    )
    for offset, line in enumerate(
        (
            "RUBIO, KITTS REY MATABARAN",
            "MAY 10, 2001 - MALE",
            "PUROK 3, LOWER LIBAS, TAGANA-AN, SURIGAO",
            "DEL NORTE - 8403",
        )
    ):
        weight = "sans_bold" if offset == 0 else "sans"
        draw.text(
            (stack_x, 400 + offset * 52), line, font=_font(weight, 38),
            fill=(16, 24, 16),
        )

    # A QR-ish block, so the layout carries the same non-text region the real
    # card does and the stack has something below it to not be confused by.
    draw.rectangle([stack_x, 630, stack_x + 290, 920], fill=(16, 24, 16))
    draw.rectangle([stack_x + 30, 660, stack_x + 260, 890], fill=(126, 196, 62))

    return card


def build_drivers_license() -> Image.Image:
    """An LTO driver's licence, laid out the way the printed one is.

    The point of this sample is the label *rows*: this card prints its labels
    above their values, five to a line, never beside them. A field table that
    anchors rightward reads the next label along as the value, so the geometry
    here is the thing being tested, not the text.

    The values are invented. The layout, wording, and field formats are the real
    card's; a licence number and a home address are not things to commit to a
    repository because they happened to be on the card that was photographed.
    """
    card = _blank_card()
    draw = ImageDraw.Draw(card)

    draw.text(
        (520, 40), "REPUBLIC OF THE PHILIPPINES", font=_font("sans_bold", 36),
        fill=(28, 60, 96),
    )
    draw.text(
        (540, 88), "DEPARTMENT OF TRANSPORTATION", font=_font("sans", 28),
        fill=(40, 70, 104),
    )
    draw.text(
        (560, 122), "LAND TRANSPORTATION OFFICE", font=_font("sans", 28),
        fill=(40, 70, 104),
    )
    draw.text(
        (600, 170), "DRIVER'S LICENSE", font=_font("sans_bold", 40),
        fill=(24, 40, 64),
    )

    draw.rectangle([110, 250, 470, 760], fill=(206, 212, 218))
    draw.text((230, 480), "PHOTO", font=_font("sans", 34), fill=(140, 150, 160))
    draw.text((150, 830), "Signature of Licensee", font=_font("sans", 26),
              fill=(90, 100, 112))
    draw.text((1120, 830), "Assistant Secretary", font=_font("sans", 26),
              fill=(90, 100, 112))

    def row(y: int, columns: list[tuple[int, str, str]]) -> None:
        """One label line with its value line under it — the card's unit."""
        for x, label, value in columns:
            draw.text((x, y), label, font=_font("sans", 26), fill=(90, 100, 112))
            draw.text((x, y + 34), value, font=_font("sans_bold", 36),
                      fill=(20, 26, 34))

    row(250, [(540, "Last Name, First Name, Middle Name",
               "DELA CRUZ, JUAN ANTONIO REYES")])
    row(360, [
        (540, "Nationality", "PHL"),
        (760, "Sex", "M"),
        (880, "Date of Birth", "1990/03/14"),
        (1150, "Weight (kg)", "68"),
        (1350, "Height(m)", "1.72"),
    ])

    # The address is the one field that wraps, and it wraps on most licences.
    draw.text((540, 470), "Address", font=_font("sans", 26), fill=(90, 100, 112))
    for offset, line in enumerate(
        ("123 MABINI ST, BARANGAY SAN ROQUE,", "QUEZON CITY, METRO MANILA, 1109")
    ):
        draw.text((540, 504 + offset * 42), line, font=_font("sans_bold", 34),
                  fill=(20, 26, 34))

    row(596, [
        (540, "License No.", "N02-24-123456"),
        (940, "Expiration Date", "2028/03/14"),
        (1290, "Agency Code", "N02"),
    ])
    row(700, [(540, "Blood Type", "O+"), (860, "Eyes Color", "BLACK")])
    row(804, [(540, "DL Codes", "A,A1,B,B1,B2"), (860, "Conditions", "NONE")])

    return card


def _paste_rotated(
    card: Image.Image,
    where: tuple[int, int],
    lines: list[str],
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
) -> None:
    """Draw lines sideways, the way the licence sets its left-hand column.

    Rendered flat into their own layer and rotated, because that is what the
    card does: the organ-donation and emergency blocks read bottom to top. It
    matters to the test — nothing anchors to those labels by geometry, so the
    sample has to reproduce the orientation that makes geometry useless.
    """
    gap = font.size + 12
    width = max(int(font.getbbox(line)[2]) for line in lines) + 12
    layer = Image.new("RGBA", (width, gap * len(lines) + 12), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for index, line in enumerate(lines):
        draw.text((0, index * gap), line, font=font, fill=fill)

    rotated = layer.rotate(90, expand=True)
    card.paste(rotated, where, rotated)


def build_drivers_license_back() -> Image.Image:
    """The back of the licence: legends, a serial number, and the donor block.

    Three things here are the test. The serial number is labelled upright, the
    way the front labels everything. The emergency block is sideways but reaches
    OCR as "LABEL: VALUE" in single blocks, which the inline path reads without
    geometry. The organ-donation line has no reachable label at all and is found
    by its own wording.

    The barcode is drawn as a plain block. The real one is a PDF417 carrying
    1024 bytes of encrypted payload — it decodes, but without LTO's key there is
    nothing readable inside, so nothing reads it here either.
    """
    card = _blank_card()
    draw = ImageDraw.Draw(card)

    draw.text((300, 40), "I. DL CODES", font=_font("sans_bold", 30), fill=(30, 40, 52))
    legend = [
        "A   MOTORCYCLE",
        "A1  TRICYCLE",
        "B   UP TO 5000 KGS GVW/8 SEATS",
        "B1  UP TO 5000 KGS GVW/9 OR MORE SEATS",
        "B2  GOODS 3500 KGS GVW",
        "C   GOODS > 3500 KGS GVW",
        "D   BUS > 5000 KGS GVW/9 OR MORE SEATS",
        "BE  TRAILERS 3500 KGS",
        "CE  ARTICULATED C > 3500 KGS COMBINED GVW",
    ]
    for index, line in enumerate(legend):
        draw.text((300, 88 + index * 34), line, font=_font("sans", 26),
                  fill=(38, 48, 60))

    for index, line in enumerate(
        ["L1,L2,L3-NP-MT/AT", "L4,L5,L6,L7-NP-MT/AT", "M1-NP-MT/AT",
         "M2-NP-MT/AT", "N1-NP-MT/AT"]
    ):
        draw.text((1120, 88 + index * 34), line, font=_font("sans", 26),
                  fill=(38, 48, 60))

    draw.text((300, 410), "II. CONDITIONS:", font=_font("sans_bold", 30),
              fill=(30, 40, 52))
    for index, line in enumerate(
        [
            "1. WEAR CORRECTIVE LENSES",
            "2. DRIVE ONLY W/SPECIAL EQPT FOR UPPER/LOWER LIMBS",
            "3. DRIVE CUSTOMIZED MOTOR VEHICLE ONLY",
            "4. DAYLIGHT DRIVING ONLY",
            "5. HEARING AID REQUIRED",
        ]
    ):
        draw.text((320, 456 + index * 34), line, font=_font("sans", 26),
                  fill=(38, 48, 60))

    # Labelled upright, value under the label — the front's pattern.
    draw.text((1180, 440), "Serial Number", font=_font("sans", 28),
              fill=(90, 100, 112))
    draw.text((1180, 480), "512340987", font=_font("sans_bold", 40),
              fill=(20, 26, 34))

    # The sideways left-hand column.
    _paste_rotated(
        card, (40, 380),
        ["III. ORGAN DONATION:", "I WILL NOT DONATE ANY ORGAN"],
        _font("sans", 24), (30, 40, 52),
    )
    _paste_rotated(
        card, (130, 300),
        [
            "IV. IN CASE OF EMERGENCY NOTIFY:",
            "NAME: MARIA S DELA CRUZ",
            "ADDRESS: 123 MABINI ST QUEZON CITY",
            "TEL. NO.: 09171234567",
        ],
        _font("sans", 24), (30, 40, 52),
    )

    # The 2D barcode block, so the layout carries the same non-text region the
    # real card does. Striped rather than solid: a flat black rectangle this
    # size reads as a defect to the blur metric.
    for x in range(420, 1500, 9):
        draw.rectangle([x, 660, x + 4, 950], fill=(24, 28, 34))

    return card


# The PhilID sample's holder — the same invented person as the licence, so the
# two samples describe one plausible human rather than two. Every value here is
# made up. Real card numbers, birthdates and home addresses do not belong in a
# repository because they happened to be on the card that got photographed.
PHILSYS_PCN = "3921-4408-7716-2085"
PHILSYS_LAST = "DELA CRUZ"
PHILSYS_GIVEN = "JUAN ANTONIO"
PHILSYS_MIDDLE = "REYES"
PHILSYS_DOB = "MARCH 14, 1990"
PHILSYS_ADDRESS = ("123 MABINI ST, BARANGAY SAN ROQUE,", "QUEZON CITY, METRO MANILA")
PHILSYS_ISSUED = "04 NOVEMBER 2022"
PHILSYS_SEX = "MALE"
PHILSYS_BLOOD = "O+"
PHILSYS_MARITAL = "SINGLE"
PHILSYS_POB = ("CITY OF MANILA,", "METRO MANILA")


def _philsys_qr_payload() -> str:
    """The physical card's QR payload, shaped exactly as PSA issues it.

    Plain JSON, signed and not encrypted — so a sample can carry a real one and
    the pipeline can read it the same way it reads a card's. The signature here
    is filler of the right size and nothing verifies it; see app/qr.py for why
    nothing verifies the real one either.
    """
    payload = {
        "DateIssued": "2022-11-04",
        "Issuer": "PSA",
        "subject": {
            "Suffix": "",
            "lName": PHILSYS_LAST,
            "fName": PHILSYS_GIVEN,
            "mName": PHILSYS_MIDDLE,
            "sex": PHILSYS_SEX,
            # Best-capture finger indices: right index, left index. Read by the
            # pipeline and deliberately dropped — it is printed nowhere, so a
            # reviewer has nothing to check it against.
            "BF": "[2, 7]",
            "DOB": "1990-03-14",
            "POB": " ".join(PHILSYS_POB),
            "PCN": PHILSYS_PCN.replace("-", ""),
        },
        "signature": base64.b64encode(b"\x00" * 64).decode(),
        "alg": "Ed25519",
    }
    return json.dumps(payload)


def _qr_image(text: str, modules_px: int) -> Image.Image:
    """Render `text` as a QR code, one module to `modules_px` pixels.

    Written with zxing-cpp rather than cv2.QRCodeEncoder, which is pinned here
    at 4.10 and emits a symbol at this size that nothing will read back — not
    zxing, and not cv2's own detector either. Encoding and decoding with one
    library also means the sample cannot pass for a reason the real card would
    not share.
    """
    matrix = np.asarray(
        zxingcpp.write_barcode_to_image(
            zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode)
        )
    )
    # A quiet zone is part of the symbol, not decoration: without it a decoder
    # has no edge to find, and the card leaves one too.
    padded = cv2.copyMakeBorder(matrix, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=255)
    scaled = cv2.resize(
        padded, None, fx=modules_px, fy=modules_px, interpolation=cv2.INTER_NEAREST
    )
    return Image.fromarray(scaled).convert("RGB")


def build_philsys() -> Image.Image:
    """The front of a PhilID, laid out the way the printed one is.

    Two things here are the test. The card number carries no label at all — it
    stands alone above the photograph, which is why its spec is self-anchored —
    and every other label is a bilingual pair printed above its value, so the
    field table has to anchor downward and match "Apelyido/Last Name" rather
    than "Last Name".
    """
    card = _blank_card()
    draw = ImageDraw.Draw(card)

    draw.text((560, 34), "REPUBLIKA NG PILIPINAS", font=_font("sans_bold", 38),
              fill=(28, 60, 96))
    draw.text((610, 82), "Republic of the Philippines", font=_font("sans", 28),
              fill=(40, 70, 104))
    draw.text((470, 126), "PAMBANSANG PAGKAKAKILANLAN",
              font=_font("sans_bold", 42), fill=(24, 40, 64))
    draw.text((570, 180), "Philippine Identification Card", font=_font("sans", 30),
              fill=(40, 70, 104))

    # No label anywhere near it, and set larger than anything else on the card.
    draw.text((120, 250), PHILSYS_PCN, font=_font("sans_bold", 56), fill=(20, 26, 34))

    draw.rectangle([120, 340, 520, 850], fill=(206, 212, 218))
    draw.text((260, 570), "PHOTO", font=_font("sans", 34), fill=(140, 150, 160))

    def pair(y: int, label: str, value: str) -> None:
        draw.text((640, y), label, font=_font("sans", 28), fill=(90, 100, 112))
        draw.text((640, y + 38), value, font=_font("sans_bold", 44),
                  fill=(20, 26, 34))

    pair(300, "Apelyido/Last Name", PHILSYS_LAST)
    pair(420, "Mga Pangalan/Given Names", PHILSYS_GIVEN)
    pair(540, "Gitnang Apelyido/Middle Name", PHILSYS_MIDDLE)
    pair(660, "Petsa ng Kapanganakan/Date of Birth", PHILSYS_DOB)

    # The address runs along the foot of the card and wraps onto a second line.
    draw.text((120, 880), "Tirahan/Address", font=_font("sans", 26),
              fill=(90, 100, 112))
    for offset, line in enumerate(PHILSYS_ADDRESS):
        draw.text((120, 914 + offset * 40), line, font=_font("sans_bold", 32),
                  fill=(20, 26, 34))

    draw.text((1440, 780), "PHL", font=_font("sans_bold", 44), fill=(60, 70, 82))

    return card


def build_philsys_back() -> Image.Image:
    """The back of a PhilID: four more printed fields, and the QR code.

    The QR is a real one, encoding the payload above. It is the reason this
    sample exists twice over — it repeats the front's name, birth date and card
    number in a form that cannot be misread, and the pipeline is expected to
    prefer it and to say so when the two disagree.
    """
    card = _blank_card()
    draw = ImageDraw.Draw(card)

    def pair(y: int, label: str, value: str) -> None:
        draw.text((100, y), label, font=_font("sans", 26), fill=(90, 100, 112))
        draw.text((100, y + 34), value, font=_font("sans_bold", 40),
                  fill=(20, 26, 34))

    pair(120, "Araw ng pagkakaloob/Date of Issue", PHILSYS_ISSUED)
    pair(260, "Kasarian/Sex", PHILSYS_SEX)
    pair(400, "Uri ng Dugo/Blood Type", PHILSYS_BLOOD)
    pair(540, "Kalagayang Sibil/Marital Status", PHILSYS_MARITAL)

    draw.text((100, 680), "Lugar ng Kapanganakan/Place of Birth",
              font=_font("sans", 26), fill=(90, 100, 112))
    for offset, line in enumerate(PHILSYS_POB):
        draw.text((100, 714 + offset * 44), line, font=_font("sans_bold", 40),
                  fill=(20, 26, 34))

    qr = _qr_image(_philsys_qr_payload(), 6)
    card.paste(qr, (CARD_W - qr.width - 90, 150))

    draw.text((100, 872), "If found, please return to the nearest",
              font=_font("sans", 26), fill=(60, 70, 82))
    draw.text((100, 908), "PSA Office.", font=_font("sans", 26), fill=(60, 70, 82))
    draw.text((1180, 908), "www.psa.gov.ph", font=_font("sans", 26),
              fill=(60, 70, 82))

    return card


def _td3_lines() -> tuple[str, str]:
    """A TD3 passport MRZ with every check digit computed correctly."""
    line1 = "P<PHLDELA<CRUZ<<JUAN<ANTONIO<<<<<<<<<<<<<<<<".ljust(44, "<")

    number = "P1234567" + "<"  # 9 chars
    dob = "900314"
    expiry = "300314"
    personal = "".ljust(14, "<")

    n_cd = str(mrz_check_digit(number))
    d_cd = str(mrz_check_digit(dob))
    e_cd = str(mrz_check_digit(expiry))
    p_cd = str(mrz_check_digit(personal))

    line2 = f"{number}{n_cd}PHL{dob}{d_cd}M{expiry}{e_cd}{personal}{p_cd}"
    composite = line2[0:10] + line2[13:20] + line2[21:43]
    line2 += str(mrz_check_digit(composite))

    assert len(line1) == 44 and len(line2) == 44, (len(line1), len(line2))
    return line1, line2


def build_mrz() -> Image.Image:
    card = _blank_card()
    draw = ImageDraw.Draw(card)

    draw.text((60, 45), "PASSPORT", font=_font("sans_bold", 36), fill=(28, 60, 96))
    _label_value(draw, 60, 170, "Surname", "DELA CRUZ")
    _label_value(draw, 60, 290, "Given Names", "JUAN ANTONIO")
    _label_value(draw, 60, 410, "Date of Birth", "14/03/1990")

    line1, line2 = _td3_lines()
    mrz_font = _font("mono", 46)
    # Kept just below the 250 blown-out cutoff; a pure-white band would trip
    # the glare gate on the sample itself.
    draw.rectangle([0, CARD_H - 240, CARD_W, CARD_H], fill=(243, 243, 240))
    draw.text((40, CARD_H - 210), line1, font=mrz_font, fill=(10, 10, 10))
    draw.text((40, CARD_H - 130), line2, font=mrz_font, fill=(10, 10, 10))

    return card


def to_bgr(img: Image.Image) -> np.ndarray:
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def add_glare(img: Image.Image) -> Image.Image:
    """Specular highlight of the kind a laminated card throws under direct light."""
    arr = to_bgr(img).astype(np.float32)
    overlay = np.zeros(arr.shape[:2], np.float32)
    cv2.ellipse(overlay, (620, 430), (330, 210), 18, 0, 360, 1.0, -1)
    overlay = cv2.GaussianBlur(overlay, (181, 181), 0)
    arr += overlay[..., None] * 255.0
    out = np.clip(arr, 0, 255).astype(np.uint8)
    return Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB))


def main() -> None:
    good = build_good()
    good.save(HERE / "good.jpg", quality=92)

    blurred = Image.fromarray(
        cv2.cvtColor(cv2.GaussianBlur(to_bgr(good), (31, 31), 0), cv2.COLOR_BGR2RGB)
    )
    blurred.save(HERE / "blurry.jpg", quality=92)

    add_glare(good).save(HERE / "glare.jpg", quality=92)

    # An iPhone stores sensor-orientation pixels plus an EXIF tag. Orientation 6
    # means "rotate 90° clockwise to display", so the stored pixels are the
    # upright image turned 90° anticlockwise.
    rotated = good.transpose(Image.Transpose.ROTATE_90)
    exif = rotated.getexif()
    exif[274] = 6
    rotated.save(HERE / "rotated.jpg", quality=92, exif=exif)

    build_mrz().save(HERE / "mrz.jpg", quality=95)
    build_philhealth().save(HERE / "philhealth.jpg", quality=92)
    build_drivers_license().save(HERE / "drivers_license.jpg", quality=92)
    build_drivers_license_back().save(
        HERE / "drivers_license_back.jpg", quality=92
    )
    build_philsys().save(HERE / "philsys.jpg", quality=92)
    # The QR has to survive the encode, so this one is not saved at 92: JPEG
    # ringing around 6-pixel modules is exactly what a decoder cannot recover
    # from, and a sample whose QR does not read tests nothing.
    build_philsys_back().save(HERE / "philsys_back.jpg", quality=97)

    for path in sorted(HERE.glob("*.jpg")):
        print(f"{path.name:14} {path.stat().st_size // 1024:>5} KiB")


if __name__ == "__main__":
    main()
