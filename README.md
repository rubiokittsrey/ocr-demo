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
./dev.sh start --lan    # also reachable from other devices on this network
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

### Testing on a phone

Both servers bind to loopback by default. `--lan` binds them to every interface
instead, and prints the URL to open on the other device. It also overrides two
settings that would otherwise point the phone at itself: `VITE_OCR_BASE_URL`,
so the bundle calls this machine rather than `localhost`, and
`OCR_CORS_ORIGINS`, so the backend accepts that origin. Both are passed as
environment variables, which take precedence over `.env`, so nothing on disk
changes and a plain `./dev.sh` is loopback-only again.

The address is read from whichever interface holds the default route, so it
follows a move between Wi-Fi and Ethernet — but it is a DHCP lease, and a
device that gets a new one needs the servers restarted to pick it up. macOS may
also ask to allow incoming connections the first time.

Capture works over plain HTTP because the capture control is an
`<input type="file" capture="environment">`, which hands off to the phone's own
camera app. A future move to `getUserMedia` would need HTTPS: browsers only
grant camera access on a secure origin, and `localhost` is the one exemption.

Note what this exposes. The shared secret ships in the bundle, so on `--lan`
anyone on the network can reach the scanning service and post images to it.
That is a stated prototype shortcut ("The service token is in the client
bundle", below) and it holds on a home or office network; it does not hold on
an untrusted one.

## Verifying the backend

Do this before touching the frontend. Debugging OCR through a UI you just wrote
is a bad use of an afternoon.

```bash
cd backend
./verify.sh            # needs the server running, plus curl and jq
python -m pytest       # 233 tests, no server needed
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
| `drivers_license` | **front:** last name, first name, middle name (split from one printed line), nationality, sex, date of birth, weight, height, address, licence number, expiration date, agency code, blood type, eyes colour, DL codes, conditions<br>**back:** serial number, organ donation, emergency contact name / address / number |
| `philsys` | **front:** card number, last name, given names, middle name, suffix, date of birth, address<br>**back:** date of issue, sex, blood type, marital status, place of birth<br>**QR:** name, suffix, date of birth, sex, place of birth, card number, date of issue |
| `generic` | surname, given names, middle name, date of birth, sex, nationality, ID number, expiry, address — plus passport MRZ |

The type travels with the image (`document_type` on `/v1/scan`), and the
response echoes it back alongside `layout`, which says *how* the values were
read (`mrz_td3` / `mrz_td1` / `stacked` / `labels`). An unknown type is a 400, not a silent
fall back to `generic` — a client sending a stale id would otherwise get a
plausible response against the wrong field table.

`GET /v1/document-types` serves the catalog: types, field names, labels, order,
which fields are optional, and which face each is printed on. The frontend's
picker, capture steps, and review form are all driven from it rather than from a
second hardcoded copy, because two hand-maintained lists of field names will not
stay in agreement with what extraction actually returns. A type whose entry says
`has_back` is captured twice — see [Cards with two faces](#cards-with-two-faces).

**Field order is canonical, not per card.** Every type answers in one order —
first name, middle name, last name, suffix, address, place of birth, date of
birth, sex, nationality, height, weight, blood type, then the emergency
contact's name, address and number — limited to the slots that type actually
fills. A card that prints nothing for a slot simply has no such field: nothing
is invented to pad the shape out. What a card carries that the order has no
slot for — a PhilHealth PIN, a licence number, a PhilSys card number — follows
the canonical block in the order it is printed, because dropping it would throw
away something the card actually provides. `CANONICAL_ORDER` in
`documents.py` is the single place that order is written down; the catalog, the
review form, the confirmed list and the `fields` map of every scan response all
take it from there.

Two of these cards print the name as one line — `RUBIO, KITTS REY MATABARAN` —
and the two handle it differently.

- **PhilHealth** answers it as one field, `full_name`, sorted where the name
  group starts.
- **The licence** answers it split into `last_name`, `first_name` and
  `middle_name`, and does not offer the whole line. The printed comma marks where
  the surname ends, so the surname is a read. Nothing marks where the middle name
  begins, so the last word is taken as the middle name: Philippine middle names
  are usually the mother's one-word maiden surname, but "DELA CRUZ" exists. Both
  given-name parts are capped at confidence 0.5, so the reviewer is always asked
  to confirm the split whatever the OCR score was. A line with no comma is not
  split, and the read value appears in the warning instead. See
  `_split_surname_first` in `extract.py`.

Only the parts are answered because a whole line kept beside them would go stale
as soon as a reviewer corrected one of them.

Height is the one value converted on the way out: the licence prints metres
(`1.60`), the record answers centimetres (`160`). Parsing still follows the
card, so a decimal point OCR drops is still recovered — see
`validate_height_cm`.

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

A fourth input sits outside that order because it is not read from either face
in isolation: the national ID's **QR code**, decoded from the back and merged
once both faces are in one map — see
[The QR on the back is readable](#the-qr-on-the-back-is-readable-and-unverified).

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

### Cards that label in rows

The LTO driver's licence is the opposite case: every value is labelled, but the
labels sit in rows *above* their values, up to five to a line.

```
Nationality  Sex  Date of Birth  Weight (kg)  Height(m)
PHL          M    1996/10/23     57           1.60
```

Anchoring rightward from `Nationality` lands on `Sex` — the next label along —
and the block after that is a value belonging to a different field. So every
field on this type sets `direction="below"`, which is what that knob is for.

Two failure modes come with that shape, and both are tested:

- **A merged label row.** OCR sometimes returns the whole row as one block.
  Matching `Nationality` at the head of it would leave `Sex Date of Birth
  Weight (kg) Height(m)` standing as the value — and that passes a name
  validator cleanly. A remainder that begins with another of the card's own
  labels is refused, so the field comes back empty instead.
- **Short anchors that match values.** `NONE`, the usual `Conditions` value,
  scores 75 against the anchor `name` — over the 74 threshold — and would be
  filtered out as another field's label. The licence anchors its name field on
  the full phrase the card prints, `Last Name, First Name, Middle Name`, and
  never on `name` alone.

The address is the one field that wraps. A label-anchored field marked
`multiline` takes the lines below the one it matched, stopping at the next
label, because that is what the card itself uses to end a field. It is set only
on types whose layout is known: on an unfamiliar card the text under a value is
as likely to be something else entirely, which is why `generic` does not set it.

### Cards with two faces

A type may declare `back_fields`. That makes it a second capture, not a second
document type: one ID is one record, and a serial number filed away from the
licence number it cross-checks is worth much less than one filed beside it.

The two faces share nothing. Not the field table, not the label vocabulary, and
not the blocks, because they are two photographs. Scoping the vocabulary per
face is not tidiness — the licence's back prints `NAME:` for the emergency
contact, and `NONE`, the Conditions value on the front, scores 75 against the
anchor `name`. Pooled, the front's value would be filtered away as a label
belonging to the other side of the card.

```
POST /v1/scan   file=<front>  file_back=<back>  document_type=drivers_license
```

`file_back` is optional on every type, and a 400 on types that declare no back.
What comes back is one merged field map in the canonical order above, each
field carrying the `side` it was read from, plus `back_blocks` and
`back_quality` alongside the front's. Block ids from the back are prefixed, so one field map indexes both
captures without collisions.

Three rules the flow follows, each with a test:

- **A bad back never costs a good front.** The front carries the identity, so a
  back that fails its quality gates comes back as a `back_image_rejected` note
  with its fields empty — not as a rejected scan. The client re-prompts for the
  second frame only, and the reviewer can skip it entirely and type those fields.
- **Every declared field is present either way.** A front-only scan of a
  two-sided type returns the back's fields empty, warned as not captured. The
  review form renders one input per field whether or not the photo was taken.
- **The same face twice is flagged.** `back_markers` is wording unique to the
  back — `in case of emergency`, not `land transportation office`, which is
  printed on both — so photographing the front twice raises
  `back_marker_missing` rather than passing silently.

### Cards that label in two languages

The PhilID prints a bilingual pair above every value — `Apelyido/Last Name`,
`Petsa ng Kapanganakan/Date of Birth` — in one left-aligned column, so it reads
like the licence and anchors downward for the same reason.

Two things about it are its own:

- **The card number carries no label at all.** It stands alone above the
  photograph, so there is nothing to anchor to. It is found by its own format
  instead (`self_anchored`), which is only safe because sixteen digits in four
  groups is a shape nothing else on the card has.
- **The whole printed pair is the anchor.** `Apelyido/Last Name` is matched as
  written, with the slash stripped. Matching on `last name` alone would score
  the label row against itself; the English half is kept only as a fallback for
  a capture where OCR split the pair.

**The 16-digit number on the front is the card number (PCN), not the PhilSys
Number.** The permanent 12-digit PSN is microprinted on the back precisely so it
is not casually captured, and [RA 11055](https://philsys.gov.ph/philsys-number/)
puts criminal penalties behind collecting it. The PCN validator therefore
rejects twelve digits rather than accepting them as a short read — the length
check is a privacy boundary, not only a misread catcher.

### The QR on the back is readable, and unverified

The exact opposite of the licence's barcode below, and worth reading for it.
The PhilID's QR is plain JSON, signed but not encrypted:

```json
{"DateIssued": "2022-11-04", "Issuer": "PSA",
 "subject": {"Suffix": "", "lName": "...", "fName": "...", "mName": "...",
             "sex": "MALE", "BF": "[2, 7]", "DOB": "1990-03-14",
             "POB": "...", "PCN": "3921440877162085"},
 "signature": "...", "alg": "Ed25519"}
```

So the QR is **on the back and mostly about the front**: the name, the birth
date and the card number are printed on face one and repeated in the code on
face two. That is why it is merged after both captures are in one field map
rather than inside either side's extraction, and why a `pcn` sourced `barcode`
still reports `side: front` — that is the face a reviewer should be looking at
to check it.

**Where it speaks, it wins.** Reed-Solomon means the payload is recovered
exactly or not at all; there is no QR equivalent of reading `0` as `O`. It
outranks the print for the same reason the MRZ does — and it goes through the
same validators, because a payload is a licence to skip guessing, not to skip
checking. The fields it does not carry — address, blood type, marital status —
stay with the print.

**Where it disagrees with the print, both are reported.** The field takes the
payload's value and carries the printed one in its warning, and the response
notes `qr_disagrees_with_print`. The comparison ignores spacing: PP-OCR drops
the spaces inside bold set text, so `DELACRUZ` against `DELA CRUZ` is the
recogniser's spacing and not the card's content, and flagging it would fire on
nearly every genuine scan.

**It is not evidence the card is genuine.** Nothing here verifies the Ed25519
signature. Doing so needs a crypto dependency and PSA's public key, and the key
in circulation comes from [PhilSys Check](https://verify.philsys.gov.ph/) rather
than from a PSA publication — a stale one would mark every real card as forged,
which is worse than not checking. Unverified, the payload is *self-asserted*:
anyone can print a card whose QR agrees with it perfectly. What the cross-check
catches is a card whose two faces disagree, never a consistent fake. A payload
carrying no signature at all is flagged (`qr_payload_unsigned`), because every
PSA-issued one has one.

Only the physical card's payload is read. The ePhilID paper printout carries a
different encoding — base45, deflate, CBOR — and is a different document with a
different capture flow.

**OpenCV cannot read it.** A signed payload puts the symbol at 73×73 modules or
more, and `cv2.QRCodeDetector` returns an empty string on every one of them,
including a clean synthetic render at 6 pixels per module. That is the whole
reason `zxing-cpp` is a dependency; it ships as a self-contained wheel with no
system `libzbar` to install.

### The barcode on the back is encrypted

It decodes: a valid PDF417, 1024 bytes, 6% ECC, read off a phone photo of a real
card. What comes out is not readable. The payload carries 7.82 bits of entropy
per byte across 254 distinct values, has no compression or container header, and
contains none of the card's own values — not the name, the licence number, the
serial number, or `PHL`.

This is worth stating plainly because the assumption runs the other way. A US or
Canadian licence carries an [AAMVA](https://www.aamva.org/) barcode in plain
text, and reading it beats OCR outright, the way an MRZ does. The LTO's does not
work like that: it is a fixed-size encrypted blob for LTO's own readers, the
same shape as South Africa's. Reports that it holds the holder's fingerprints
and photograph are consistent with the size. Without the issuer's key there is
nothing in it, so the text on the card is all there is to read.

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
order; the name is one line, surname first, and it is kept as one field. The
licence splits the same kind of line, but only with the split flagged as a
guess (see [Document types](#document-types)); PhilHealth has not had that
change made. A card whose stack is ordered differently will mis-assign every line
below the point where it diverges — silently, since each value still validates.
Check the order against a handful of real cards before this is used for real,
and note that `backend/samples/philhealth.jpg` is drawn from the same single
card, so it cannot catch that class of error.

**The national ID field table is the current card, and the QR is unverified.**
The fields, their bilingual labels, and the QR payload's shape were taken from
the PhilID in circulation now. Two things are worth doing before this is trusted
in anger. Verify the signature: it needs an Ed25519 dependency and PSA's public
key, and once a key can be sourced and rotated safely, `qr_read` stops meaning
"transcribed accurately" and starts meaning "issued by PSA". And decide what
happens to the payload's `BF` — the best-capture finger indices, which this
service reads and deliberately drops, because it is biometric metadata printed
nowhere on the card and a reviewer has nothing to check it against.

**The licence field table is the current card.** The fields, their labels, and
the DL-code and condition legends were taken from the LTO card in circulation
now and checked against a real one, front and back. A licence printing
`Restrictions` and numeric codes is the superseded design: `dl_codes` will
reject its values rather than mis-read them, which is the intended behaviour but
means that card needs its own type.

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
  service is local — `./dev.sh --lan` widens "local" to everyone on the
  network. Express holds it in production.
- **CORS is open to `localhost:5173`.** Marked in `backend/app/main.py`; it goes
  away once Express fronts the service. `--lan` swaps in the LAN origin for the
  run rather than adding to it, so only one frontend origin is ever allowed.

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
