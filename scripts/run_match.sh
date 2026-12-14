#!/usr/bin/env bash
# Match wrapper (round-2 Phase 0 housekeeping + opt1 Phase-0 PT/budget
# rules). Bash twin of scripts/run_match.ps1 (the primary, tested path on
# Windows). Runs tests/match.py exactly once per invocation, after
# acquiring one of N counting slot locks, so at most PARALLEL_SLOTS match
# batches run at once (default 1 = the old one-batch-at-a-time behaviour;
# the orchestrator passes the PT1-calibrated N -- PT rules are
# orchestrator-level; this wrapper only enforces the count it is given).
# MATCH_CONCURRENCY is pinned to 5 (P-cores(6)-1 on the reference
# i7-12650H hybrid host; see DECISIONS.md) as the historical default.
#
# Slot lock (COUNTING, opt1 correction superseding the DECISIONS one-batch
# rule): <commonRoot>/scripts/.match-slots/slot0 .. slot(N-1) -- each an
# atomic `mkdir` lockDIR (create-or-fail), the SAME paths/mechanism as
# run_match.ps1, so .ps1 and .sh callers contend on the same slots. (The
# old flock(1) fast-path is gone: Git Bash here has no flock anyway, and
# mkdir slots are the cross-runtime common denominator.) A waiter tries
# every free slot each poll (1 s), records slot id + pid in the slot dir,
# and releases that slot via trap (EXIT/INT/TERM). Stale handling per slot:
# if a slot dir is >15 s old and the pid in it is dead (`kill -0` fails), a
# waiter atomically renames it aside (only one stealer wins the rename),
# deletes it, and retries. <commonRoot> is resolved via
# `git rev-parse --git-common-dir` (parent of the shared .git dir), so ALL
# worktrees contend on the SAME slots under the main checkout's scripts/.
# Fallback (with warning) to the per-checkout scripts dir if git fails.
# Slots are repo-global (scripts dir), NOT per-OUT. Override the slots
# PARENT dir with LOCK_DIR (testing; it used to denote the single lockdir).
#
# Game budget (opt1, mirrors run_match.ps1): canonical ledger
# <commonRoot>/reports/budget.txt. Resolution order: (1) explicit
# --budget-file <path> argument (or the explicit BUDGET_FILE env, its
# interface twin); (2) env var GM_BUDGET_FILE; (3)
# <git-common-root>/reports/budget.txt (the current behaviour for the
# main checkout and for linked worktrees sharing .git); (4) fail closed
# with a clear error listing the searched paths -- never silently create
# a fresh ledger in a fresh independent clone (whose git-common-root is
# the clone itself and whose reports/budget.txt does not exist, the
# ledger being untracked) and never bypass. To run from such a clone,
# point at the canonical ledger in the ORIGINAL main checkout, e.g.
# --budget-file <main-checkout>/reports/budget.txt or
# GM_BUDGET_FILE=<main-checkout>/reports/budget.txt. The first
# CONFIGURED source wins. BUDGET_TAG=SCREEN (default): refuse
# (exit nonzero) if GAMES exceeds cap-used-reserve; FINAL: refuse if GAMES
# exceeds cap-used; CONTROL counts against the SCREEN pool (used_screen).
# RESERVE_GAMES default 400 (if unset, the file's final_reserve wins). A
# short-lived budget lockdir <commonRoot>/scripts/.budget.lock guards ONLY
# the read-check-write, never the whole match: at match start the wrapper
# RESERVES the requested games (RESERVE log line); at match end it
# RECONCILES to games actually played (summary.json n_games if parseable,
# else the reserved count -- conservative on crash; RECONCILED log line).
# DRY_RUN=1 performs the check (refuses if over budget) but reserves
# nothing, acquires no slot, appends nothing. A missing budget file
# refuses a real run (fail-closed, searched paths listed) and only warns on DRY_RUN.
#
# Config: before running, a config block (date, CPU, engines, movetime,
# Hash options, book, seed, games, sprt, git HEAD) is printed to stdout AND
# written to <OUT>/match-config.txt; afterwards the RESULT line is printed
# from summary.json (same handling sprt.ps1/sprt.sh used to do inline).
# scripts/sprt.{ps1,sh} and scripts/gauntlet.{ps1,sh} delegate here instead
# of calling match.py directly. DRY RUN (DRY_RUN=1) prints config+command
# and exits 0 WITHOUT acquiring the lock.
#
# Interface: environment variables (mirrors sprt.sh conventions):
#   A= B= OUT=                       (required)
#   A_NAME=A B_NAME=B A_OPT= B_OPT= GAMES=100 MOVETIME=30 SEED=1 SPRT=0,5
#   FIXED_N=0 NO_RESIGN=0 MAX_PLIES=300 BOOK_OFFSET=0 RESULT_PREFIX=
#   MATCH_CONCURRENCY=5 QUEUE_TIMEOUT_SEC=0 (0 = wait forever) DRY_RUN=0
#   PYTHON=python3-or-python LOCK_DIR= BUDGET_TAG=SCREEN RESERVE_GAMES=400
#   PARALLEL_SLOTS=1 BUDGET_FILE= GM_BUDGET_FILE=   (BUDGET_FILE = explicit
#   twin of --budget-file; GM_BUDGET_FILE is resolution step 2)
# Usage (from repo root):  A=tests/bin/gm.exe B=tests/bin/gm.exe OUT=tests/results/matches/smoke GAMES=4 MOVETIME=10 bash scripts/run_match.sh
#   Optional explicit budget argument: --budget-file <path> (or --budget-file=<path>).
#   From a fresh independent clone: ... bash scripts/run_match.sh --budget-file /path/to/main-checkout/reports/budget.txt
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

