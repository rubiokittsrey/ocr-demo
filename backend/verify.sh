#!/usr/bin/env bash
# Phase 3 verification (§6). Run against an already-started server:
#
#   OMP_NUM_THREADS=2 OCR_SERVICE_TOKEN=dev-secret \
#     .venv/bin/uvicorn app.main:app --port 8000
#   ./verify.sh
#
# Do not start the frontend until this passes. Debugging OCR through a UI you
# just wrote is a bad use of an afternoon.

set -uo pipefail

HOST=${HOST:-localhost:8000}
TOKEN=${OCR_SERVICE_TOKEN:-dev-secret}
SAMPLES=${SAMPLES:-samples}
fails=0

check() {
  local label=$1 expected=$2 actual=$3
  if [[ "$actual" == "$expected" ]]; then
    printf '  ok   %-46s %s\n' "$label" "$actual"
  else
    printf '  FAIL %-46s got %s, want %s\n' "$label" "$actual" "$expected"
    fails=$((fails + 1))
  fi
}

echo "readiness"
check "/readyz reports ready" "ready" \
  "$(curl -s "$HOST/readyz" | jq -r '.status')"
check "/healthz reports alive" "alive" \
  "$(curl -s "$HOST/healthz" | jq -r '.status')"

echo "auth"
check "missing token is rejected" "401" \
  "$(curl -s -o /dev/null -w '%{http_code}' -X POST "$HOST/v1/scan" \
      -F "file=@$SAMPLES/good.jpg")"
check "wrong token is rejected" "401" \
  "$(curl -s -o /dev/null -w '%{http_code}' -X POST "$HOST/v1/scan" \
      -H "X-Service-Token: wrong" -F "file=@$SAMPLES/good.jpg")"

echo "extraction"
good=$(curl -s -X POST "$HOST/v1/scan" -H "X-Service-Token: $TOKEN" \
  -F "file=@$SAMPLES/good.jpg")
check "good capture is accepted" "ok" "$(jq -r '.status' <<<"$good")"
check "surname is extracted" "DELA CRUZ" \
  "$(jq -r '.fields.surname.value' <<<"$good")"
check "coordinates are normalised" "true" \
  "$(jq '[.blocks[].box | .x, .y, (.x+.w), (.y+.h)] | all(. >= 0 and . <= 1.000001)' \
      <<<"$good")"

echo "quality gate"
check "blurry capture is rejected" "rejected" \
  "$(curl -s -X POST "$HOST/v1/scan" -H "X-Service-Token: $TOKEN" \
      -F "file=@$SAMPLES/blurry.jpg" | jq -r '.status')"
check "blur reason is reported" "image_too_blurry" \
  "$(curl -s -X POST "$HOST/v1/scan" -H "X-Service-Token: $TOKEN" \
      -F "file=@$SAMPLES/blurry.jpg" | jq -r '.quality.reasons[0]')"

echo "exif"
check "rotated iPhone photo extracts" "DELA CRUZ" \
  "$(curl -s -X POST "$HOST/v1/scan" -H "X-Service-Token: $TOKEN" \
      -F "file=@$SAMPLES/rotated.jpg" | jq -r '.fields.surname.value')"

echo "mrz"
# `layout` is how the values were read; `document_type` is what the reviewer
# declared. Nothing is sent here, so the declared type is the default.
check "MRZ layout is detected" "mrz_td3" \
  "$(curl -s -X POST "$HOST/v1/scan" -H "X-Service-Token: $TOKEN" \
      -F "file=@$SAMPLES/mrz.jpg" | jq -r '.layout')"

echo "document types"
catalog=$(curl -s "$HOST/v1/document-types" -H "X-Service-Token: $TOKEN")
check "catalog lists philhealth" "PhilHealth ID" \
  "$(jq -r '.document_types[] | select(.id=="philhealth") | .label' <<<"$catalog")"
check "catalog names philhealth fields" "philhealth_pin" \
  "$(jq -r '.document_types[] | select(.id=="philhealth") | .fields[0].name' \
      <<<"$catalog")"
check "catalog needs the token" "401" \
  "$(curl -s -o /dev/null -w '%{http_code}' "$HOST/v1/document-types")"

philhealth=$(curl -s -X POST "$HOST/v1/scan" -H "X-Service-Token: $TOKEN" \
  -F "file=@$SAMPLES/good.jpg" -F "document_type=philhealth")
check "declared type is echoed back" "philhealth" \
  "$(jq -r '.document_type' <<<"$philhealth")"
# The declared type bounds the field table: a generic card's surname is not a
# PhilHealth field, so it must not appear.
check "response carries only that type's fields" "false" \
  "$(jq 'has("fields") and (.fields | has("surname"))' <<<"$philhealth")"
card=$(curl -s -X POST "$HOST/v1/scan" -H "X-Service-Token: $TOKEN" \
  -F "file=@$SAMPLES/philhealth.jpg" -F "document_type=philhealth")
check "philhealth PIN is extracted" "18-201579227-3" \
  "$(jq -r '.fields.philhealth_pin.value' <<<"$card")"
check "philhealth birthdate is extracted" "2001-05-10" \
  "$(jq -r '.fields.birthdate.value' <<<"$card")"
# The card prints no field labels, so this can only have come off the stack.
check "the label-free stack is used" "stacked" "$(jq -r '.layout' <<<"$card")"
check "sex is split off the birthdate line" "M" \
  "$(jq -r '.fields.sex.value' <<<"$card")"
check "the wrapped address keeps both lines" "true" \
  "$(jq '.fields.address.value | (contains("SURIGAO") and contains("8403"))' \
      <<<"$card")"
check "the card's own wording is recognised" "0" \
  "$(jq '.notes | length' <<<"$card")"
# The same card declared as something else should say so.
check "a mismatched type is flagged" "document_marker_missing" \
  "$(curl -s -X POST "$HOST/v1/scan" -H "X-Service-Token: $TOKEN" \
      -F "file=@$SAMPLES/good.jpg" -F "document_type=philhealth" \
      | jq -r '.notes[0]')"
check "unknown type is rejected" "400" \
  "$(curl -s -o /dev/null -w '%{http_code}' -X POST "$HOST/v1/scan" \
      -H "X-Service-Token: $TOKEN" -F "file=@$SAMPLES/good.jpg" \
      -F "document_type=nonsense")"

# Ten concurrent scans must not delay liveness. If /healthz hangs here,
# inference is running on the event loop — fix that before continuing.
echo "concurrency"
for _ in $(seq 10); do
  curl -s -o /dev/null -X POST "$HOST/v1/scan" \
    -H "X-Service-Token: $TOKEN" -F "file=@$SAMPLES/good.jpg" &
done

sleep 0.3
start=$(python3 -c 'import time; print(time.time())')
curl -s -o /dev/null "$HOST/healthz"
elapsed=$(python3 -c "import time; print(f'{(time.time()-$start)*1000:.0f}')")
wait

if (( elapsed < 500 )); then
  printf '  ok   %-46s %sms under load\n' "/healthz stays responsive" "$elapsed"
else
  printf '  FAIL %-46s %sms — inference is blocking the loop\n' \
    "/healthz stays responsive" "$elapsed"
  fails=$((fails + 1))
fi

echo
if (( fails == 0 )); then
  echo "all checks passed"
else
  echo "$fails check(s) failed"
fi
exit $(( fails > 0 ))
