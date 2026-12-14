#!/usr/bin/env bash
# Paired interleaved bench proxy -- cheap Bash twin of scripts/proxy_bench.ps1
# (opt1 Phase 0). Runs `<engine> bench <DEPTH>` for A and B in alternating
# order (AB BA AB ...) PAIRS times, reports median engine-ms / nodes / nps /
# spread and per-pair A-faster count. Timing source: engine-reported
# total-ms from the bench-signature line (search ms; excludes startup).
#
# Pinning: uses taskset(1) when available and CORE is set (or defaults to 0
# with a warning). Automatic P-core detection (GetLogicalProcessor-
# InformationEx EfficiencyClass on Windows) exists only in the .ps1 twin;
# on Linux/this Git Bash host set CORE=<P-logical> explicitly (first logical
# of a P-core). If taskset is absent the run is unpinned and says so.
# NOTE (measured here): engines launched from Git Bash initially died rc127
# (MinGW DLL search); prepending g++'s dir to PATH below fixes bench and
# tests/match.py alike (verified).
#
# BASELINE=1 appends a dated section to <commonRoot>/reports/opt1/baselines.md
# (common root via `git rev-parse --git-common-dir`; reports/ is gitignored
# and shared across worktrees). Self-vs-self nodes/signature must be
# identical; a mismatch with A==B exits 3.
#
# Interface (env): A= B= PAIRS=8 DEPTH=12 CORE= BASELINE=0 BASELINE_FILE=
# PYTHON=python3-or-python
# Usage: A=gm_tools.exe B=gm_tools.exe PAIRS=8 bash scripts/proxy_bench.sh
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

A="${A:-}"; B="${B:-}"; PAIRS="${PAIRS:-8}"; DEPTH="${DEPTH:-12}"
CORE="${CORE:-}"; BASELINE="${BASELINE:-0}"; BASELINE_FILE="${BASELINE_FILE:-}"
PYTHON="${PYTHON:-python3}"
command -v "$PYTHON" >/dev/null 2>&1 || PYTHON=python
command -v "$PYTHON" >/dev/null 2>&1 || { echo "error: python not found (set PYTHON=...)" >&2; exit 2; }