# Optional explicit budget argument (resolution step 1, twin of -BudgetFile
# in run_match.ps1): --budget-file <path> | --budget-file=<path>. Anything
# else stops parsing (the historical interface is env vars, no positionals).
BUDGET_FILE_EXPLICIT=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --budget-file)
      [ "$#" -ge 2 ] || { echo "error: --budget-file requires a path argument" >&2; exit 2; }
      BUDGET_FILE_EXPLICIT="$2"; shift 2 ;;
    --budget-file=*) BUDGET_FILE_EXPLICIT="${1#--budget-file=}"; shift ;;
    *) break ;;
  esac
done

MATCH_CONCURRENCY="${MATCH_CONCURRENCY:-5}" # pinned: P-cores(6)-1 (reference host)
: "${A:?set A=<engine A binary>}"
: "${B:?set B=<engine B binary>}"
: "${OUT:?set OUT=<output dir>}"
A_NAME="${A_NAME:-A}"; B_NAME="${B_NAME:-B}"
A_OPT="${A_OPT:-}"; B_OPT="${B_OPT:-}"
GAMES="${GAMES:-100}"; MOVETIME="${MOVETIME:-30}"; SEED="${SEED:-1}"
SPRT="${SPRT:-0,5}"; MAX_PLIES="${MAX_PLIES:-300}"; BOOK_OFFSET="${BOOK_OFFSET:-0}"
FIXED_N="${FIXED_N:-0}"; NO_RESIGN="${NO_RESIGN:-0}"; DRY_RUN="${DRY_RUN:-0}"
RESULT_PREFIX="${RESULT_PREFIX:-}"; QUEUE_TIMEOUT_SEC="${QUEUE_TIMEOUT_SEC:-0}"
BUDGET_TAG="${BUDGET_TAG:-SCREEN}"
if [ -n "${RESERVE_GAMES+set}" ]; then RESERVE_GAMES_EXPLICIT=1; else RESERVE_GAMES=400; RESERVE_GAMES_EXPLICIT=0; fi
PARALLEL_SLOTS="${PARALLEL_SLOTS:-1}"; BUDGET_FILE="${BUDGET_FILE:-}"
case "$(echo "$BUDGET_TAG" | tr '[:lower:]' '[:upper:]')" in
  SCREEN|FINAL|CONTROL) BUDGET_TAG="$(echo "$BUDGET_TAG" | tr '[:lower:]' '[:upper:]')" ;;
  *) echo "error: BUDGET_TAG must be SCREEN, FINAL or CONTROL (got '$BUDGET_TAG')" >&2; exit 2 ;;
