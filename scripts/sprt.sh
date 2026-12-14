#!/usr/bin/env bash
# Thin wrapper around tests/match.py for an A/B SPRT match (Phase 0, INFRA-4).
# Bash/WSL/Linux equivalent of scripts/sprt.ps1; on Windows PowerShell (.ps1) is
# the primary, tested path. match.py owns referee/statistics; this only supplies
# defaults, checks prerequisites, runs it, and prints Elo/CI/games/verdict.
#
# Usage (from repo root):  bash scripts/sprt.sh
#   A=tests/bin/gm_new B=tests/bin/gm_baseline.exe GAMES=400 MOVETIME=40 SEED=6 bash scripts/sprt.sh
#   DRY_RUN=1 bash scripts/sprt.sh        # print the match.py command, run nothing
# Defaults mirror tests/README_MATCHES.md B1/B2. NOTE: match.py overwrites
# games.*/summary.json inside OUT. 400 games @40ms ~27 min; GAMES=2 is a smoke test.
# Round-2: delegates to scripts/run_match.sh (queue wrapper: exclusive
# lockdir scripts/.match-queue.lock -- flock if available, else atomic mkdir
# spin, which is the Git-Bash case -- one batch at a time, config block to
# <OUT>/match-config.txt, RESULT line from summary.json printed there).
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -z "${A:-}" ] && [ ! -f tests/bin/gm ] && [ -f tests/bin/gm.exe ]; then A=tests/bin/gm.exe; else A="${A:-tests/bin/gm}"; fi
if [ -z "${B:-}" ] && [ ! -f tests/bin/gm_baseline ] && [ -f tests/bin/gm_baseline.exe ]; then B=tests/bin/gm_baseline.exe; else B="${B:-tests/bin/gm_baseline}"; fi
A_NAME="${A_NAME:-candidate}"; B_NAME="${B_NAME:-baseline}"
A_OPT="${A_OPT:-}"; B_OPT="${B_OPT:-}"
GAMES="${GAMES:-400}"; MOVETIME="${MOVETIME:-40}"; SEED="${SEED:-6}"
SPRT="${SPRT:-0,5}"; OUT="${OUT:-tests/results/matches/sprt_manual}"
PYTHON="${PYTHON:-python3}"
command -v "$PYTHON" >/dev/null 2>&1 || PYTHON=python
command -v "$PYTHON" >/dev/null 2>&1 || { echo "error: python not found (set PYTHON=...)" >&2; exit 2; }
[ -x "$A" ] || [ -f "$A" ] || { echo "error: engine binary not found: $A (build it first)" >&2; exit 2; }
[ -f "$B" ] || { echo "error: engine binary not found: $B (build it first)" >&2; exit 2; }
"$PYTHON" -c "import chess" 2>/dev/null || { echo "error: python-chess not importable by $PYTHON -- pip install python-chess" >&2; exit 2; }

echo "== SPRT: A=$A_NAME ($A) vs B=$B_NAME ($B) games=$GAMES movetime=${MOVETIME}ms seed=$SEED sprt=$SPRT out=$OUT (via scripts/run_match.sh queue wrapper)"
# Queue wrapper (same env interface): waits for the lock, records config to
# stdout + <OUT>/match-config.txt, runs tests/match.py, prints RESULT from
# summary.json, releases in trap. DRY_RUN is delegated too (no lock taken).
export A B A_NAME B_NAME A_OPT B_OPT GAMES MOVETIME SEED SPRT OUT PYTHON
exec bash scripts/run_match.sh
