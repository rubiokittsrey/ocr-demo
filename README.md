# ID scanning prototype

Captures an ID document in the browser, extracts text server-side with RapidOCR,
and presents the result for human review.

> The system speeds up data entry. It does not replace it.

Every scan produces a pre-filled, editable form. Low-confidence fields are
flagged. A human confirms before anything is committed. There is no
presentation-attack detection, screen-replay detection, or tamper checking here —
their absence is why the design ends with a reviewer.

```
frontend/   React + Vite + TS — camera, resize, review form
backend/    FastAPI + RapidOCR — pure function: image in, structured fields out
```

## Running it

Two terminals. The backend first.

```bash
cd backend
python3.13 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# rapidocr-onnxruntime depends on the GUI build of OpenCV, so displace it.
pip uninstall -y opencv-python
pip install --force-reinstall --no-deps opencv-python-headless==4.10.0.84

cp .env.example .env
python samples/make_samples.py          # synthetic captures for verification

# Thread caps matter: ONNX Runtime and OpenMP each try to claim every core.
export OMP_NUM_THREADS=2
export OCR_SERVICE_TOKEN=dev-secret
uvicorn app.main:app --reload --port 8000
```

Then the frontend.

```bash
cd frontend
npm install
npm run dev            # http://localhost:5173
```

The frontend defaults to `http://localhost:8000` and the token `dev-secret`.
Override via `.env.local` — see `frontend/.env.example`.

Once both halves install cleanly, `./dev.sh` does the above in one terminal:

```bash
./dev.sh                # both servers, logs interleaved, Ctrl-C stops both
./dev.sh start -d       # detached — returns the shell
./dev.sh stop           # stop both
./dev.sh status
./dev.sh logs [backend|frontend]
```

It caps `OMP_NUM_THREADS`, creates `backend/.env` from the example if missing,
refuses to start over a port that is already held, and stops each server by
process group — otherwise `uvicorn --reload`'s worker survives its parent and
keeps port 8000. Pids and logs live in `.dev/`. It is a convenience over the
two-terminal setup, not a replacement for understanding it: when something
fails to start, the error is in `.dev/backend.log`.

## Verifying the backend

Do this before touching the frontend. Debugging OCR through a UI you just wrote
is a bad use of an afternoon.

```bash
cd backend
./verify.sh            # needs the server running, plus curl and jq
python -m pytest       # 63 tests, no server needed
```

`verify.sh` covers readiness, auth, extraction, the quality gate, EXIF handling,
MRZ detection, and — the one that catches the worst mistake — whether `/healthz`
still answers while ten scans are in flight. If it hangs there, inference is
running on the event loop.

## How extraction works

Two strategies, in order:

1. **MRZ.** ICAO 9303 is fixed-width with a check digit on every field, so it can
   be validated *and* corrected. Deterministic parsing, not heuristics.
2. **Label-anchored OCR.** Find the block whose text fuzzy-matches a known label,
   take the nearest block to its right (or below), validate the candidate against
   the field's expected shape before accepting.

Fixed coordinate ROIs are deliberately not used — they break the first time a
card is redesigned, and break silently, producing plausible wrong values.

A field that fails validation returns `null` with a warning rather than a guess.
A reviewer skims a plausible-looking value and stops on an empty one.

Adding a document type is a config change: extend `FIELD_ANCHORS` in
`backend/app/extract.py`.

## Before this is used for real

**Calibrate the quality gates.** `blur_threshold: 100` and
`glare_threshold: 0.10` are starting points, not truths — both are sensitive to
resolution and to how much of the frame the card fills, and the glare default
rests on only two real images so far. Collect 30–50 real captures including
blurry, glare-hit, angled, and dim ones, then:

```bash
cd backend
.venv/bin/python calibrate.py ~/path/to/captures/
```

That reports `blur_score` and `glare_ratio` per capture using the same code path
the service measures on. Note which ones actually extracted correctly, and set
each threshold where the good and bad distributions separate. This is worth an
hour and cannot be done from first principles. The synthetic samples in
`backend/samples/` exercise the pipeline; they are not a calibration set.

Both gates can be moved without editing code:

```bash
export OCR_GLARE_THRESHOLD=0.15
export OCR_BLUR_THRESHOLD=60
```

**What the glare metric actually measures.** Not brightness — the fraction of
the frame covered by *concentrated* saturated regions. Counting bright pixels
globally measures pale-card-ness: most IDs are light coloured, and a clean scan
of one puts 13–17% of its pixels above the saturation cutoff with no hotspot
anywhere. The saturated mask is eroded first, which removes the sprawling,
texture-threaded background and keeps solid highlights.

This leans on ID cards carrying guilloche texture, which is what breaks up their
bright areas. A genuinely featureless pale region — a blank margin, a template's
empty photo placeholder — still reads as a highlight, because pixel statistics
cannot separate "white space" from "detail that glare erased". `calibrate.py`
prints the raw `sat` column alongside `glare` so the two are distinguishable
when you are setting thresholds: a large gap between them is the signature of a
bright-but-clean capture.

**Re-check the label threshold** (`LABEL_MATCH_THRESHOLD`, currently 74) if the
anchor table gains labels that resemble each other. The reasoning behind the
number is in the comment above it.

**Images are not persisted.** If that changes, encrypt at rest with a short
retention window, and make it a deliberate decision rather than a side effect —
holding ID photos server-side is a meaningfully different liability profile from
on-device extraction.

## Prototype shortcuts

These are local-only and named so they don't quietly become production:

- **React calls FastAPI directly.** In production the path is
  `React → Express → FastAPI` with FastAPI unreachable from the internet. The
  `X-Service-Token` header is in place already so the contract does not change
  when Express is inserted.
- **The service token is in the client bundle.** Only acceptable because the
  service is local. Express holds it in production.
- **CORS is open to `localhost:5173`.** Marked in `backend/app/main.py`; it goes
  away once Express fronts the service.

## Deviations from the build guide

Three pins in the guide do not hold on this machine, and one threshold did not
survive contact with its own example:

- **`numpy==1.26.4` → `2.5.2`.** No cp313 wheel exists for 1.26.4; it compiles
  from source and needs a toolchain. Verified against `rapidocr-onnxruntime`
  1.4.4 with real inference, not just an import.
- **Python 3.13, not 3.14.** 3.14 is the system default here, and neither
  ONNX Runtime nor the pinned OpenCV ship wheels for it.
- **`opencv-python-headless` alone is not enough.** `rapidocr-onnxruntime` hard-
  depends on `opencv-python`, so the GUI build arrives transitively and must be
  displaced afterwards — both wheels provide the same `cv2` module. See the note
  in `requirements.txt`.
- **Label fuzzy threshold 80 → 74.** The guide's own examples score below 80:
  `"Sumame"` vs `"surname"` is 76.9 and `"Bmhdate"` vs `"birthdate"` is 75.0.
  The nearest false positive across the anchor table is `"Date of Birth"` vs
  `"date of expiry"` at 69.6, so 74 separates the two populations.