esac
case "$PARALLEL_SLOTS" in (*[!0-9]*|'') echo "error: PARALLEL_SLOTS must be a positive integer (got '$PARALLEL_SLOTS')" >&2; exit 2 ;; esac
[ "$PARALLEL_SLOTS" -ge 1 ] || { echo "error: PARALLEL_SLOTS must be >= 1" >&2; exit 2; }
case "$GAMES" in (*[!0-9-]*|'') echo "error: GAMES must be an integer >= 0 (got '$GAMES')" >&2; exit 2 ;; esac
[ "$GAMES" -ge 0 ] || { echo "error: GAMES must be >= 0" >&2; exit 2; }
case "$RESERVE_GAMES" in (*[!0-9]*|'') echo "error: RESERVE_GAMES must be an integer >= 0 (got '$RESERVE_GAMES')" >&2; exit 2 ;; esac
# Shared repo-global lock location: `git rev-parse --git-common-dir` returns
# the MAIN repo's .git (absolute in a linked worktree, relative ".git" in the
# main checkout); its parent is the common root shared by all worktrees.
COMMON_SCRIPTS_DIR="$SCRIPT_DIR"
COMMON_ROOT="$REPO_ROOT"
_common_dir_raw="$(git -C "$REPO_ROOT" rev-parse --git-common-dir 2>/dev/null || true)"
if [ -n "$_common_dir_raw" ]; then
  case "$_common_dir_raw" in
    /*|[A-Za-z]:*) _common_dir="$_common_dir_raw" ;;
    *) _common_dir="$REPO_ROOT/$_common_dir_raw" ;;
  esac
  _common_root="$(dirname "$_common_dir")"
  if command -v cygpath >/dev/null 2>&1; then
    _common_root="$(cygpath -m "$_common_root" 2>/dev/null || echo "$_common_root")"
  fi
  mkdir -p "$_common_root/scripts"
  COMMON_SCRIPTS_DIR="$_common_root/scripts"
  COMMON_ROOT="$_common_root"
else
  echo "warning: could not resolve git common dir (git rev-parse --git-common-dir failed); falling back to per-checkout lock under $SCRIPT_DIR" >&2
fi
# LOCK_DIR (testing) denotes the slots PARENT dir.
SLOTS_DIR="${LOCK_DIR:-$COMMON_SCRIPTS_DIR/.match-slots}"
mkdir -p "$SLOTS_DIR"
BUDGET_LOCKDIR="$COMMON_SCRIPTS_DIR/.budget.lock"
# Budget resolution order (verifier F1, mirrors run_match.ps1): (1)
# explicit --budget-file argument, else explicit BUDGET_FILE env;
# (2) env GM_BUDGET_FILE; (3) <git-common-root>/reports/budget.txt
# (main checkout and linked worktrees sharing .git); (4) if resolved
# file does not exist, fail closed below listing searched paths --
# never silently create a fresh ledger in a fresh clone, never bypass.
# The first CONFIGURED source wins (a configured-but-missing path fails
# rather than silently falling back to a different ledger).
_cand_common="$COMMON_ROOT/reports/budget.txt"
BUDGET_SOURCE=""; BUDGET_SEARCHED=""
if [ -n "$BUDGET_FILE_EXPLICIT" ]; then
  BUDGET_FILE="$BUDGET_FILE_EXPLICIT"; BUDGET_SOURCE="--budget-file parameter"
  BUDGET_SEARCHED="1. --budget-file parameter: $BUDGET_FILE"
elif [ -n "${BUDGET_FILE:-}" ]; then
  BUDGET_SOURCE="BUDGET_FILE env (explicit)"
  BUDGET_SEARCHED="1. --budget-file parameter: (not set); explicit BUDGET_FILE env: $BUDGET_FILE"
elif [ -n "${GM_BUDGET_FILE:-}" ]; then
  BUDGET_FILE="$GM_BUDGET_FILE"; BUDGET_SOURCE="env GM_BUDGET_FILE"
  BUDGET_SEARCHED="1. --budget-file parameter: (not set); 2. env GM_BUDGET_FILE: $BUDGET_FILE"
else
  BUDGET_FILE="$_cand_common"; BUDGET_SOURCE="git-common-root reports/budget.txt"
  BUDGET_SEARCHED="1. --budget-file parameter: (not set); 2. env GM_BUDGET_FILE: (not set); 3. git-common-root: $_cand_common"
fi
BUDGET_MISSING_DETAIL="$(printf 'BUDGET REFUSED: budget file not found (fail-closed; no ledger created, no bypass).\nSearched (in order): %s\nResolved budget file: %s (source: %s)\nHint: point at the canonical ledger in the ORIGINAL main checkout, e.g. --budget-file <main-checkout>/reports/budget.txt or GM_BUDGET_FILE=<main-checkout>/reports/budget.txt\n(linked worktrees of the main checkout resolve it automatically via git-common-dir; a fresh independent clone does not).' "$BUDGET_SEARCHED" "$BUDGET_FILE" "$BUDGET_SOURCE")"
PYTHON="${PYTHON:-python3}"
command -v "$PYTHON" >/dev/null 2>&1 || PYTHON=python
# Measured host quirk (opt1): engines launched from Git Bash die instantly
# (missing MinGW runtime DLLs; match.py then fails Errno 22 on stdin)
# because inherited Windows PATH entries are not converted for native-child
# DLL search. Prepending g++'s dir (MSYS form) fixes bench + matches.
_gxx="$(command -v g++ 2>/dev/null || true)"
if [ -n "$_gxx" ]; then PATH="$(dirname "$_gxx"):$PATH"; export PATH; fi
command -v "$PYTHON" >/dev/null 2>&1 || { echo "error: python not found (set PYTHON=...)" >&2; exit 2; }
[ -f "$A" ] || { echo "error: engine binary not found: $A (build it first)" >&2; exit 2; }
[ -f "$B" ] || { echo "error: engine binary not found: $B (build it first)" >&2; exit 2; }
"$PYTHON" -c "import chess" 2>/dev/null || { echo "error: python-chess not importable by $PYTHON -- pip install python-chess" >&2; exit 2; }

stamp() { date '+%Y-%m-%d %H:%M:%S %z'; }
opt_value() { # $1=optstring $2=name -> value or empty
  local oldIFS="$IFS" part key
  IFS=','
  for part in $1; do
    IFS="$oldIFS"
    part="$(echo "$part" | sed 's/^ *//;s/ *$//')"
    key="$(echo "$part" | cut -d= -f1)"
    if [ "$(echo "$key" | tr '[:upper:]' '[:lower:]')" = "$(echo "$2" | tr '[:upper:]' '[:lower:]')" ]; then
      echo "$part" | cut -d= -f2- | sed 's/^ *//;s/ *$//'; return 0
    fi
    IFS=','
  done
  IFS="$oldIFS"
  return 0
}
HASH_A="$(opt_value "$A_OPT" Hash)"; [ -n "$HASH_A" ] || HASH_A="(not passed; engine default 128)"
HASH_B="$(opt_value "$B_OPT" Hash)"; [ -n "$HASH_B" ] || HASH_B="(not passed; engine default 128)"

