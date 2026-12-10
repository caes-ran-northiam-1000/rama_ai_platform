#!/usr/bin/env bash
set -euo pipefail

if [[ $# -gt 1 || "${1:-}" == "--help" ]]; then
  echo "usage: semantic_check.sh [BASE_URL]" >&2
  exit $(( $# > 1 ? 2 : 0 ))
fi

BASE_URL="${1:-${RAMA_BASE_URL:-http://127.0.0.1:8798}}"
USERNAME="${RAMA_OWNER_USERNAME:-}"
PASSWORD="${RAMA_OWNER_PASSWORD:-}"
if [[ -n "$PASSWORD" && -z "$USERNAME" ]]; then
  read -r -p "Owner username: " USERNAME
fi
if [[ -n "$USERNAME" && -z "$PASSWORD" ]]; then
  read -r -s -p "Owner password: " PASSWORD
  echo
fi

python3 - "$BASE_URL" "$USERNAME" "$PASSWORD" <<'PY'
import http.cookiejar
import json
import sys
import urllib.error
import urllib.request

base, username, password = sys.argv[1:]
question = "How do linear and angular impulse govern the response of an extended body struck at an off-center point?"
jar = http.cookiejar.CookieJar()
client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
csrf_token = ""

def post(path, body):
    global csrf_token
    headers = {"Content-Type": "application/json"}
    if csrf_token:
        headers["X-CSRF-Token"] = csrf_token
    request = urllib.request.Request(
        base.rstrip("/") + path,
        data=json.dumps(body).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with client.open(request, timeout=120) as response:
            return json.loads(response.read())
    except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"{path} failed: {exc}") from exc

try:
    if not username or not password:
        login = post("/api/auth/dev-login", {})
    else:
        login = post("/api/auth/login", {"username": username, "password": password})
    if not login.get("user"):
        raise RuntimeError("Login did not return a user.")
    csrf_token = str(login.get("csrf_token") or "")
    result = post("/api/knowledge/search", {"query": question, "limit": 10})
    rows = result.get("results")
    retrieval = result.get("retrieval")
    if not isinstance(rows, list) or not isinstance(retrieval, dict):
        raise RuntimeError("Search response is missing results or retrieval metadata.")
    ids = sorted({str(row.get("record_id")) for row in rows
                  if isinstance(row, dict) and row.get("record_id")})
    mismatch_count = retrieval.get("embedding_mismatch_count", 0)
    print("source_record_ids: " + ",".join(ids))
    print("vectorstore.embedding_mismatch: " + str(mismatch_count))
    if "59f331a0-ad48-5bc5-aa38-73a57dcc119d" not in ids:
        print("FAIL expected impulse record was not returned")
        raise SystemExit(1)
    if mismatch_count != 0:
        print("FAIL embedding mismatch count is not zero")
        raise SystemExit(1)
    print("PASS semantic_check")
except Exception as exc:
    print(f"FAIL {exc}", file=sys.stderr)
    raise SystemExit(1)
PY
