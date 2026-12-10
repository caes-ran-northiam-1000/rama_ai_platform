#!/usr/bin/env sh
# rg88 is a client of the Rama backend (rama_server) — there is only ONE
# backend. This script no longer starts a separate uvicorn app; it verifies
# that the shared Rama backend on :8798 is up and identifies it.
set -eu
cd "$(dirname "$0")"

PORT="${RAMA_PORT:-8798}"
if curl -fsS -m 5 "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
    echo "Rama backend already running on :${PORT} — rg88 uses it directly."
    curl -fsS -m 5 "http://127.0.0.1:${PORT}/api/health" || true
    exit 0
fi

cat >&2 <<EOF
Rama backend is not responding on :${PORT}.
rg88 does not ship its own backend anymore — start the shared Rama server instead, e.g.:

    cd ../../rama-platform/backend && python -m rama_server --root ../.. serve --port ${PORT}

(or whatever launcher you normally use for rama_server.)
EOF
exit 1
