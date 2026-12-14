#!/usr/bin/env bash
# Thin wrapper around tests/match.py for a Stockfish gauntlet (Phase 0, INFRA-4).
# Bash/WSL/Linux equivalent of scripts/gauntlet.ps1; on Windows PowerShell (.ps1)
# is the primary, tested path. CRITICAL (measured, tests/README_MATCHES.md): the
# LucasChessR Stockfish 19 build ignores UCI_Elo unless UCI_LimitStrength=true is
# ALSO set -- this wrapper always sends both. Nominal Elo is the SF CCRL-Blitz
# anchor, not a measured GM-vs-SF Elo at this TC.
#
# Usage (from repo root):  bash scripts/gauntlet.sh
#   LEVELS="2100,2500" GAMES=30 MOVETIME=50 SEED=21 bash scripts/gauntlet.sh
#   DRY_RUN=1 bash scripts/gauntlet.sh
# Stockfish resolution: $STOCKFISH, then `stockfish` on PATH, then (Git-Bash on
# this host only) the measured LucasChessR path. Override with STOCKFISH=...
# Defaults mirror Section 6: 30 games/level, 50 ms, seed 21 (~2 min/level).
# Round-2: each level delegates to scripts/run_match.sh (queue wrapper:
# exclusive lockdir, one batch at a time, <out>/match-config.txt, RESULT line
# printed there with a "level=<n> " prefix via RESULT_PREFIX).
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -z "${A:-}" ] && [ ! -f tests/bin/gm ] && [ -f tests/bin/gm.exe ]; then A=tests/bin/gm.exe; else A="${A:-tests/bin/gm}"; fi; A_NAME="${A_NAME:-GM}"
GAMES="${GAMES:-30}"; MOVETIME="${MOVETIME:-50}"; SEED="${SEED:-21}"
LEVELS="${LEVELS:-2100,2300,2500,2700}"; OUT_ROOT="${OUT_ROOT:-tests/results/matches}"
PYTHON="${PYTHON:-python3}"
command -v "$PYTHON" >/dev/null 2>&1 || PYTHON=python
command -v "$PYTHON" >/dev/null 2>&1 || { echo "error: python not found (set PYTHON=...)" >&2; exit 2; }
[ -f "$A" ] || { echo "error: engine binary not found: $A (build it first)" >&2; exit 2; }
"$PYTHON" -c "import chess" 2>/dev/null || { echo "error: python-chess not importable by $PYTHON -- pip install python-chess" >&2; exit 2; }

STOCKFISH="${STOCKFISH:-}"
if [ -z "$STOCKFISH" ]; then
  if command -v stockfish >/dev/null 2>&1; then STOCKFISH="$(command -v stockfish)"
  else echo "error: Stockfish not found; set STOCKFISH=<path> or put stockfish on PATH" >&2; exit 2; fi
fi
[ -f "$STOCKFISH" ] || { echo "error: Stockfish binary not found: $STOCKFISH" >&2; exit 2; }

echo "== Gauntlet: A=$A_NAME ($A) vs Stockfish ($STOCKFISH) levels=$LEVELS games=$GAMES movetime=${MOVETIME}ms seed=$SEED"
OLD_IFS="$IFS"; IFS=','
for level in $LEVELS; do
  IFS="$OLD_IFS"
  out="$OUT_ROOT/gauntlet_$level"
  # Queue wrapper per level (same env interface): lockdir (one batch at a
  # time), config block to <out>/match-config.txt, RESULT printed by the
  # wrapper with the level prefix. Elo is per-level relative to the SF
  # nominal level (SPRT off), as before. DRY_RUN delegates (no lock taken).
  export A B="$STOCKFISH" A_NAME B_NAME="SF_Elo$level" B_OPT="UCI_LimitStrength=true,UCI_Elo=$level" \
         GAMES MOVETIME SEED OUT="$out" SPRT=off RESULT_PREFIX="level=$level " PYTHON
  bash scripts/run_match.sh
  IFS=','
done
IFS="$OLD_IFS"
echo "Gauntlet Elo is per-level relative Elo vs the SF nominal; a single GM rating needs a grid fit (see tests/README_MATCHES.md, Section 6: ~2569 nominal)."