# ---- opt1 budget + counting-slot helpers (mirror run_match.ps1) ----------
SLOT_ID=""; SLOT_PATH=""; SLOT_HELD=""
SLOT_ID_FOR_CONFIG="none (not acquired)"
BUDGET_INFO_FOR_CONFIG="not checked"
BUDGET_RESERVED_FOR_CONFIG=0
BUDGET_RESERVED=0; BUDGET_RECONCILED=0
BUDGET_GATE_OK=0; BUDGET_CAP=0; BUDGET_USED=0; BUDGET_USED_SCREEN=0; BUDGET_USED_FINAL=0
BUDGET_EFF_RESERVE=0; BUDGET_AVAILABLE=0; BUDGET_RESERVED_NOW=0; BUDGET_USED_AFTER=0

try_steal_stale() { # $1=lockdir path $2=min_age_sec (default 15; budget lock uses 120); 0 if stolen
  local path="$1" min_age="${2:-15}" owner_pid lock_mtime lock_age stale_dir owner_pid2
  [ -f "$path/pid" ] || return 1
  owner_pid="$(cat "$path/pid" 2>/dev/null || echo 0)"
  case "$owner_pid" in (*[!0-9]*|'') owner_pid=0 ;; esac
  [ "$owner_pid" -gt 0 ] || return 1
  lock_mtime="$(stat -c %Y "$path" 2>/dev/null || date +%s)"
  lock_age=$(( $(date +%s) - lock_mtime ))
  if [ "$lock_age" -gt "$min_age" ] && ! kill -0 "$owner_pid" 2>/dev/null; then
    # Re-verify immediately before the rename: a concurrent stealer may
    # already have replaced this lockdir with a fresh live one since the
    # checks above. Only rename if it is still the same dead, old lock.
    owner_pid2="$(cat "$path/pid" 2>/dev/null || echo 0)"
    case "$owner_pid2" in (*[!0-9]*|'') owner_pid2=0 ;; esac
    [ "$owner_pid2" = "$owner_pid" ] || return 1
    lock_mtime="$(stat -c %Y "$path" 2>/dev/null || date +%s)"
    lock_age=$(( $(date +%s) - lock_mtime ))
    [ "$lock_age" -gt "$min_age" ] || return 1
    kill -0 "$owner_pid2" 2>/dev/null && return 1
    stale_dir="$path.stale.$$.${RANDOM}"
    if mv "$path" "$stale_dir" 2>/dev/null; then
      echo "[MATCH-QUEUE] $(stamp) stale lock stolen ($path owner pid $owner_pid dead, age ${lock_age}s): renamed aside to $stale_dir"
      rm -rf "$stale_dir" 2>/dev/null || true
      return 0
    fi
  fi
  return 1
}

acquire_dir_lock() { # $1=path $2=timeout_sec(0=forever) $3=min_age_sec for stale steal (default 15); 0 ok / 1 timeout
  local path="$1" timeout="${2:-0}" min_age="${3:-15}" start
  start="$(date +%s)"
  while ! mkdir "$path" 2>/dev/null; do
    try_steal_stale "$path" "$min_age" || true
    if [ "$timeout" -gt 0 ] && [ $(( $(date +%s) - start )) -gt "$timeout" ]; then return 1; fi
    sleep 1
  done
  echo "$$" > "$path/pid"
  return 0
}

release_dir_lock() { # owner-checked: never delete a successor's recreated lock
  local owner_pid=""
  if [ -f "$1/pid" ]; then owner_pid="$(cat "$1/pid" 2>/dev/null || echo "")"; fi
  case "$owner_pid" in (*[!0-9]*|'') owner_pid="" ;; esac
  if [ -n "$owner_pid" ] && [ "$owner_pid" != "$$" ]; then
    echo "[MATCH-QUEUE] $(stamp) release skipped for $1 (owner pid $owner_pid != $$; lock was stolen/recreated)" >&2
    return 0
  fi
  rm -rf "$1" 2>/dev/null || true
}

acquire_slot() { # sets SLOT_ID/SLOT_PATH; 0 ok / 1 timeout
  local start i p
  start="$(date +%s)"
  while true; do
    i=0
    while [ "$i" -lt "$PARALLEL_SLOTS" ]; do
      p="$SLOTS_DIR/slot$i"
      if mkdir "$p" 2>/dev/null; then
        echo "$$" > "$p/pid"; echo "$i" > "$p/slot"
        SLOT_ID="$i"; SLOT_PATH="$p"; return 0
      fi
      try_steal_stale "$p" || true
      i=$((i + 1))
    done
    if [ "$QUEUE_TIMEOUT_SEC" -gt 0 ] && [ $(( $(date +%s) - start )) -gt "$QUEUE_TIMEOUT_SEC" ]; then return 1; fi
    sleep 1
  done
}

