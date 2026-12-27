#!/usr/bin/env bash
set -euo pipefail

# Phase 3 API verification (operator-run against an already-running Maya API).
# Does NOT start servers or bind ports.

BASE_URL="${BASE_URL:-}"
API_KEY="${API_KEY:-}"
MODEL_ID="${MODEL_ID:-}"
INCLUDE_MULTILINGUAL="${INCLUDE_MULTILINGUAL:-0}"
TIMEOUT="${TIMEOUT:-120}"

if [[ -z "$BASE_URL" || -z "$API_KEY" || -z "$MODEL_ID" ]]; then
  echo "Usage: BASE_URL=http://127.0.0.1:<PORT> API_KEY=... MODEL_ID=maya-coder bash scripts/deploy/verify_api.sh" >&2
  exit 2
fi

FAILURES=0
pass() { echo "[PASS] $*"; }
fail() { echo "[FAIL] $*"; FAILURES=$((FAILURES+1)); }

http_code() {
  local method="$1" url="$2" auth="${3:-}" data="${4:-}"
  if [[ -n "$data" ]]; then
    if [[ -n "$auth" ]]; then
      curl -sS -o /tmp/maya_api_body.json -w "%{http_code}" -X "$method" "$url" -H "Authorization: Bearer $auth" -H "Content-Type: application/json" -d "$data" --max-time "$TIMEOUT"
    else
      curl -sS -o /tmp/maya_api_body.json -w "%{http_code}" -X "$method" "$url" -H "Content-Type: application/json" -d "$data" --max-time "$TIMEOUT"
    fi
  else
    if [[ -n "$auth" ]]; then
      curl -sS -o /tmp/maya_api_body.json -w "%{http_code}" -X "$method" "$url" -H "Authorization: Bearer $auth" --max-time "$TIMEOUT"
    else
      curl -sS -o /tmp/maya_api_body.json -w "%{http_code}" -X "$method" "$url" --max-time "$TIMEOUT"
    fi
  fi
}

echo "== Maya LLM Factory API Verification =="
echo "base_url=${BASE_URL} model_id=${MODEL_ID}"

code=$(http_code GET "${BASE_URL}/health")
[[ "$code" == "200" ]] && pass "GET /health => 200" || fail "GET /health => ${code}"

code=$(http_code GET "${BASE_URL}/v1/models")
[[ "$code" == "401" || "$code" == "503" ]] && pass "GET /v1/models without auth rejected (${code})" || fail "GET /v1/models without auth expected 401/503 got ${code}"

code=$(http_code GET "${BASE_URL}/v1/models" "wrong-key")
[[ "$code" == "401" ]] && pass "GET /v1/models wrong key => 401" || fail "GET /v1/models wrong key => ${code}"

code=$(http_code GET "${BASE_URL}/v1/models" "$API_KEY")
if [[ "$code" == "200" ]] && grep -q "$MODEL_ID" /tmp/maya_api_body.json; then pass "GET /v1/models includes ${MODEL_ID}"; else fail "GET /v1/models check failed (${code})"; fi

code=$(http_code POST "${BASE_URL}/v1/chat/completions" "$API_KEY" '{"model":"'"$MODEL_ID"'"}')
[[ "$code" == "400" ]] && pass "invalid chat request rejected (400)" || fail "invalid chat request expected 400 got ${code}"

code=$(http_code POST "${BASE_URL}/v1/chat/completions" "$API_KEY" '{"model":"'"$MODEL_ID"'","messages":[{"role":"user","content":"Reply with exactly: MAYA_OK"}],"max_tokens":32,"temperature":0.1,"stream":false}')
if [[ "$code" == "200" ]] && grep -q "content" /tmp/maya_api_body.json; then pass "non-stream chat completion => 200 with content"; else fail "non-stream chat completion failed (${code})"; head -c 300 /tmp/maya_api_body.json; echo; fi

# streaming smoke (SSE)
curl -sS -N "${BASE_URL}/v1/chat/completions" \
  -H "Authorization: Bearer ${API_KEY}" \
  -H "Content-Type: application/json" \
  -d '{"model":"'"$MODEL_ID"'","messages":[{"role":"user","content":"Say hello in one short sentence."}],"max_tokens":32,"stream":true}' \
  --max-time "$TIMEOUT" | head -n 5 > /tmp/maya_api_stream.txt || true
if grep -q "data:" /tmp/maya_api_stream.txt; then pass "streaming response returned SSE data"; else fail "streaming response missing SSE data"; fi

if [[ "$INCLUDE_MULTILINGUAL" == "1" ]]; then
  code=$(http_code POST "${BASE_URL}/v1/chat/completions" "$API_KEY" '{"model":"'"$MODEL_ID"'","messages":[{"role":"user","content":"বাংলায় এক বাক্যে বলো তুমি কী করতে পারো।"}],"max_tokens":80,"stream":false}')
  [[ "$code" == "200" ]] && pass "Bengali prompt => 200" || fail "Bengali prompt => ${code}"
  code=$(http_code POST "${BASE_URL}/v1/chat/completions" "$API_KEY" '{"model":"'"$MODEL_ID"'","messages":[{"role":"user","content":"हिंदी में एक वाक्य में जवाब दो: तुम क्या कर सकते हो?"}],"max_tokens":80,"stream":false}')
  [[ "$code" == "200" ]] && pass "Hindi prompt => 200" || fail "Hindi prompt => ${code}"
  code=$(http_code POST "${BASE_URL}/v1/chat/completions" "$API_KEY" '{"model":"'"$MODEL_ID"'","messages":[{"role":"user","content":"Answer in one short English sentence: what can you do?"}],"max_tokens":80,"stream":false}')
  [[ "$code" == "200" ]] && pass "English prompt => 200" || fail "English prompt => ${code}"
fi

code=$(http_code GET "${BASE_URL}/v1/status" "$API_KEY")
[[ "$code" == "200" ]] && pass "GET /v1/status => 200" || fail "GET /v1/status => ${code}"

echo
if (( FAILURES > 0 )); then
  echo "API VERIFY: FAIL (${FAILURES})"
  exit 1
fi
echo "API VERIFY: PASS"
