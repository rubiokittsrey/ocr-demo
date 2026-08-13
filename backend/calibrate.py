"""Report quality metrics for real captures, so the gates can be set from
evidence rather than from first principles (§10).

    python calibrate.py ~/Desktop/id-photos/*.jpg
    python calibrate.py ~/Desktop/id-photos/          # a directory works too

Prints each capture's blur and glare alongside the current thresholds, then
summarises where the thresholds would have to sit to admit everything shown.
Run it over 30-50 captures that deliberately include blurry, glare-hit, angled,
and dim ones, note which ones actually extracted correctly, and set each
threshold where the good and bad distributions separate.
"""

from __future__ import annotations

import sys
from pathlib import Path

from app.config import get_settings
from app.preprocess import (
    DecodeError,
    decode_image,
    downscale_for_measurement,
    measure_quality,
)

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".heic", ".webp", ".bmp"}


def collect(args: list[str]) -> list[Path]:
    paths: list[Path] = []
    for arg in args:
        path = Path(arg).expanduser()
        if path.is_dir():
            paths.extend(
                p for p in sorted(path.iterdir()) if p.suffix.lower() in IMAGE_SUFFIXES
            )
        elif path.is_file():
            paths.append(path)
        else:
            print(f"skipping {arg}: not found", file=sys.stderr)
    return paths


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2

    paths = collect(sys.argv[1:])
    if not paths:
        print("no images found", file=sys.stderr)
        return 1

    settings = get_settings()
    print(
        f"current gates: blur >= {settings.blur_threshold}, "
        f"glare <= {settings.glare_threshold}\n"
    )
    # `sat` is the raw saturated fraction: high on any pale card, and not gated
    # on. It is shown because a large gap between it and `glare` is the signature
    # of a bright-but-clean capture.
    print(f"{'file':32} {'blur':>9} {'glare':>9} {'sat':>9}  verdict")
    print("-" * 78)

    blurs: list[float] = []
    glares: list[float] = []

    for path in paths:
        try:
            # Same path the service measures on, so these numbers match it.
            image = downscale_for_measurement(decode_image(path.read_bytes()), settings)
        except (DecodeError, OSError) as exc:
            print(f"{path.name[:32]:32} {'—':>9} {'—':>9} {'—':>9}  unreadable: {exc}")
            continue

        quality = measure_quality(image, settings)
        blurs.append(quality.blur_score)
        glares.append(quality.glare_ratio)

        verdict = "ok" if quality.passed else ", ".join(quality.reasons)
        print(
            f"{path.name[:32]:32} {quality.blur_score:9.1f} "
            f"{quality.glare_ratio:9.5f} {quality.saturated_ratio:9.5f}  {verdict}"
        )

    if not blurs:
        return 1

    print("-" * 78)
    print(f"blur   min {min(blurs):.1f}  median {sorted(blurs)[len(blurs) // 2]:.1f}  "
          f"max {max(blurs):.1f}")
    print(f"glare  min {min(glares):.5f}  median {sorted(glares)[len(glares) // 2]:.5f}  "
          f"max {max(glares):.5f}")
    print(
        "\nTo admit every capture above, the gates would need to be at least "
        f"as loose as:\n  OCR_BLUR_THRESHOLD={min(blurs) * 0.9:.0f}\n"
        f"  OCR_GLARE_THRESHOLD={max(glares) * 1.1:.3f}\n"
        "\nDo not just paste those in. They admit everything, including captures\n"
        "that will not extract. Separate the ones that read correctly from the\n"
        "ones that did not, and put each threshold between the two groups."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
