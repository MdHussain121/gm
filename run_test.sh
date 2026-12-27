#!/usr/bin/env bash
# ============================================================================
# run_test.sh — THE ONLY sanctioned game launcher for GM engine tests.
# Test Governance (2026-12-16): no games without a test_registry.json entry.
#
# Usage:
#   bash run_test.sh <test-id> <candidate-binary> [opponent-binary] [--dry-run]
#
#   opponent defaults to ./baseline.exe
#
# Behavior:
#   * REFUSES unless the test id exists in test_registry.json with
#     status=="registered" and complete fields (hypothesis, bounds, tc,
#     opening_suite, max_games, opponent). Prints the refusal reason.
#   * Refuses when status is already running/finished (no-rerun rule:
#     register a NEW test id for a rerun).
#   * Verifies the registered opening-suite sha256 before playing.
#   * Takes .test_registry.lock for registry mutations and an exclusive
#     match slot (scripts/.match-slots/slot0) so two matches never share
#     the chip; flips status to "running" atomically, reserves the game
#     budget in budget_ledger.json, launches fastchess, parses the result,
#     writes the terminal status (accepted/rejected/inconclusive/aborted),
#     appends game_log, and reconciles the ledger to games actually played.
#   * Kill-switch: >1% of games aborted for non-normal reasons (crash /
#     stall / disconnect / no recorded result) => status "aborted", no
#     auto-retry. Time forfeits inside finished games are NORMAL results.
#
# Engine policy (both engines identical, overridable per test via
# entry.options): Hash=128, Threads=1, Ponder=false, OwnBook=false.
# (GM advertises Threads 1..16 and Ponder; kept fixed at 1/false for parity.)
#
# TC grammar in the registry:
#   "5+0.1"        real clock (base + increment), passed as -each tc=...
#   "10/5"         N moves / time, passed as -each tc=...
#   "movetime:60"  fixed movetime in ms, passed as -each st=0.06
#
# fastchess specifics (verified against alpha 1.8.3 --help + source):
#   SPRT is "-sprt elo0=.. elo1=.. alpha=.. beta=.. model=logistic"
#   (NOT --elo0 style); opening order value is "sequential" (the "sq"
#   shorthand in the governance spec maps to this). model=logistic keeps
#   bounds in ordinary Elo, consistent with tests/match.py's Wald SPRT.
#   2 games per round => every opening played both colours (fastchess
#   swaps colours on odd game ids). max_games valve => rounds=ceil(max/2).
#
# Windows note: bare `bash` on PATH resolves to disabled WSL; invoke via
#   "C:\Program Files\Git\bin\bash.exe" run_test.sh ...
# ============================================================================
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$REPO_ROOT"

REGISTRY="$REPO_ROOT/test_registry.json"
LEDGER="$REPO_ROOT/budget_ledger.json"
REG_LOCK="$REPO_ROOT/.test_registry.lock"
LEDGER_LOCK="$REPO_ROOT/.budget_ledger.lock"
SLOTS_DIR="$REPO_ROOT/scripts/.match-slots"
FASTCHESS="$REPO_ROOT/tools/fastchess/fastchess.exe"
LOG_ROOT="$REPO_ROOT/logs"

usage() {
  cat <<'EOF'
Usage: bash run_test.sh <test-id> <candidate-binary> [opponent-binary] [--dry-run]
  <test-id>           id of a status=="registered" entry in test_registry.json
  <candidate-binary>  engine under test (path)
  [opponent-binary]   default: ./baseline.exe
  --dry-run           validate + print the plan and fastchess command; play nothing
EOF
}

TEST_ID=""
CAND_BIN=""
OPP_BIN=""
DRY_RUN=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    -*) echo "run_test.sh: error: unknown flag: $1" >&2; usage >&2; exit 2 ;;
    *)
      if [ -z "$TEST_ID" ]; then TEST_ID="$1"
      elif [ -z "$CAND_BIN" ]; then CAND_BIN="$1"
      elif [ -z "$OPP_BIN" ]; then OPP_BIN="$1"
      else echo "run_test.sh: error: unexpected extra argument: $1" >&2; exit 2
      fi
      shift ;;
  esac
done

[ -n "$TEST_ID" ] || { echo "run_test.sh: error: <test-id> is required" >&2; usage >&2; exit 2; }
[ -n "$CAND_BIN" ] || { echo "run_test.sh: error: <candidate-binary> is required" >&2; usage >&2; exit 2; }
[ -n "$OPP_BIN" ] || OPP_BIN="$REPO_ROOT/baseline.exe"