budget_gate() { # $1=reserve_flag(0/1); sets BUDGET_* globals; 0 ok / 1 refuse / 2 lock-or-python failure
  local reserve_flag="$1" out res_val
  # 120s stale floor for the budget lock only (slots keep 15s): the
  # read-modify-write below is milliseconds long, so never steal young.
  acquire_dir_lock "$BUDGET_LOCKDIR" 60 120 || { echo "error: BUDGET REFUSED: could not acquire budget lock $BUDGET_LOCKDIR within 60s" >&2; return 2; }
  if [ "$RESERVE_GAMES_EXPLICIT" = "1" ]; then res_val="$RESERVE_GAMES"; else res_val=-1; fi
  out="$("$PYTHON" - "$BUDGET_FILE" "$BUDGET_TAG" "$GAMES" "$res_val" "$reserve_flag" "$OUT" "$(stamp)" <<'PYEOF'
import os, re, sys, time, uuid
path, tag = sys.argv[1], sys.argv[2]
games, res_val, reserve_flag = int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
outdir, stamp = sys.argv[6], sys.argv[7]
def read_budget(p):
    d = {'cap':0,'reserve':400,'screen_cap':0,'used':0,'used_screen':0,'used_final':0}
    lines = open(p, encoding='utf-8', errors='replace').read().splitlines()
    for l in lines:
        m = re.match(r'^\s*([A-Za-z_]+)\s*=\s*(-?\d+)\s*$', l)
        if m:
            k, v = m.group(1), int(m.group(2))
            if k == 'global_cap': d['cap'] = v
            elif k == 'final_reserve': d['reserve'] = v
            elif k == 'screen_cap_per_candidate': d['screen_cap'] = v
            elif k == 'used': d['used'] = v
            elif k == 'used_screen': d['used_screen'] = v
            elif k == 'used_final': d['used_final'] = v
    return d, lines
def write_budget(p, lines, used, us, uf):
    setv = {'used':used,'used_screen':us,'used_final':uf}; seen = set(); out = []
    for l in lines:
        m = re.match(r'^(\s*)([A-Za-z_]+)(\s*=\s*).*$', l)
        if m and m.group(2) in setv:
            seen.add(m.group(2)); out.append(m.group(1) + m.group(2) + m.group(3) + str(setv[m.group(2)]))
        else: out.append(l)
    for k in ('used','used_screen','used_final'):
        if k not in seen: out.append(k + '=' + str(setv[k]))
    # Unique temp per write (pid+uuid) + retried replace: a concurrent
    # replace (or AV/indexer handle) can fail transiently on Windows.
    tmp = p + '.tmp.' + str(os.getpid()) + '.' + uuid.uuid4().hex
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f: f.write('\n'.join(out) + '\n')
    last_err = None
    for attempt in range(5):
        try:
            os.replace(tmp, p); last_err = None; break
        except OSError as e:
            last_err = e
            if attempt < 4: time.sleep(0.2)
    if last_err is not None:
        try: os.unlink(tmp)
        except OSError: pass
        raise last_err
d, lines = read_budget(path)
eff = res_val if res_val >= 0 else d['reserve']
avail = d['cap'] - d['used'] if tag == 'FINAL' else d['cap'] - d['used'] - eff
ok = 1 if games <= avail else 0
reserved = 0; used_after = d['used']
if ok and reserve_flag:
    used2 = d['used'] + games; us = d['used_screen']; uf = d['used_final']
    if tag == 'FINAL': uf += games
    else: us += games
    write_budget(path, lines, used2, us, uf)
    log_line = '#log %s | %s | requested=%d | played=0 | out=%s | RESERVE reserved=%d used_now=%d note=reserved-at-start\n' % (stamp, tag, games, outdir, games, used2)
    last_err = None
    for attempt in range(5):
        try:
            with open(path, 'a', encoding='utf-8', newline='\n') as f: f.write(log_line)
            last_err = None; break
        except OSError as e:
            last_err = e
            if attempt < 4: time.sleep(0.2)
    if last_err is not None: raise last_err
    reserved = games; used_after = used2
print('\t'.join(str(x) for x in (ok, d['cap'], d['used'], d['used_screen'], d['used_final'], eff, avail, reserved, used_after)))
PYEOF
)" || { release_dir_lock "$BUDGET_LOCKDIR"; echo "error: BUDGET REFUSED: budget gate python failed" >&2; return 2; }
  release_dir_lock "$BUDGET_LOCKDIR"
  IFS=$'\t' read -r BUDGET_GATE_OK BUDGET_CAP BUDGET_USED BUDGET_USED_SCREEN BUDGET_USED_FINAL BUDGET_EFF_RESERVE BUDGET_AVAILABLE BUDGET_RESERVED_NOW BUDGET_USED_AFTER <<< "$out"
  [ "$BUDGET_GATE_OK" = "1" ] && return 0
  return 1
}

