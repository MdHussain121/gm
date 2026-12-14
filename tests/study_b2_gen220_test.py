#!/usr/bin/env python3
"""B2 regression test: genMoves() must not truncate at 220 moves.

Bug (FINDINGS §1): genMoves in src/position.h returned early once n>=220,
silently dropping legal pawn/promotion moves generated last, in
extreme-material positions. Engine perft 1 (leaf count at depth 1, after
makeMove legality filtering) must equal the python-chess legal-move count,
and divide 1 must list every python-chess legal move.

Usage: python tests/study_b2_gen220_test.py [engine-path]
Default engine: tests/bin/gm(.exe) in this repo (build with `make` first), or
$GM_ENGINE if set. Run against gm-baseline.exe to see the failure
(repro perft 1 = 225, not 233).

Also covers a parser-valid 265-move position (more than the often-claimed
249/256 ceilings): genMoves buffers must hold every pseudo-legal move.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

try:
    import chess
except ImportError:
    print("FAIL: python-chess is required")
    sys.exit(2)

DEFAULT_ENGINE = os.environ.get("GM_ENGINE") or str(
    Path(__file__).resolve().parent.parent / "tests" / "bin" / ("gm.exe" if os.name == "nt" else "gm"))
REPRO_FEN = "rrrrrrrk/PPPPPPNB/BQQQQQ1N/Q5Q1/Q6Q/Q4Q2/Q6Q/KQQQQQQ1 w - - 0 1"
MONSTER_FEN = "QQQQQQBk/Q6B/Q6Q/Q6Q/Q6Q/Q6Q/Q6Q/KQQQQQQQ w - - 0 1"
STARTPOS_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
KIWIPETE_FEN = "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"

failures = []


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}: {name}" + (f" ({detail})" if detail else ""))
    if not ok:
        failures.append(name)


def engine_perft(engine, depth, fen):
    out = subprocess.run([engine, "perft", str(depth), fen],
                         capture_output=True, text=True, timeout=120)
    m = re.search(r"perft = (\d+)", out.stdout)
    if not m:
        raise RuntimeError(f"no perft in output for depth={depth} fen={fen!r}:\n{out.stdout}\n{out.stderr}")
    return int(m.group(1))


def engine_divide1(engine, fen):
    out = subprocess.run([engine, "divide", "1", fen],
                         capture_output=True, text=True, timeout=120)
    moves = {}
    for line in out.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] != "Total":
            moves[parts[0]] = int(parts[1])
    return moves


def py_perft(board, depth):
    if depth == 0:
        return 1
    if depth == 1:
        return board.legal_moves.count()
    total = 0
    for move in board.legal_moves:
        board.push(move)
        total += py_perft(board, depth - 1)
        board.pop()
    return total


def main():
    engine = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_ENGINE
    print(f"engine: {engine}")

    # Repro position: every python-chess legal move must be generated.
    board = chess.Board(REPRO_FEN)
    legal = {m.uci() for m in board.legal_moves}
    got1 = engine_perft(engine, 1, REPRO_FEN)
    want1 = len(legal)
    check("repro perft 1 == python-chess legal count", got1 == want1,
          f"engine={got1} python-chess={want1}")
    got2 = engine_perft(engine, 2, REPRO_FEN)
    want2 = py_perft(chess.Board(REPRO_FEN), 2)
    check("repro perft 2 == python-chess perft 2", got2 == want2,
          f"engine={got2} python-chess={want2}")
    div = engine_divide1(engine, REPRO_FEN)
    check("repro divide 1 lists exactly the python-chess legal moves",
          set(div) == legal,
          f"engine={len(div)} python-chess={len(legal)} missing={sorted(legal - set(div))[:8]}")
    check("repro divide 1 contains f7g8q", "f7g8q" in div)

    # Parser-valid monster with 265 pseudo-legal moves (>256 buffers).
    mboard = chess.Board(MONSTER_FEN)
    mlegal = {m.uci() for m in mboard.legal_moves}
    mgot = engine_perft(engine, 1, MONSTER_FEN)
    check("monster perft 1 == python-chess legal count", mgot == len(mlegal),
          f"engine={mgot} python-chess={len(mlegal)}")

    # Canonical perft checks (unchanged by the fix).
    got = engine_perft(engine, 4, STARTPOS_FEN)
    check("startpos perft 4 == 197281", got == 197281, f"engine={got}")
    got = engine_perft(engine, 3, KIWIPETE_FEN)
    check("kiwipete perft 3 == 97862", got == 97862, f"engine={got}")

    if failures:
        print(f"RESULT: FAIL ({len(failures)} check(s) failed)")
        return 1
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
