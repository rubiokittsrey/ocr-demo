"""Decode, orient, normalise size, and measure capture quality.

Pure image functions — no HTTP, no settings side effects.
"""

from __future__ import annotations

import io

import cv2
import numpy as np
from PIL import Image, ImageOps

from .config import Settings
from .schemas import Quality


class DecodeError(ValueError):
    """Raised when the upload is not a decodable image."""


def decode_image(data: bytes) -> np.ndarray:
    """Decode to a BGR ndarray, honouring EXIF orientation.

    Decoding goes through Pillow rather than cv2.imdecode because OpenCV
    ignores the EXIF orientation tag and iOS uploads are routinely rotated.
    """
    try:
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img)
            arr = np.array(img.convert("RGB"))
    except Exception as exc:
        raise DecodeError(f"could not decode image: {exc}") from exc

    if arr.size == 0:
        raise DecodeError("decoded image is empty")

    return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)


def normalise_size(img: np.ndarray, settings: Settings) -> np.ndarray:
    """Clamp the long edge into [min_long_edge, max_long_edge].

    Downscale with INTER_AREA, upscale with INTER_CUBIC. Downscaling caps cost
    on 12 MP phone photos; upscaling small crops measurably helps recognition
    of small print, which wants roughly 20px of text height.
    """
    h, w = img.shape[:2]
    long_edge = max(h, w)
    if long_edge == 0:
        raise DecodeError("image has a zero dimension")

    if long_edge > settings.max_long_edge:
        scale = settings.max_long_edge / long_edge
        interp = cv2.INTER_AREA
    elif long_edge < settings.min_long_edge:
        scale = settings.min_long_edge / long_edge
        interp = cv2.INTER_CUBIC
    else:
        return img

    new_w = max(1, round(w * scale))
    new_h = max(1, round(h * scale))
    return cv2.resize(img, (new_w, new_h), interpolation=interp)


def downscale_for_measurement(img: np.ndarray, settings: Settings) -> np.ndarray:
    """Clamp the long edge downwards only, for the quality metrics.

    Quality must not be measured on upscaled pixels. INTER_CUBIC overshoots at
    edges, which invents blown-out pixels the capture never had — upscaling a
    clean 640px webcam frame to 1200px manufactures a glare ratio of ~0.004 out
    of nothing — while the same smoothing drags the Laplacian variance down and
    makes a sharp frame look blurry. A low-resolution camera would be penalised
    twice for the server's own resampling.

    Above min_long_edge this is identical to normalise_size, so only small
    captures take a different path.
    """
    h, w = img.shape[:2]
    long_edge = max(h, w)
    if long_edge == 0:
        raise DecodeError("image has a zero dimension")
    if long_edge <= settings.max_long_edge:
        return img

    scale = settings.max_long_edge / long_edge
    return cv2.resize(
        img,
        (max(1, round(w * scale)), max(1, round(h * scale))),
        interpolation=cv2.INTER_AREA,
    )


# Greyscale level at or above which a pixel counts as saturated. JPEG ringing
# and paper texture push clean whites to about here, so a stricter cutoff would
# mostly measure compression.
_SATURATION_LEVEL = 250

# Erosion kernel as a fraction of the long edge. Scaled rather than fixed so the
# measure means the same thing on a 560px scan and a 2000px phone photo.
_GLARE_KERNEL_FRACTION = 0.02


def measure_quality(img: np.ndarray, settings: Settings) -> Quality:
    """Blur and glare metrics, both on greyscale.

    Glare matters more than it sounds: laminated IDs under direct light produce
    specular highlights that swallow entire fields, and the browser cannot offer
    torch control on iOS to work around it.

    Glare is measured as the fraction of the frame covered by *concentrated*
    saturated regions, not by counting bright pixels globally. Counting globally
    measures pale-card-ness, not glare: most ID cards are light coloured, and a
    well-lit scan of one puts 13–17% of its pixels above the saturation cutoff
    with no hotspot anywhere. Eroding the saturated mask first removes the
    sprawling, text-threaded background — which survives nothing — and keeps
    solid highlights, which are what actually swallow a field.

    Known limitation: this leans on ID cards carrying guilloche texture, which
    is what breaks up their bright areas. A genuinely featureless pale region —
    a blank white margin, or a template's empty photo placeholder — is
    indistinguishable from a highlight by pixel statistics alone, because in
    both cases there is no detail present. Nothing here can separate "white
    space" from "detail that glare erased" without knowing what should have
    been there.
    """
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    blur = float(cv2.Laplacian(gray, cv2.CV_64F).var())

    saturated = (gray >= _SATURATION_LEVEL).astype(np.uint8)
    size = max(3, round(max(gray.shape) * _GLARE_KERNEL_FRACTION) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    glare = float(cv2.erode(saturated, kernel).mean())

    reasons: list[str] = []
    if blur < settings.blur_threshold:
        reasons.append("image_too_blurry")
    if glare > settings.glare_threshold:
        reasons.append("too_much_glare")

    h, w = img.shape[:2]
    return Quality(
        blur_score=round(blur, 2),
        glare_ratio=round(glare, 5),
        saturated_ratio=round(float(saturated.mean()), 5),
        width=w,
        height=h,
        passed=not reasons,
        reasons=reasons,
    )
