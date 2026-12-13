#!/bin/sh
# Build a static, read-only snapshot of the dashboard (simulated showcase recording) that any
# static host can serve, for example Cloudflare Pages:
#   sh tools/build-static-demo.sh dist/pages
#   wrangler pages deploy dist/pages --project-name chronoscope --branch main
# The snapshot is fixed: changing the budget or window in the UI does not re-run the analysis.
# For the live version run the Dockerfile or `make demo`.
set -eu
OUT=${1:-dist/pages}
PORT=${PORT:-8769}
B=http://127.0.0.1:$PORT
# On Windows "python3" may be the Microsoft Store stub, so check that it really runs.
if [ -z "${PYTHON:-}" ]; then
  if python3 -c pass >/dev/null 2>&1; then PYTHON=python3; else PYTHON=python; fi
fi
cd "$(dirname "$0")/.."
rm -rf "$OUT" && mkdir -p "$OUT/api"
cp host/chronoscope/web/* "$OUT/"
PYTHONPATH=host $PYTHON -m chronoscope serve --replay samples/showcase.ndjson --public --port "$PORT" &
PID=$!
trap 'kill $PID 2>/dev/null' EXIT
i=0; until curl -sf "$B/api/info" >/dev/null; do i=$((i+1)); [ $i -lt 50 ] || exit 1; sleep 0.2; done
curl -sf "$B/api/info" -o "$OUT/api/info"
curl -sf "$B/api/state?budget_us=250" -o "$OUT/api/state"
curl -sf "$B/api/report?format=html&budget_us=250" -o "$OUT/api/report"
curl -sf "$B/api/recording" -o "$OUT/api/recording"
cat > "$OUT/_headers" <<'H'
/*
  Content-Security-Policy: default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'
  X-Content-Type-Options: nosniff
  Referrer-Policy: no-referrer
/api/info
  Content-Type: application/json
/api/state
  Content-Type: application/json
/api/report
  Content-Type: text/html; charset=utf-8
/api/recording
  Content-Type: application/x-ndjson
  Content-Disposition: attachment; filename="chronoscope-showcase-simulated.ndjson"
H
echo "static demo written to $OUT"