budget_reconcile() { # $1=reserved $2=played
  local reserved="$1" played="$2" used_now
  [ "$reserved" -gt 0 ] || return 0
  acquire_dir_lock "$BUDGET_LOCKDIR" 60 120 || { echo "warning: BUDGET RECONCILE FAILED: could not acquire budget lock $BUDGET_LOCKDIR (reservation $reserved tag=$BUDGET_TAG out=$OUT kills? reconcile by hand)" >&2; return 1; }
  used_now="$("$PYTHON" - "$BUDGET_FILE" "$BUDGET_TAG" "$GAMES" "$reserved" "$played" "$OUT" "$(stamp)" <<'PYEOF'
import os, re, sys, time, uuid
path, tag = sys.argv[1], sys.argv[2]
games_req, reserved, played = int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
outdir, stamp = sys.argv[6], sys.argv[7]
def read_budget(p):
    d = {'cap':0,'reserve':400,'screen_cap':0,'used':0,'used_screen':0,'used_final':0}
    lines = open(p, encoding='utf-8', errors='replace').read().splitlines()
    for l in lines:
        m = re.match(r'^\s*([A-Za-z_]+)\s*=\s*(-?\d+)\s*$', l)
        if m:
            k, v = m.group(1), int(m.group(2))
            if k == 'global_cap': d['cap'] = v
            elif k == 'final_reserve': d['reserve'] = v
            elif k == 'screen_cap_per_candidate': d['screen_cap'] = v
            elif k == 'used': d['used'] = v
            elif k == 'used_screen': d['used_screen'] = v
            elif k == 'used_final': d['used_final'] = v
    return d, lines
def write_budget(p, lines, used, us, uf):
    setv = {'used':used,'used_screen':us,'used_final':uf}; seen = set(); out = []
    for l in lines:
        m = re.match(r'^(\s*)([A-Za-z_]+)(\s*=\s*).*$', l)
        if m and m.group(2) in setv:
            seen.add(m.group(2)); out.append(m.group(1) + m.group(2) + m.group(3) + str(setv[m.group(2)]))
        else: out.append(l)
    for k in ('used','used_screen','used_final'):
        if k not in seen: out.append(k + '=' + str(setv[k]))
    # Unique temp per write (pid+uuid) + retried replace: a concurrent
    # replace (or AV/indexer handle) can fail transiently on Windows.
    tmp = p + '.tmp.' + str(os.getpid()) + '.' + uuid.uuid4().hex
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f: f.write('\n'.join(out) + '\n')
    last_err = None
    for attempt in range(5):
        try:
            os.replace(tmp, p); last_err = None; break
        except OSError as e:
            last_err = e
            if attempt < 4: time.sleep(0.2)
    if last_err is not None:
        try: os.unlink(tmp)
        except OSError: pass
        raise last_err
d, lines = read_budget(path)
delta = played - reserved
used2 = max(0, d['used'] + delta); us = d['used_screen']; uf = d['used_final']
if tag == 'FINAL': uf = max(0, uf + delta)
else: us = max(0, us + delta)
write_budget(path, lines, used2, us, uf)
log_line = '#log %s | %s | requested=%d | played=%d | out=%s | RECONCILED reserved=%d delta=%d used_now=%d\n' % (stamp, tag, games_req, played, outdir, reserved, delta, used2)
last_err = None
for attempt in range(5):
    try:
        with open(path, 'a', encoding='utf-8', newline='\n') as f: f.write(log_line)
        last_err = None; break
    except OSError as e:
        last_err = e
        if attempt < 4: time.sleep(0.2)
if last_err is not None: raise last_err
print(used2)
PYEOF
)" || { release_dir_lock "$BUDGET_LOCKDIR"; echo "warning: BUDGET RECONCILE FAILED: reconcile python failed (reservation $reserved)" >&2; return 1; }
  release_dir_lock "$BUDGET_LOCKDIR"
  echo "[BUDGET] $(stamp) reconciled tag=$BUDGET_TAG reserved=$reserved played=$played delta=$((played - reserved)) used_now=$used_now file=$BUDGET_FILE"
  return 0
}

parse_played_games() { # prints summary.json n_games or returns 1
  local v
  v="$("$PYTHON" -c 'import json,sys
try:
    print(int(json.load(open(sys.argv[1]))["n_games"]))
except Exception:
    pass' "$OUT/summary.json" 2>/dev/null || true)"
  case "$v" in (*[!0-9]*|'') return 1 ;; esac
  echo "$v"
}

args=(tests/match.py --a "$A" --a-name "$A_NAME" --b "$B" --b-name "$B_NAME"
      --games "$GAMES" --movetime "$MOVETIME" --seed "$SEED" --sprt "$SPRT" --out "$OUT"
      --max-plies "$MAX_PLIES" --book-offset "$BOOK_OFFSET")
