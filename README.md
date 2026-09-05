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
python -m pytest       # 99 tests, no server needed
```

`verify.sh` covers readiness, auth, extraction, the quality gate, EXIF handling,
MRZ detection, the document-type catalog and per-type extraction, and — the one
that catches the worst mistake — whether `/healthz` still answers while ten
scans are in flight. If it hangs there, inference is
running on the event loop.

## Document types

The reviewer picks the ID type *before* capturing. Extraction is never guessing
what card it is holding, which buys three things a generic pass cannot have:

- **Only the fields that card carries** appear on the review form. A PhilHealth
  card has no expiry date, so there is no expiry input to leave blank.
- **Anchors are scoped to that type's vocabulary.** A licence's `licence no` is
  not a label on a PhilHealth card, so it cannot be excluded as a candidate
  value there — and `PIN` cannot be adopted by a licence.
- **Validators can assume a format the type guarantees.** The generic
  `id_number` accepts anything 6–24 characters, so it cannot tell a misread from
  a good read. A PhilHealth PIN is twelve digits or it is not a PIN.

Currently supported:

| id | fields |
| --- | --- |
| `philhealth` | PIN, name, date of birth, sex, address |
| `generic` | surname, given names, middle name, date of birth, sex, nationality, ID number, expiry, address — plus passport MRZ |

The type travels with the image (`document_type` on `/v1/scan`), and the
response echoes it back alongside `layout`, which says *how* the values were
read (`mrz_td3` / `mrz_td1` / `stacked` / `labels`). An unknown type is a 400, not a silent
fall back to `generic` — a client sending a stale id would otherwise get a
plausible response against the wrong field table.

`GET /v1/document-types` serves the catalog: types, field names, labels, order,
and which fields are optional. The frontend's picker and review form are both
driven from it rather than from a second hardcoded copy, because two
hand-maintained lists of field names will not stay in agreement with what
extraction actually returns.

**Adding a type** is one `DocumentSpec` in `backend/app/documents.py`. Nothing
else changes — the catalog endpoint, the picker, and the review form all read
from that table. The table is hardcoded on purpose: layouts change on the
issuer's schedule, and a database of them earns its keep only once editing
Python stops being the cheap option.

Each type may also carry `markers` — wording the card should show somewhere. A
capture missing all of them comes back with a `document_marker_missing` note,
which the review screen surfaces as "check you picked the right ID type". It is
advisory and never rejects: OCR missing a stylised header is far more likely
than a reviewer picking the wrong type.

## How extraction works

Three strategies, in order, each filling only what the last left empty:

1. **MRZ.** ICAO 9303 is fixed-width with a check digit on every field, so it can
   be validated *and* corrected. Deterministic parsing, not heuristics.
2. **Stacked layout.** For cards that print no field labels at all.
3. **Label-anchored OCR.** Find the block whose text fuzzy-matches a known label,
   take the nearest block to its right (or below), validate the candidate against
   the field's expected shape before accepting.

Fixed coordinate ROIs are deliberately not used — they break the first time a
card is redesigned, and break silently, producing plausible wrong values.

A field that fails validation returns `null` with a warning rather than a guess.
A reviewer skims a plausible-looking value and stops on an empty one.

MRZ detection only runs on types that declare `has_mrz`. Looking for one on a
PhilHealth card can only ever find a false positive.

### Cards with no labels

The current PhilHealth card prints no field names whatsoever. It is a bare
column of values:

```
18-201579227-3                              <- anchor
RUBIO, KITTS REY MATABARAN
MAY 10, 2001 - MALE                         <- two fields on one line
PUROK 3, LOWER LIBAS, TAGANA-AN, SURIGAO
DEL NORTE - 8403                            <- the address wraps
```

There is nothing to fuzzy-match against, so label anchoring cannot work here at
any tolerance. Instead one field's **own format** anchors the column — a
PhilHealth PIN is twelve digits and nothing else on the card is — and the rest
are read off the lines below it by position, declared as `LinePlacement` in the
field's spec. A `pattern` splits one printed line into two fields; `to_end`
takes the remaining lines, which is how a wrapped address stays whole.

This is not a coordinate ROI. It anchors on a value whose shape the card
guarantees and counts lines from there, so it survives the card moving, being
scaled, or being photographed at an angle — none of which a fixed ROI survives.

Three things it has to get right, each with a test:

- **Lines are reassembled from blocks.** OCR splits a printed line wherever the
  spacing widens, so `MAY 10, 2001 - MALE` can arrive as two or three blocks.
- **The column is filtered before lines are assembled.** A photo placeholder
  level with the address would otherwise be merged into that line and drag its
  left edge out of the column. A block to a seed's *left* at the same height
  belongs to something else on the card; one to its right continues the line.
- **Nothing above the anchor is considered**, which is what excludes the issuer
  header.

Anchors are still declared for these fields, because the older labelled PIC
design is in circulation too and label anchoring runs as the fallback. A card
only has to match one of the two.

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

**Re-check the label threshold** (`LABEL_MATCH_THRESHOLD`, currently 74) if a
document type gains labels that resemble each other. The reasoning behind the
number is in the comment above it. Short anchors deserve particular attention:
PhilHealth's `pin` is three characters, so its fuzzy neighbourhood is much wider
than a long label's. It is listed last, behind the fuller spellings, for that
reason.

**The PhilHealth field list and stack order come from one photographed card.**
PIN, name, date of birth, sex, and address are what that card shows, in that
order; the name is one line, surname first, and it is kept as one field rather
than split, because splitting it would invent structure the card does not
have. A card whose stack is ordered differently will mis-assign every line
below the point where it diverges — silently, since each value still validates.
Check the order against a handful of real cards before this is used for real,
and note that `backend/samples/philhealth.jpg` is drawn from the same single
card, so it cannot catch that class of error.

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
