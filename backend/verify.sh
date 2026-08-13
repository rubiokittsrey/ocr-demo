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
check "MRZ document is detected" "mrz_td3" \
  "$(curl -s -X POST "$HOST/v1/scan" -H "X-Service-Token: $TOKEN" \
      -F "file=@$SAMPLES/mrz.jpg" | jq -r '.document_type')"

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