[ -n "$A_OPT" ] && args+=(--a-opt "$A_OPT")
[ -n "$B_OPT" ] && args+=(--b-opt "$B_OPT")
[ "$FIXED_N" = "1" ] && args+=(--fixed-n)
[ "$NO_RESIGN" = "1" ] && args+=(--no-resign)

CPU_MODEL="$(grep -m1 'model name' /proc/cpuinfo 2>/dev/null | cut -d: -f2- | sed 's/^ *//;s/ *$//' || true)"
[ -n "$CPU_MODEL" ] || CPU_MODEL="$(uname -m 2>/dev/null || echo unknown)"
CPU_LOGICAL="$(nproc 2>/dev/null || echo unknown)"
GIT_HEAD="$(git -C "$REPO_ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)"

emit_config() { # $1=queue state $2=wait seconds
  local lines=(
    "== MATCH CONFIG (run_match.sh queue wrapper) =="
    "date=$(stamp)"
    "host=$(hostname 2>/dev/null || echo unknown)"
    "cpu_model=$CPU_MODEL"
    "cpu_logical=$CPU_LOGICAL cpu_p_cores=6 (i7-12650H hybrid reference topology)"
    "match_concurrency=$MATCH_CONCURRENCY (pinned: P-cores(6)-1; counting slots enforce at most PARALLEL_SLOTS batches at once)"
    "engine_a=$A name=$A_NAME opts=$A_OPT"
    "engine_b=$B name=$B_NAME opts=$B_OPT"
    "hash_a=$HASH_A"
    "hash_b=$HASH_B"
    "movetime_ms=$MOVETIME"
    "book=24-opening (tests/match.py builtin)"
    "seed=$SEED games=$GAMES sprt=$SPRT fixed_n=$FIXED_N no_resign=$NO_RESIGN max_plies=$MAX_PLIES book_offset=$BOOK_OFFSET"
    "git_head=$GIT_HEAD"
    "lock=$SLOTS_DIR (counting slots slot0..slot$((PARALLEL_SLOTS - 1)); state=$1 wait_seconds=$2)"
    "slot=$SLOT_ID_FOR_CONFIG parallel_slots=$PARALLEL_SLOTS"
    "budget_tag=$BUDGET_TAG budget_file=$BUDGET_FILE games_reserved=$BUDGET_RESERVED_FOR_CONFIG budget_info=$BUDGET_INFO_FOR_CONFIG"
    "out=$OUT"
    "match_command=$PYTHON ${args[*]}"
    "== END MATCH CONFIG =="
  )
  printf '%s\n' "${lines[@]}"
  mkdir -p "$OUT"
  printf '%s\n' "${lines[@]}" > "$OUT/match-config.txt"
}

# ---- budget gate (opt1): pre-check, fail fast before any slot wait ----
if [ ! -f "$BUDGET_FILE" ]; then
  if [ "$DRY_RUN" = "1" ]; then
    printf 'warning: BUDGET: %s (DRY_RUN only warns; a real run would be refused fail-closed)\n' "$BUDGET_MISSING_DETAIL" >&2
    BUDGET_INFO_FOR_CONFIG="MISSING file=$BUDGET_FILE"
  else
    printf 'error: %s\n' "$BUDGET_MISSING_DETAIL" >&2; exit 2
  fi
else
  gate_rc=0; budget_gate 0 || gate_rc=$?
  [ "$gate_rc" -eq 2 ] && exit 2
  BUDGET_INFO_FOR_CONFIG="tag=$BUDGET_TAG cap=$BUDGET_CAP used=$BUDGET_USED used_screen=$BUDGET_USED_SCREEN used_final=$BUDGET_USED_FINAL reserve=$BUDGET_EFF_RESERVE available=$BUDGET_AVAILABLE requested=$GAMES"
  echo "[BUDGET] $(stamp) gate tag=$BUDGET_TAG requested=$GAMES cap=$BUDGET_CAP used=$BUDGET_USED reserve=$BUDGET_EFF_RESERVE available=$BUDGET_AVAILABLE file=$BUDGET_FILE"
  if [ "$BUDGET_GATE_OK" != "1" ]; then
    echo "error: BUDGET REFUSED: tag=$BUDGET_TAG requested $GAMES games exceeds available $BUDGET_AVAILABLE (cap=$BUDGET_CAP used=$BUDGET_USED reserve=$BUDGET_EFF_RESERVE file=$BUDGET_FILE)" >&2; exit 2
  fi
fi

if [ "$DRY_RUN" = "1" ]; then
  echo "[MATCH-QUEUE] $(stamp) DRY-RUN: not acquiring slot ($SLOTS_DIR); printing config + command only."
  emit_config "dry-run (slot not acquired)" 0
  exit 0
fi

