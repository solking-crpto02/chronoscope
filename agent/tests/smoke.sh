#!/bin/sh
# End-to-end smoke test: run the agent for ~1.2 s in stdout mode and check
# that it produced a valid hello / lat / names / snap / bye stream.
# SPDX-License-Identifier: MIT
set -eu
AGENT="${1:?usage: smoke.sh path/to/chronoscope-agent}"
OUT="$(mktemp)"
trap 'rm -f "$OUT"' EXIT

"$AGENT" --stdout --duration 1.2 --interval-ms 200 --period-us 1000 > "$OUT"

python3 - "$OUT" <<'EOF'
import json, sys
types = {}
lat = 0
with open(sys.argv[1]) as f:
    for line in f:
        rec = json.loads(line)
        types[rec["type"]] = types.get(rec["type"], 0) + 1
        if rec["type"] == "lat":
            lat += len(rec["s"])
        if rec["type"] == "snap":
            assert all(len(t) == 11 for t in rec["th"]), "bad thread tuple"
for t in ("hello", "lat", "names", "snap", "bye"):
    assert types.get(t), f"missing {t} record: {types}"
assert lat > 200, f"too few latency samples: {lat}"
print(f"agent smoke test: ok {types} latency samples={lat}")
EOF
