"""Generate synthetic ID captures for the Phase 3 verification.

These are stand-ins so the pipeline can be exercised end to end. They are NOT a
substitute for the calibration set described in §10 — the quality thresholds can
only be set from 30–50 real captures of the actual documents.

    python samples/make_samples.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np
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

    for path in sorted(HERE.glob("*.jpg")):
        print(f"{path.name:14} {path.stat().st_size // 1024:>5} KiB")


if __name__ == "__main__":
    main()
