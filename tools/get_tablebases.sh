#!/usr/bin/env bash
# Download the prioritised Syzygy subset (tools/tb_manifest.tsv, <=20GB budget)
# into tools/tb-data/ (flat, as Fathom expects). Resumable + idempotent:
# re-running skips complete files and resumes partial ones with curl -C -.
# Mirror (primary): https://tablebase.lichess.ovh/tables/standard/<subdir>/<file>
# Fallback mirror:  http://tablebase.sesse.net/syzygy/3-4-5/<file>  (--mirror)
# Usage: tools/get_tablebases.sh [--budget-gb N] [--dest DIR] [--mirror URL]
#   --mirror is the base that contains 3-4-5-wdl/ and 3-4-5-dtz/
#   (for sesse use --flat to drop the subdir component).
set -u
cd "$(dirname "$0")/.." || exit 1
DEST="tools/tb-data"
MIRROR="https://tablebase.lichess.ovh/tables/standard"
BUDGET_GB=20
FLAT=0
while [ $# -gt 0 ]; do
  case "$1" in
    --budget-gb) BUDGET_GB="$2"; shift 2;;
    --dest) DEST="$2"; shift 2;;
    --mirror) MIRROR="$2"; shift 2;;
    --flat) FLAT=1; shift;;
    *) echo "unknown arg: $1" >&2; exit 2;;
  esac
done
mkdir -p "$DEST"
BUDGET_BYTES=$(python3 -c "print(int($BUDGET_GB*1000000000))" 2>/dev/null || python -c "print(int($BUDGET_GB*1000000000))")
total=0; downloaded=0; skipped=0; failed=0
while IFS="$(printf '\t')" read -r name size sha subdir; do
  case "$name" in ''|'#'*) continue;; esac
  if [ "$total" -gt "$BUDGET_BYTES" ] || [ $((total + size)) -gt "$BUDGET_BYTES" ]; then
    echo "BUDGET-STOP at $name (would exceed ${BUDGET_GB}GB)"; break
  fi
  total=$((total + size))
  local_file="$DEST/$name"
  if [ -f "$local_file" ]; then
    have=$(stat -c %s "$local_file" 2>/dev/null || stat -f %z "$local_file")
    if [ "$have" = "$size" ]; then
      if [ -n "$sha" ] && command -v sha256sum >/dev/null 2>&1; then
        got=$(sha256sum "$local_file" | awk '{print $1}')
        if [ "$got" != "$sha" ]; then echo "SHA-MISMATCH redownload: $name"; rm -f "$local_file"; else skipped=$((skipped+1)); continue; fi
      else skipped=$((skipped+1)); continue; fi
    elif [ "$have" -gt "$size" ]; then
      echo "OVERSIZE redownload: $name ($have > $size)"; rm -f "$local_file"
    fi
  fi
  if [ "$FLAT" = 1 ]; then url="$MIRROR/$name"; else url="$MIRROR/$subdir/$name"; fi
  echo "GET $name ($size bytes) <- $url"
  if ! curl -fL -C - -o "$local_file" "$url"; then
    failed=$((failed+1)); echo "FAIL $name (left partial for resume)"; continue
  fi
  have=$(stat -c %s "$local_file" 2>/dev/null || stat -f %z "$local_file")
  if [ "$have" != "$size" ]; then failed=$((failed+1)); echo "SIZE-MISMATCH $name got=$have want=$size"; continue; fi
  if [ -n "$sha" ] && command -v sha256sum >/dev/null 2>&1; then
    got=$(sha256sum "$local_file" | awk '{print $1}')
    if [ "$got" != "$sha" ]; then failed=$((failed+1)); echo "SHA-MISMATCH $name"; continue; fi
  fi
  downloaded=$((downloaded+1))
done < tools/tb_manifest.tsv
echo "DONE downloaded=$downloaded skipped=$skipped failed=$failed accounted_bytes=$total budget_gb=$BUDGET_GB dest=$DEST mirror=$MIRROR"
[ "$failed" = 0 ]