resolve_engine() { # $1=given
  if [ -n "$1" ]; then echo "$1"; return 0; fi
  for cand in gm_tools.exe gm.exe tests/bin/gm.exe; do
    if [ -f "$REPO_ROOT/$cand" ]; then echo "$REPO_ROOT/$cand"; return 0; fi
  done
  return 1
}
A="$(resolve_engine "$A")" || { echo "error: no engine A (set A=... or build gm_tools.exe)" >&2; exit 2; }
B="$(resolve_engine "$B")" || B="$A"
# Git Bash exec quirk (measured): relative ./exe and MSYS-style /c/... exe
# paths fail rc127; Windows-style C:/... paths work, and bare names are not
# searched in cwd. Absolutize against REPO_ROOT, then cygpath -m.
case "$A" in /*) ;; *) A="$REPO_ROOT/${A#./}" ;; esac
case "$B" in /*) ;; *) B="$REPO_ROOT/${B#./}" ;; esac
if command -v cygpath >/dev/null 2>&1; then
  A="$(cygpath -m "$A" 2>/dev/null || echo "$A")"
  B="$(cygpath -m "$B" 2>/dev/null || echo "$B")"
fi
[ -f "$A" ] || { echo "error: engine binary not found: $A" >&2; exit 2; }
[ -f "$B" ] || { echo "error: engine binary not found: $B" >&2; exit 2; }

PIN_MODE="taskset"
PIN_CORE="$CORE"
if command -v taskset >/dev/null 2>&1; then
  if [ -z "$PIN_CORE" ]; then PIN_CORE=0; echo "warning: taskset present but CORE unset; pinning logical 0 (set CORE=<P-logical> explicitly -- no P-core auto-detect in .sh twin)" >&2; fi
else
  PIN_MODE="none"; PIN_CORE=""
  echo "warning: taskset not available on this host; runs are UNPINNED (set CORE= with taskset for pinning; see proxy_bench.ps1 for Windows P-core auto-pin)" >&2
fi

stamp() { date '+%Y-%m-%d %H:%M:%S %z'; }

# Measured host quirk: engines launched from Git Bash die rc127 (missing
# MinGW runtime DLLs) because the inherited Windows PATH entries are not
# converted for native-child DLL search; prepending g++'s dir (MSYS form)
# fixes it (verified: bench + tests/match.py under bash).
_gxx="$(command -v g++ 2>/dev/null || true)"
if [ -n "$_gxx" ]; then PATH="$(dirname "$_gxx"):$PATH"; export PATH; fi

run_bench() { # $1=engine $2=label -> prints "label ms wall_ms nodes nps sig"
  local eng="$1" label="$2" out rc wall0 wall1 sig nodes ms nps
  out="$(mktemp)"
  wall0="$(date +%s%3N 2>/dev/null || echo 0)"
  set +e
  if [ "$PIN_MODE" = "taskset" ]; then taskset -c "$PIN_CORE" "$eng" bench "$DEPTH" > "$out" 2>/dev/null
  else "$eng" bench "$DEPTH" > "$out" 2>/dev/null; fi
  rc=$?
  set -e
  wall1="$(date +%s%3N 2>/dev/null || echo 0)"
  if [ "$rc" -ne 0 ]; then echo "error: bench failed rc=$rc for $label ($eng)" >&2; rm -f "$out"; exit 2; fi
  sig="$(grep -oE 'bench-signature [0-9a-f]+' "$out" | awk '{print $2}' || true)"
  nodes="$(grep -oE 'total-nodes [0-9]+' "$out" | grep -oE '[0-9]+' || true)"
  ms="$(grep -oE 'total-ms [0-9]+' "$out" | grep -oE '[0-9]+' || true)"
  nps="$(grep -oE 'nps [0-9]+' "$out" | grep -oE '[0-9]+' || true)"
  rm -f "$out"
  [ -n "$ms" ] && [ -n "$nodes" ] || { echo "error: could not parse bench output for $label" >&2; exit 2; }
  echo "$label $ms $((wall1 - wall0)) $nodes $nps $sig"
}

echo "[PROXY] $(stamp) pin_mode=$PIN_MODE pin_core=${PIN_CORE:-none} A=$A B=$B pairs=$PAIRS depth=$DEPTH"
RESULTS_FILE="$(mktemp)"
trap 'rm -f "$RESULTS_FILE"' EXIT
# warmup (discarded)
run_bench "$A" warmup > /dev/null
echo "[PROXY] $(stamp) warmup done (discarded)"

for ((i = 0; i < PAIRS; i++)); do
  if [ $((i % 2)) -eq 0 ]; then order="AB"; first="$A"; second="$B"; else order="BA"; first="$B"; second="$A"; fi
  l1="A"; l2="B"; [ "$order" = "BA" ] && { l1="B"; l2="A"; }
  r1="$(run_bench "$first" "$l1")"
  r2="$(run_bench "$second" "$l2")"
  echo "$i $r1" >> "$RESULTS_FILE"
  echo "$i $r2" >> "$RESULTS_FILE"
  echo "[PROXY] pair=$i order=$order first($l1)={$r1} second($l2)={$r2}"
done

SUMMARY="$("$PYTHON" - "$RESULTS_FILE" "$PAIRS" "$A" "$B" <<'PYEOF'
import sys
path, pairs, A, B = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
runs = []
for line in open(path):
    p = line.split()
    if len(p) == 7:
        runs.append(dict(pair=int(p[0]), label=p[1], ms=int(p[2]), wall=int(p[3]), nodes=int(p[4]), nps=int(p[5]), sig=p[6]))
def median(xs):
    xs = sorted(xs); n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2
a = [r for r in runs if r['label'] == 'A']; b = [r for r in runs if r['label'] == 'B']
med_a, med_b = median([r['ms'] for r in a]), median([r['ms'] for r in b])
allms = sorted(r['ms'] for r in runs)
by_pair = {}
for r in runs: by_pair.setdefault(r['pair'], {})[r['label']] = r
a_faster = sum(1 for v in by_pair.values() if v['A']['ms'] < v['B']['ms'])
nodes_a = sorted(set(r['nodes'] for r in a)); nodes_b = sorted(set(r['nodes'] for r in b))
sig_a = sorted(set(r['sig'] for r in a)); sig_b = sorted(set(r['sig'] for r in b))
ident = len(nodes_a) == 1 and len(nodes_b) == 1 and nodes_a[0] == nodes_b[0] and len(sig_a) == 1 and len(sig_b) == 1 and sig_a[0] == sig_b[0]
print("MED_A=%s" % med_a); print("MED_B=%s" % med_b); print("POOLED=%s" % median(allms))
print("MIN=%s" % allms[0]); print("MAX=%s" % allms[-1])
print("NPS_A=%s" % median([r['nps'] for r in a])); print("NPS_B=%s" % median([r['nps'] for r in b]))
print("WALL_A=%s" % median([r['wall'] for r in a]))
print("A_FASTER=%d" % a_faster); print("IDENT=%d" % (1 if ident else 0))
print("NODES_A=%s" % ",".join(str(x) for x in nodes_a)); print("NODES_B=%s" % ",".join(str(x) for x in nodes_b))
print("SIG_A=%s" % ",".join(sig_a)); print("SIG_B=%s" % ",".join(sig_b))
PYEOF
)"
echo "$SUMMARY"
eval "$SUMMARY"

if [ "$BASELINE" = "1" ]; then
  if [ -z "$BASELINE_FILE" ]; then
    _cdr="$(git -C "$REPO_ROOT" rev-parse --git-common-dir 2>/dev/null || true)"
    COMMON_ROOT="$REPO_ROOT"
    if [ -n "$_cdr" ]; then
      case "$_cdr" in /*|[A-Za-z]:*) _cd="$_cdr" ;; *) _cd="$REPO_ROOT/$_cdr" ;; esac
      COMMON_ROOT="$(dirname "$_cd")"
      command -v cygpath >/dev/null 2>&1 && COMMON_ROOT="$(cygpath -m "$COMMON_ROOT" 2>/dev/null || echo "$COMMON_ROOT")"
    fi
    BASELINE_FILE="$COMMON_ROOT/reports/opt1/baselines.md"
  fi
  mkdir -p "$(dirname "$BASELINE_FILE")"
  cpu_model="$(grep -m1 'model name' /proc/cpuinfo 2>/dev/null | cut -d: -f2- | sed 's/^ *//;s/ *$//' || true)"; [ -n "$cpu_model" ] || cpu_model="unknown"
  {
    echo ""
    echo "## $(stamp) - proxy bench baseline (depth $DEPTH, $PAIRS pairs, pin_mode=$PIN_MODE pin_core=${PIN_CORE:-none})"
    echo ""
    echo "- cpu: $cpu_model; pinning: $PIN_MODE core=${PIN_CORE:-none} (sh twin; explicit CORE, no P-core auto-detect)"
    echo "- engine_a: \`$A\`; engine_b: \`$B\`"
    echo "- signature: $SIG_A / $SIG_B; nodes: A=[$NODES_A] B=[$NODES_B] identical: $([ "$IDENT" = "1" ] && echo True || echo False)"
    echo "- median_ms: A=$MED_A B=$MED_B pooled=$POOLED; spread_ms: min=$MIN max=$MAX; median_nps: A=$NPS_A B=$NPS_B; median_wall_ms_A=$WALL_A"
    echo "- pairs A-faster: $A_FASTER/$PAIRS"
    echo "- harness: scripts/proxy_bench.sh (interleaved pairs, engine total-ms)"
  } >> "$BASELINE_FILE"
  echo "baseline appended: $BASELINE_FILE"
fi

if [ "$A" = "$B" ] && [ "$IDENT" != "1" ]; then
  echo "ERROR: nodes/signature NOT identical across self-vs-self runs" >&2
  exit 3
fi