# ---- trap first: every exit path reconciles the budget (if reserved and
# not yet reconciled) and releases the slot --------------------------------
WAIT_START_EPOCH="$(date +%s)"
ACQUIRED_EPOCH="$(date +%s)"
release_lock() {
  local rc=$? held=0 played
  if [ -n "${ACQUIRED_EPOCH:-}" ]; then held=$(( $(date +%s) - ACQUIRED_EPOCH )); fi
  if [ -n "${SLOT_HELD:-}" ]; then
    if [ "${BUDGET_RESERVED:-0}" -gt 0 ] && [ "${BUDGET_RECONCILED:-0}" -eq 0 ]; then
      played="$(parse_played_games || true)"
      [ -n "$played" ] || played="$GAMES"
      budget_reconcile "$BUDGET_RESERVED" "$played" || echo "warning: BUDGET RECONCILE FAILED in trap (reservation $BUDGET_RESERVED tag=$BUDGET_TAG out=$OUT) -- reconcile by hand" >&2
      BUDGET_RECONCILED=1
    fi
    rm -rf "$SLOT_PATH" 2>/dev/null || true
    echo "[MATCH-QUEUE] $(stamp) released slot ${SLOT_ID:-?} ($SLOT_PATH) (held ${held}s)"
    SLOT_HELD=""
  fi
  exit "$rc"
}
trap release_lock EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# ---- acquire a counting slot (atomic mkdir), with per-slot stale steal ----
echo "[MATCH-QUEUE] $(stamp) waiting for a free slot in $SLOTS_DIR via atomic mkdir slots (PARALLEL_SLOTS=$PARALLEL_SLOTS; MATCH_CONCURRENCY=$MATCH_CONCURRENCY)"
if ! acquire_slot; then
  echo "error: timed out after ${QUEUE_TIMEOUT_SEC}s waiting for a free match slot in $SLOTS_DIR (PARALLEL_SLOTS=$PARALLEL_SLOTS)" >&2; exit 2
fi
SLOT_HELD=1
ACQUIRED_EPOCH="$(date +%s)"
WAIT_SECS=$(( ACQUIRED_EPOCH - WAIT_START_EPOCH ))
SLOT_ID_FOR_CONFIG="$SLOT_ID path=$SLOT_PATH"
echo "[MATCH-QUEUE] $(stamp) acquired slot $SLOT_ID ($SLOT_PATH) after waiting ${WAIT_SECS}s (pid=$$)"

# ---- reserve the requested games under the short budget lock (authoritative) ----
gate_rc=0; budget_gate 1 || gate_rc=$?
[ "$gate_rc" -eq 2 ] && exit 2
if [ "$BUDGET_GATE_OK" != "1" ]; then
  echo "error: BUDGET REFUSED: tag=$BUDGET_TAG requested $GAMES games exceeds available $BUDGET_AVAILABLE at reservation time (cap=$BUDGET_CAP used=$BUDGET_USED reserve=$BUDGET_EFF_RESERVE file=$BUDGET_FILE)" >&2; exit 2
fi
BUDGET_RESERVED="$BUDGET_RESERVED_NOW"; BUDGET_RECONCILED=0; BUDGET_RESERVED_FOR_CONFIG="$BUDGET_RESERVED"
BUDGET_INFO_FOR_CONFIG="tag=$BUDGET_TAG cap=$BUDGET_CAP used_before=$BUDGET_USED used_after_reserve=$BUDGET_USED_AFTER reserve=$BUDGET_EFF_RESERVE available_before=$BUDGET_AVAILABLE requested=$GAMES"
echo "[BUDGET] $(stamp) reserved tag=$BUDGET_TAG games=$GAMES used_now=$BUDGET_USED_AFTER file=$BUDGET_FILE"

emit_config "acquired slot $SLOT_ID at $(stamp)" "$WAIT_SECS"
[ -f "$OUT/summary.json" ] && echo "WARNING: $OUT/summary.json exists; match.py will overwrite its games/summary files." || true

set +e
"$PYTHON" "${args[@]}"
match_rc=$?
set -e
played="$(parse_played_games || true)"
[ -n "$played" ] || played="$GAMES"
budget_reconcile "$BUDGET_RESERVED" "$played" || echo "warning: BUDGET RECONCILE FAILED (counters still hold reservation $BUDGET_RESERVED tag=$BUDGET_TAG out=$OUT) -- reconcile by hand" >&2
BUDGET_RECONCILED=1
if [ "$match_rc" -ne 0 ]; then
  echo "error: tests/match.py failed with exit code $match_rc (run via run_match queue wrapper; slot released and budget reconciled by trap)" >&2
  exit "$match_rc"
fi
"$PYTHON" -c '
import json,sys
d=json.load(open(sys.argv[1])); s=d.get("sprt"); prefix=sys.argv[2]
v="n/a (SPRT off or fixed-n)" if not s else "%s (LLR=%.3f, bounds [%.3f, %.3f])" % (s["verdict"],s["llr"],s["lower"],s["upper"])
w=d["wdl_a"]
print("RESULT %sElo=%.1f 95%%CI=[%.1f,%.1f] games=%d WDL(A)=%d-%d-%d verdict=%s" % (prefix,d["elo"],d["ci95"][0],d["ci95"][1],d["n_games"],w[0],w[1],w[2],v))
' "$OUT/summary.json" "$RESULT_PREFIX"
# trap on EXIT releases the slot and prints the release timestamp.