[ -f "$REGISTRY" ] || { echo "run_test.sh: REGISTRY REFUSED: $REGISTRY not found" >&2; exit 2; }
[ -f "$LEDGER" ]   || { echo "run_test.sh: REGISTRY REFUSED: $LEDGER not found" >&2; exit 2; }
[ -f "$FASTCHESS" ]|| { echo "run_test.sh: REFUSED: fastchess not found at $FASTCHESS" >&2; exit 2; }
[ -f "$CAND_BIN" ] || { echo "run_test.sh: REFUSED: candidate binary not found: $CAND_BIN" >&2; exit 2; }
[ -f "$OPP_BIN" ]  || { echo "run_test.sh: REFUSED: opponent binary not found: $OPP_BIN" >&2; exit 2; }

PYTHON="${PYTHON:-}"
if [ -z "$PYTHON" ]; then
  for cand_py in python3 python py; do
    if command -v "$cand_py" >/dev/null 2>&1 && "$cand_py" -c "import json" >/dev/null 2>&1; then
      PYTHON="$cand_py"; break
    fi
  done
fi
[ -n "$PYTHON" ] || { echo "run_test.sh: error: python not found" >&2; exit 2; }

resolve_win_path() {
  local p="$1"
  p="${p//\\//}"  # normalize backslashes (Windows tool paths) to forward slashes
  case "$p" in
    /*|[A-Za-z]:*) ;;
    *) p="$REPO_ROOT/${p#./}" ;;
  esac
  if command -v cygpath >/dev/null 2>&1; then cygpath -m "$p" 2>/dev/null || echo "$p"; else echo "$p"; fi
}

CAND_BIN_W="$(resolve_win_path "$CAND_BIN")"
OPP_BIN_W="$(resolve_win_path "$OPP_BIN")"
REGISTRY_W="$(resolve_win_path "$REGISTRY")"
LEDGER_W="$(resolve_win_path "$LEDGER")"

stamp() { date '+%Y-%m-%d %H:%M:%S %z'; }

# --- mkdir-based lock with stale-holder stealing (same pattern as run_match.sh)
acquire_lock() {
  local path="$1" timeout="${2:-120}" start age owner_pid
  start="$(date +%s)"
  while ! mkdir "$path" 2>/dev/null; do
    if [ -f "$path/pid" ]; then
      owner_pid="$(cat "$path/pid" 2>/dev/null || echo 0)"
      age=$(( $(date +%s) - $(stat -c %Y "$path" 2>/dev/null || date +%s) ))
      if [ "$age" -gt 120 ] && ! kill -0 "$owner_pid" 2>/dev/null; then
        mv "$path" "$path.stale.$$" 2>/dev/null && rm -rf "$path.stale.$$" 2>/dev/null
        continue
      fi
    fi
    if [ $(( $(date +%s) - start )) -gt "$timeout" ]; then
      echo "run_test.sh: error: timed out waiting for lock $path" >&2
      return 1
    fi
    sleep 1
  done
  echo "$$" > "$path/pid"
}

release_lock() {
  local path="$1" owner_pid=""
  if [ -f "$path/pid" ]; then owner_pid="$(cat "$path/pid" 2>/dev/null || true)"; fi
  if [ -z "$owner_pid" ] || [ "$owner_pid" = "$$" ]; then
    rm -rf "$path" 2>/dev/null || true
  fi
}

# ----------------------------------------------------------------------------
# 1) READ-ONLY GATE: validate registry entry + suite hash, emit config.
#    Emits KEY=VALUE lines; exits nonzero with a REFUSED message otherwise.
# ----------------------------------------------------------------------------
gate() {
  "$PYTHON" - "$REGISTRY_W" "$TEST_ID" "$CAND_BIN_W" "$OPP_BIN_W" <<'PYEOF'
import hashlib, json, os, sys

reg_path, test_id, cand_w, opp_w = sys.argv[1:5]
try:
    with open(reg_path, "r", encoding="utf-8") as f:
        reg = json.load(f)
except Exception as e:
    sys.stderr.write(f"run_test.sh: REGISTRY REFUSED: cannot parse {reg_path}: {e}\n")
    sys.exit(2)

tests = reg.get("tests")
if not isinstance(tests, list):
    sys.stderr.write("run_test.sh: REGISTRY REFUSED: 'tests' missing/not a list\n")
    sys.exit(2)

entry = next((t for t in tests if isinstance(t, dict) and t.get("id") == test_id), None)
if entry is None:
    sys.stderr.write(f"run_test.sh: REGISTRY REFUSED: unknown test id '{test_id}' (no games without a registry entry)\n")
    sys.exit(2)

status = entry.get("status")
if status != "registered":
    sys.stderr.write(
        f"run_test.sh: REGISTRY REFUSED: test '{test_id}' status is '{status}' "
        f"(only 'registered' may start; no-rerun rule — register a new test id)\n")
    sys.exit(2)

missing = []
for k in ("type", "hypothesis", "expected_effect", "opponent", "tc", "max_games"):
    v = entry.get(k)
    if v is None or (isinstance(v, str) and not v.strip()):
        missing.append(k)
b = entry.get("bounds")
if not isinstance(b, dict) or any(k not in b for k in ("elo0", "elo1", "alpha", "beta")):
    missing.append("bounds{elo0,elo1,alpha,beta}")
suite = reg.get("opening_suite")
if not isinstance(suite, dict) or not suite.get("file") or not suite.get("sha256"):
    missing.append("opening_suite{file,sha256}")
if missing:
    sys.stderr.write(f"run_test.sh: REGISTRY REFUSED: test '{test_id}' missing required fields: {', '.join(missing)}\n")
    sys.exit(2)

try:
    maxg = int(entry["max_games"])
    assert maxg >= 1
except Exception:
    sys.stderr.write(f"run_test.sh: REGISTRY REFUSED: test '{test_id}' max_games must be a positive integer\n")
    sys.exit(2)

suite_file = suite["file"]
suite_abs = suite_file if os.path.isabs(suite_file) else os.path.join(os.path.dirname(reg_path), suite_file)
if not os.path.isfile(suite_abs):
    sys.stderr.write(f"run_test.sh: REGISTRY REFUSED: opening suite file not found: {suite_abs}\n")
    sys.exit(2)
sha = hashlib.sha256(open(suite_abs, "rb").read()).hexdigest()
if sha.lower() != str(suite["sha256"]).lower():
    sys.stderr.write(
        f"run_test.sh: REGISTRY REFUSED: opening suite hash mismatch for {suite_file}\n"
        f"  registry: {suite['sha256']}\n  actual:   {sha}\n")
    sys.exit(2)

# registered opponent must match the launched opponent binary (basename compare,
# case-insensitive on Windows); candidate may be any binary (that is the test).
opp_reg = str(entry["opponent"])
if os.path.basename(opp_reg).lower() != os.path.basename(opp_w).lower():
    sys.stderr.write(
        f"run_test.sh: REGISTRY REFUSED: registered opponent '{opp_reg}' != launched opponent '{opp_w}'\n")
    sys.exit(2)

# engine options: fixed defaults, per-test entry.options override (identical both sides)
opts = {"Hash": "128", "Threads": "1", "Ponder": "false", "OwnBook": "0"}
eo = entry.get("options")
if isinstance(eo, dict):
    for k, v in eo.items():
        opts[str(k)] = str(v)
opts_str = " ".join(f"{k}={v}" for k, v in opts.items())

self_play = "1" if os.path.normcase(os.path.realpath(cand_w)) == os.path.normcase(os.path.realpath(opp_w)) else "0"

tc = str(entry["tc"])
print(f"TYPE={entry['type']}")
print(f"TC={tc}")
print(f"ELO0={b['elo0']}")
print(f"ELO1={b['elo1']}")
print(f"ALPHA={b['alpha']}")
print(f"BETA={b['beta']}")
print(f"MAXG={maxg}")
print(f"SUITE={suite_abs}")
print(f"SUITE_SHA={sha}")
print(f"OPTIONS={opts_str}")
print(f"SELF_PLAY={self_play}")
print(f"NOTES={str(entry.get('notes','')).strip()}")
PYEOF
}

GATE_OUT="$(gate)" || { echo "$GATE_OUT" >&2; exit 2; }
while IFS= read -r line; do
  line="${line%$'\r'}"  # python text-mode stdout on Windows emits CRLF
  case "$line" in
    TYPE=*)     TYPE="${line#TYPE=}" ;;
    TC=*)       TC="${line#TC=}" ;;
    ELO0=*)     ELO0="${line#ELO0=}" ;;
    ELO1=*)     ELO1="${line#ELO1=}" ;;
    ALPHA=*)    ALPHA="${line#ALPHA=}" ;;
    BETA=*)     BETA="${line#BETA=}" ;;
    MAXG=*)     MAXG="${line#MAXG=}" ;;
    SUITE=*)    SUITE="${line#SUITE=}" ;;
    SUITE_SHA=*) SUITE_SHA="${line#SUITE_SHA=}" ;;
    OPTIONS=*)  OPTIONS="${line#OPTIONS=}" ;;
    SELF_PLAY=*) SELF_PLAY="${line#SELF_PLAY=}" ;;
    NOTES=*)    NOTES="${line#NOTES=}" ;;
  esac
done <<< "$GATE_OUT"

case "$TYPE" in
  strength|speed-nonregression|harness-smoke|tuning|final) ;;
  *) echo "run_test.sh: REGISTRY REFUSED: unknown test type '$TYPE'" >&2; exit 2 ;;
esac

# TC -> fastchess time-control args
read -r -a OPT_ARR <<< "$OPTIONS"
FC_TIME_ARGS=()
if [[ "$TC" == *"+"* || "$TC" =~ ^[0-9]+/[0-9]+(\.[0-9]+)?$ ]]; then
  # real clock ("5+0.1") or moves/time ("10/5"): cutechess-style, passed through
  FC_TIME_ARGS+=(tc="$TC")
elif [[ "$TC" =~ ^movetime:([0-9]+)$ ]]; then
  MT_MS="${BASH_REMATCH[1]}"
  FC_TIME_ARGS+=(st="$("$PYTHON" -c "print(f'{int($MT_MS)/1000.0:g}')")")
else
  echo "run_test.sh: REGISTRY REFUSED: unsupported tc grammar '$TC' (use '5+0.1', '10/5' or 'movetime:60')" >&2
  exit 2
fi

ROUNDS=$(( (MAXG + 1) / 2 ))
LOG_DIR="$LOG_ROOT/$TEST_ID"
SUITE_W="$(resolve_win_path "$SUITE")"

build_fc_args() {
  FC_ARGS=(
    -engine "cmd=$CAND_BIN_W" "name=candidate" "proto=uci"
    -engine "cmd=$OPP_BIN_W" "name=opponent" "proto=uci"
    -each "${FC_TIME_ARGS[@]}"
  )
  for kv in "${OPT_ARR[@]}"; do
    [ -n "$kv" ] && FC_ARGS+=("option.$kv")
  done
  FC_ARGS+=(
    -openings "file=$SUITE_W" "format=pgn" "order=sequential"
    -rounds "$ROUNDS" -games 2
    -sprt "elo0=$ELO0" "elo1=$ELO1" "alpha=$ALPHA" "beta=$BETA" "model=logistic"
    -concurrency 6
    -startup-ms 30000
    -resign "movecount=3" "score=800"
    -draw "movenumber=40" "movecount=8" "score=20"
    -maxmoves 400
    -pgnout "file=$(resolve_win_path "$LOG_DIR/games.pgn")" "notation=san"
    -events "file=$(resolve_win_path "$LOG_DIR/events.ndjson")"
    -log "file=$(resolve_win_path "$LOG_DIR/fastchess.log")" "level=info" "append=false"
    -config "outname=$(resolve_win_path "$LOG_DIR/fastchess_config.json")"
    -event "$TEST_ID"
  )
  # NOTE: -use-affinity is deliberately NOT used on this host (2026-12-16):
  # fastchess's Windows affinity path calls SetProcessDefaultCpuSetMasks /
  # SetThreadSelectedCpuSetMasks with one single-CPU GROUP_AFFINITY per CPU,
  # which this Win11 host rejects with error 813 ("The specified CPU Set IDs
  # are invalid"), and the smoke match died at engine startup with it enabled
  # (root cause not reproducible outside fastchess; 8 concurrent engines under
  # fastchess-identical stdio were verified healthy without it). Without the
  # flag fastchess uses its shared engine cache => games serialize on the
  # engine lock: slower but deterministic, both engines under identical
  # conditions (fairness preserved; absolute NPS may wander with Windows
  # P/E-core scheduling). Re-test affinity only if parallel-game throughput
  # becomes a blocker and a fastchess fix lands upstream.
}
build_fc_args

if [ "$DRY_RUN" = "1" ]; then
  echo "== DRY RUN: $TEST_ID (no games, no registry/ledger changes) =="
  echo "type=$TYPE tc=$TC sprt=[$ELO0,$ELO1] alpha=$ALPHA beta=$BETA max_games=$MAXG (rounds=$ROUNDS x 2)"
  echo "candidate=$CAND_BIN_W"
  echo "opponent=$OPP_BIN_W self_play=$SELF_PLAY"
  echo "suite=$SUITE (sha256 $SUITE_SHA)"
  echo "options: ${OPTIONS}"
  echo "log: $LOG_DIR/$TEST_ID.log"
  echo "fastchess command:"
  printf '  %q' "$FASTCHESS" "${FC_ARGS[@]}"; echo
  exit 0
fi

# ----------------------------------------------------------------------------
# 2) EXECUTE: exclusive slot -> registry flip + budget reserve -> fastchess
# ----------------------------------------------------------------------------
acquire_lock "$REG_LOCK" 30 || exit 3

# Flip status registered->running atomically (re-check under lock: TOCTOU guard).
acquire_lock "$LEDGER_LOCK" 60
FLIP_RC=0
"$PYTHON" - "$REGISTRY_W" "$LEDGER_W" "$TEST_ID" "$TYPE" "$MAXG" "$(stamp)" <<'PYEOF' || FLIP_RC=$?
import json, os, sys, time, uuid

reg_path, led_path, test_id, ttype, maxg, ts = sys.argv[1:7]
maxg = int(maxg)

def atomic_write(path, data):
    tmp = f"{path}.tmp.{os.getpid()}.{uuid.uuid4().hex}"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except OSError:
            if attempt == 4:
                try: os.unlink(tmp)
                except OSError: pass
                raise
            time.sleep(0.2)

with open(reg_path, "r", encoding="utf-8") as f:
    reg = json.load(f)
entry = next((t for t in reg.get("tests", []) if t.get("id") == test_id), None)
if entry is None:
    sys.stderr.write(f"run_test.sh: internal: test '{test_id}' vanished under lock\n")
    sys.exit(3)
if entry.get("status") != "registered":
    sys.stderr.write(f"run_test.sh: internal: status changed under lock to '{entry.get('status')}'\n")
    sys.exit(3)
entry["status"] = "running"
entry["started"] = ts
atomic_write(reg_path, reg)

# Budget reserve (fail-closed caps), categorized by test type.
with open(led_path, "r", encoding="utf-8") as f:
    led = json.load(f)

for k in ("global_cap", "final_reserve", "games_used", "screening_games_used",
          "final_games_used", "screening_cap_total", "screening_cap_per_candidate", "candidates"):
    if k not in led:
        sys.stderr.write(f"run_test.sh: BUDGET REFUSED: missing key '{k}' in {led_path}\n")
        sys.exit(2)

games_used = int(led["games_used"])
reserved = maxg
if games_used + reserved > int(led["global_cap"]):
    sys.stderr.write(f"BUDGET REFUSED: global cap: {games_used}+{reserved} > {led['global_cap']}\n")
    sys.exit(2)

cands = led.setdefault("candidates", {})
cand = cands.setdefault(test_id, {"screening_games": 0, "final_games": 0, "total_games": 0, "runs": []})

if ttype in ("strength", "tuning", "speed-nonregression"):
    if int(led["screening_games_used"]) + reserved > int(led["screening_cap_total"]):
        sys.stderr.write("BUDGET REFUSED: screening total cap exceeded\n")
        sys.exit(2)
    if int(cand.get("screening_games", 0)) + reserved > int(led["screening_cap_per_candidate"]):
        sys.stderr.write(f"BUDGET REFUSED: per-candidate screening cap for '{test_id}'\n")
        sys.exit(2)
    led["screening_games_used"] = int(led["screening_games_used"]) + reserved
    cand["screening_games"] = int(cand.get("screening_games", 0)) + reserved
elif ttype == "final":
    led["final_games_used"] = int(led["final_games_used"]) + reserved
    cand["final_games"] = int(cand.get("final_games", 0)) + reserved
# harness-smoke: counted in games_used + history only (not a strength/screen claim)

led["games_used"] = games_used + reserved
cand["total_games"] = int(cand.get("total_games", 0)) + reserved
atomic_write(led_path, led)
print(f"[BUDGET] {ts} RESERVED test={test_id} type={ttype} reserved={reserved} games_used={led['games_used']}/{led['global_cap']}")
PYEOF
if [ "$FLIP_RC" -ne 0 ]; then
  release_lock "$LEDGER_LOCK"
  release_lock "$REG_LOCK"
  echo "run_test.sh: start refused (registry/budget gate failed)" >&2
  exit "$FLIP_RC"
fi
release_lock "$LEDGER_LOCK"
# Registry lock is held only for the short mutations (flip here, final update
# after the match). Holding it across the match would deadlock the cleanup
# trap (learned the hard way in smoke attempt #1).
release_lock "$REG_LOCK"

RESERVED="$MAXG"
RECONCILED=0
SLOT_DIR="$SLOTS_DIR/slot0"
mkdir -p "$SLOTS_DIR"
acquire_lock "$SLOT_DIR" 0 || { echo "run_test.sh: another match holds the slot; wait and retry" >&2; release_lock "$REG_LOCK"; exit 3; }
mkdir -p "$LOG_DIR"

{
  echo "test: $TEST_ID  started: $(stamp)"
  echo "candidate: $CAND_BIN_W"
  echo "opponent: $OPP_BIN_W  self_play=$SELF_PLAY"
  echo "tc: $TC  sprt: [$ELO0,$ELO1] alpha=$ALPHA beta=$BETA model=logistic"
  echo "max_games: $MAXG (rounds=$ROUNDS x games=2)  suite: $SUITE sha256=$SUITE_SHA"
  echo "options: $OPTIONS"
  echo "command: $FASTCHESS ${FC_ARGS[*]}"
} > "$LOG_DIR/run_info.txt"

# Crash-safety: if we die before reconciliation, mark the test aborted (no
# auto-retry) and reconcile the ledger to whatever games were recorded.
cleanup() {
  local rc=$?
  if [ "$RESERVED" -gt 0 ] && [ "$RECONCILED" -eq 0 ]; then
    local played=0
    if [ -f "$LOG_DIR/events.ndjson" ]; then
      played="$("$PYTHON" -c "
import json,sys
n=0
for ln in open(sys.argv[1],encoding='utf-8',errors='replace'):
    ln=ln.strip()
    if not ln: continue
    try: ev=json.loads(ln)
    except Exception: continue
    if ev.get('event') in ('game_finished','game_aborted'): n+=1
print(n)" "$LOG_DIR/events.ndjson" 2>/dev/null || echo 0)"
    fi
    acquire_lock "$LEDGER_LOCK" 60 2>/dev/null && {
      "$PYTHON" - "$LEDGER_W" "$TEST_ID" "$RESERVED" "$played" "$(stamp)" <<'PYEOF' 2>/dev/null || true
import json, os, sys, time, uuid
path, test_id, reserved, played, ts = sys.argv[1:6]
reserved, played = int(reserved), int(played)
with open(path, "r", encoding="utf-8") as f:
    led = json.load(f)
delta = played - reserved
led["games_used"] = max(0, int(led["games_used"]) + delta)
cand = led.setdefault("candidates", {}).setdefault(test_id, {"screening_games": 0, "final_games": 0, "total_games": 0, "runs": []})
cand["total_games"] = max(0, int(cand.get("total_games", 0)) + delta)
tmp = f"{path}.tmp.{os.getpid()}.{uuid.uuid4().hex}"
with open(tmp, "w", encoding="utf-8", newline="\n") as f:
    json.dump(led, f, indent=2); f.write("\n")
os.replace(tmp, path)
print(f"[BUDGET] {ts} RECONCILED(cleanup) test={test_id} reserved={reserved} played={played}")
PYEOF
      release_lock "$LEDGER_LOCK"
    }
    acquire_lock "$REG_LOCK" 60 2>/dev/null && {
      "$PYTHON" - "$REGISTRY_W" "$TEST_ID" "$(stamp)" <<'PYEOF' 2>/dev/null || true
import json, os, sys, time, uuid
path, test_id, ts = sys.argv[1:4]
with open(path, "r", encoding="utf-8") as f:
    reg = json.load(f)
entry = next((t for t in reg.get("tests", []) if t.get("id") == test_id), None)
if entry is not None and entry.get("status") == "running":
    entry["status"] = "aborted"
    entry["finished"] = ts
    entry.setdefault("results", {})["harness_error"] = "launcher died before result reconciliation; no auto-retry"
    tmp = f"{path}.tmp.{os.getpid()}.{uuid.uuid4().hex}"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(reg, f, indent=2); f.write("\n")
    os.replace(tmp, path)
PYEOF
      release_lock "$REG_LOCK"
    }
  fi
  if [ -n "${SLOT_DIR:-}" ] && [ -d "$SLOT_DIR" ]; then
    release_lock "$SLOT_DIR"
  fi
  release_lock "$REG_LOCK"
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo "run_test.sh: starting $TEST_ID ($TYPE): $ROUNDS rounds x 2 games (max $MAXG), tc=$TC, sprt [$ELO0,$ELO1] a/b=$ALPHA/$BETA"
echo "run_test.sh: log -> $LOG_DIR/$TEST_ID.log"

set +e
"$FASTCHESS" "${FC_ARGS[@]}" 2>&1 | tee "$LOG_DIR/$TEST_ID.log"
MATCH_RC=${PIPESTATUS[0]}
set -e

# ----------------------------------------------------------------------------
# 3) PARSE + RECORD: registry status, game_log, ledger reconciliation.
# ----------------------------------------------------------------------------
acquire_lock "$REG_LOCK" 60 || exit 3
acquire_lock "$LEDGER_LOCK" 60
PARSE_RC=0
"$PYTHON" - "$REGISTRY_W" "$LEDGER_W" "$TEST_ID" "$TYPE" "$MATCH_RC" "$LOG_DIR" "$RESERVED" \
          "$ELO0" "$ELO1" "$ALPHA" "$BETA" "$MAXG" "$CAND_BIN_W" "$OPP_BIN_W" "$SELF_PLAY" "$(stamp)" <<'PYEOF' || PARSE_RC=$?
import json, math, os, re, sys, time, uuid

(reg_path, led_path, test_id, ttype, match_rc, logdir, reserved,
 elo0, elo1, alpha, beta, maxg, cand_bin, opp_bin, self_play, ts) = sys.argv[1:17]
match_rc, reserved, maxg = int(match_rc), int(reserved), int(maxg)
elo0, elo1, alpha, beta = float(elo0), float(elo1), float(alpha), float(beta)

def atomic_write(path, data):
    tmp = f"{path}.tmp.{os.getpid()}.{uuid.uuid4().hex}"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except OSError:
            if attempt == 4:
                try: os.unlink(tmp)
                except OSError: pass
                raise
            time.sleep(0.2)

# --- parse events NDJSON (authoritative per-game source)
finished, aborted, finish_reason, total_games_evt = [], [], None, None
ev_path = os.path.join(logdir, "events.ndjson")
if os.path.isfile(ev_path):
    with open(ev_path, "r", encoding="utf-8", errors="replace") as f:
        for ln in f:
            ln = ln.strip()
            if not ln or not ln.startswith("{"):
                continue
            try:
                ev = json.loads(ln)
            except Exception:
                continue
            name = ev.get("event")
            if name == "game_finished":
                finished.append(ev)
            elif name == "game_aborted":
                aborted.append(ev)
            elif name == "tournament_finished":
                finish_reason = ev.get("reason")
            elif name == "game_started":
                pass

# --- parse stdout log (LLR / Elo / anomalies)
stdout_txt = ""
log_path = os.path.join(logdir, f"{test_id}.log")
if os.path.isfile(log_path):
    with open(log_path, "r", encoding="utf-8", errors="replace") as f:
        stdout_txt = f.read()

llr = None
for m in re.finditer(r"LLR:\s*(-?\d+(?:\.\d+)?)", stdout_txt):
    llr = float(m.group(1))
elo = elo_se = None
for m in re.finditer(r"Elo:\s*(-?\d+(?:\.\d+)?)\s*\+/-\s*(-?\d+(?:\.\d+)?)", stdout_txt):
    elo, elo_se = float(m.group(1)), float(m.group(2))
ptnml = None
m = re.search(r"Ptnml\(0-2\):\s*([^\n]+)", stdout_txt)
if m:
    ptnml = m.group(1).strip()
anomaly_lines = re.findall(r"(?i)stalled|crash|disconnect", stdout_txt)

games = len(finished) + len(aborted)
anomalies = len(aborted) + len(anomaly_lines)

# --- W/D/L from the candidate engine's perspective (candidate name = "candidate")
w = d = l = 0
for g in finished:
    res = str(g.get("result", ""))
    white_is_cand = g.get("white") == "candidate"
    if res == "1-0":
        score = 1.0 if white_is_cand else 0.0
    elif res == "0-1":
        score = 0.0 if white_is_cand else 1.0
    elif res in ("1/2-1/2", "0.5"):
        score = 0.5
    else:
        continue
    if score == 1.0: w += 1
    elif score == 0.5: d += 1
    else: l += 1

# --- outcome decision
note = ""
if games == 0:
    outcome = "aborted"
    note = "no games recorded (fastchess produced no game events)"
elif anomalies / games > 0.01:
    outcome = "aborted"
    note = f"kill-switch: {anomalies} abnormal game events out of {games} (>1%)"
elif finish_reason == "sprt_h1":
    outcome = "accepted"
elif finish_reason == "sprt_h0":
    outcome = "rejected"
else:
    # valve reached without SPRT decision -> cross-check LLR against bounds
    upper = math.log((1.0 - beta) / alpha)
    lower = math.log(beta / (1.0 - alpha))
    if llr is not None and llr >= upper:
        outcome = "accepted"
        note = f"LLR {llr:.2f} >= upper bound {upper:.2f} (no explicit sprt_h1 reason)"
    elif llr is not None and llr <= lower:
        outcome = "rejected"
        note = f"LLR {llr:.2f} <= lower bound {lower:.2f} (no explicit sprt_h0 reason)"
    else:
        outcome = "inconclusive"
        note = f"max_games valve reached ({games} games) without SPRT decision" + (f"; LLR {llr:.2f}" if llr is not None else "")
if match_rc != 0 and outcome not in ("aborted",):
    note = (note + "; " if note else "") + f"fastchess exited {match_rc}"
    if games == 0:
        outcome = "aborted"

results = {
    "finished": len(finished),
    "aborted": len(aborted),
    "w": w, "d": d, "l": l,
    "llr": llr,
    "elo": elo,
    "elo_se": elo_se,
    "elo_ci95": (round(1.96 * elo_se, 2) if elo_se is not None else None),
    "ptnml": ptnml,
    "termination_reason": finish_reason,
    "candidate_binary": cand_bin,
    "opponent_binary": opp_bin,
    "self_play": self_play == "1",
    "sprt": {"elo0": elo0, "elo1": elo1, "alpha": alpha, "beta": beta, "model": "logistic"},
    "max_games": maxg,
    "fastchess_exit": match_rc,
    "log_dir": logdir.replace("\\", "/"),
}

# --- registry update
with open(reg_path, "r", encoding="utf-8") as f:
    reg = json.load(f)
entry = next((t for t in reg.get("tests", []) if t.get("id") == test_id), None)
if entry is None:
    sys.stderr.write(f"run_test.sh: internal: test '{test_id}' vanished\n")
    sys.exit(3)
entry["status"] = outcome
entry["finished"] = ts
entry["games_played"] = games
entry["results"] = results
if note:
    entry["notes"] = (str(entry.get("notes", "")).strip() + " | " + note).strip(" |")
reg.setdefault("game_log", []).append({
    "test_id": test_id,
    "date": ts,
    "games": games,
    "w": w, "d": d, "l": l,
    "llr": llr,
    "elo": elo,
    "elo_ci": results["elo_ci95"],
    "outcome": outcome,
})
atomic_write(reg_path, reg)

# --- ledger reconciliation (reserve -> actual played)
with open(led_path, "r", encoding="utf-8") as f:
    led = json.load(f)
delta = games - reserved
led["games_used"] = max(0, int(led["games_used"]) + delta)
cand = led.setdefault("candidates", {}).setdefault(test_id, {"screening_games": 0, "final_games": 0, "total_games": 0, "runs": []})
cand["total_games"] = max(0, int(cand.get("total_games", 0)) + delta)
if ttype in ("strength", "tuning", "speed-nonregression"):
    led["screening_games_used"] = max(0, int(led["screening_games_used"]) + delta)
    cand["screening_games"] = max(0, int(cand.get("screening_games", 0)) + delta)
elif ttype == "final":
    led["final_games_used"] = max(0, int(led["final_games_used"]) + delta)
    cand["final_games"] = max(0, int(cand.get("final_games", 0)) + delta)
cand.setdefault("runs", []).append({
    "timestamp": ts, "test_id": test_id, "type": ttype,
    "reserved": reserved, "played": games, "outcome": outcome,
})
led.setdefault("history", []).append({
    "timestamp": ts, "test_id": test_id, "type": ttype,
    "reserved": reserved, "played": games, "outcome": outcome,
})
atomic_write(led_path, led)

print(f"[RESULT] {ts} test={test_id} outcome={outcome} games={games} (W{w}/D{d}/L{l}) "
      f"llr={llr} elo={elo} ci95=±{results['elo_ci95']} finish={finish_reason}")
print(f"[BUDGET] {ts} RECONCILED test={test_id} reserved={reserved} played={games} games_used={led['games_used']}/{led['global_cap']}")
PYEOF
release_lock "$LEDGER_LOCK"
release_lock "$REG_LOCK"

if [ "$PARSE_RC" -ne 0 ]; then
  # RECONCILED stays 0 -> EXIT trap reconciles the ledger from the events file
  # and marks the registry entry aborted (no auto-retry).
  echo "run_test.sh: error: result parsing/recording failed (rc=$PARSE_RC); see $LOG_DIR" >&2
  exit 3
fi
RECONCILED=1

echo "run_test.sh: $TEST_ID complete. See test_registry.json (status/games_played/results) and $LOG_DIR/"
exit 0
