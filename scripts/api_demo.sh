#!/bin/sh
# Drive a running server from the shell: ./scripts/api_demo.sh file1.pdf "file 2.docx" …
# Prints what was found, applies the redactions, and writes redacted.zip into the current directory.
set -eu
BASE="${REDACTYOURDOCS_URL:-http://127.0.0.1:8731}"
TOKEN=$(curl -s "$BASE/" | grep -o 'name="redactyourdocs-token" content="[^"]*"' | tail -1 | sed 's/.*content="//; s/"$//')
[ -n "$TOKEN" ] || { echo "no token: is the server running at $BASE?" >&2; exit 1; }
[ "$#" -gt 0 ] || { echo "usage: $0 FILE..." >&2; exit 1; }
for f in "$@"; do [ -f "$f" ] || { echo "no such file: $f" >&2; exit 1; }; done

# curl reads the -F arguments from a config file so paths with spaces survive intact
CFG=$(mktemp)
trap 'rm -f "$CFG"' EXIT
for f in "$@"; do
  printf 'form = "files=@%s"\n' "$(printf '%s' "$f" | sed 's/"/\\"/g')" >> "$CFG"
done
printf 'form = "options={}"\n' >> "$CFG"
RESP=$(curl -s -H "X-RedactYourDocs-Token: $TOKEN" --config "$CFG" "$BASE/api/jobs")
JOB=$(printf '%s' "$RESP" | sed -n 's/.*"job_id":"\([^"]*\)".*/\1/p')
[ -n "$JOB" ] || { echo "upload failed: $RESP" >&2; exit 1; }
echo "job $JOB"

status() { curl -s -H "X-RedactYourDocs-Token: $TOKEN" "$BASE/api/jobs/$JOB" | python3 -c 'import sys,json;print(json.load(sys.stdin)["status"])'; }
while :; do S=$(status); case "$S" in ready|error) break;; esac; sleep 1; done
curl -s -H "X-RedactYourDocs-Token: $TOKEN" "$BASE/api/jobs/$JOB" | python3 -c '
import sys,json
j=json.load(sys.stdin)
for f in j["files"]:
    print("==", f["name"], f["kind"], "TAX FORM" if f["is_tax_form"] else "", "|", "; ".join(f["warnings"][:2]))
    for x in f["findings"]:
        print("   ", "on " if x["enabled"] else "off", "%-10s" % x["type"], round(x["score"],2), repr(x["text"])[:48], x["sources"][:2])
'
curl -s -X POST -H "X-RedactYourDocs-Token: $TOKEN" "$BASE/api/jobs/$JOB/apply" >/dev/null
while :; do S=$(status); case "$S" in done|error) break;; esac; sleep 1; done
curl -s -H "X-RedactYourDocs-Token: $TOKEN" "$BASE/api/jobs/$JOB" | python3 -c '
import sys,json
j=json.load(sys.stdin)
rc=0
for f in j["files"]:
    v=f.get("verify") or {}
    print("==", f["name"], "->", f["output_name"], f["status"], "; ".join(v.get("errors",[])[:2]), [l["text"] for l in v.get("leftovers",[])][:3])
    if f["status"] not in ("verified","needs_review"): rc=1
sys.exit(rc)
' || echo "!! at least one file failed" >&2
curl -s -H "X-RedactYourDocs-Token: $TOKEN" -o redacted.zip "$BASE/api/jobs/$JOB/download" && echo "wrote redacted.zip (job id $JOB)"
