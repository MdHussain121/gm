#!/usr/bin/env python3
"""Build tools/openings/suite_v1.pgn — the sanctioned GM match opening suite (v1).

Provenance (see tools/openings/README.md):
  - Base set: the 24 hand-written openings from tests/match.py:BOOK (imported
    directly so the two harnesses cannot drift).
  - Additions: 24 well-known standard ECO lines hand-authored below.
  - NOT generated from the engine's own book.bin, not mined from engine
    self-play. Every line is validated move-by-move with python-chess
    (legality + game-not-over) before it is written.

Output: one PGN "game" per opening (startpos + SAN moves, Result "*"),
consumed by fastchess via `-openings file=suite_v1.pgn format=pgn`.
Each opening is played as a colour-swapped pair by the match scheduler
(fastchess swaps colours on odd game ids within the 2-game round structure).

Usage: python tools/openings/build_suite_v1.py [--out PATH]
Prints sha256 of the written file (register it in test_registry.json).
"""
import argparse
import hashlib
import importlib.util
import sys
from pathlib import Path

import chess

ROOT = Path(__file__).resolve().parent.parent.parent

# --- 24 additional standard openings (name, UCI moves) -----------------------
# Hand-authored from well-known ECO theory; validated below.
ADDITIONAL = [
    ("nimzo-indian",        "d2d4 g8f6 c2c4 e7e6 b1c3 f8b4 g2g3 e8g8 f1g2"),
    ("queens-indian",       "d2d4 g8f6 g1f3 e7e6 g2g3 b7b6 f1g2 c8b7"),
    ("slav",                "d2d4 d7d5 c2c4 c7c6 g1f3 g8f6 e2e3 e7e6"),
    ("exchange-qgd",        "d2d4 d7d5 c2c4 e7e6 b1c3 g8f6 c4d5 e6d5"),
    ("tarrasch",            "d2d4 d7d5 c2c4 e7e6 b1c3 c7c5 g1f3 b8c6"),
    ("semi-slav",           "d2d4 d7d5 c2c4 c7c6 g1f3 g8f6 c1g5 e7e6"),
    ("ret",                 "g1f3 d7d5 g2g3 c7c5 f1g2 b8c6 e1g1 g8f6"),
    ("nimzo-larsen",        "b2b3 e7e5 c1b2 b8c6 e2e3 g8f6 f1b5 f8c5"),
    ("bird",                "f2f4 d7d5 g1f3 g8f6 e2e3 g7g6 f1e2 f8g7"),
    ("benko",               "d2d4 c7c5 d4d5 b7b5 c2c4 a7a6"),
    ("budapest",            "d2d4 g8f6 c2c4 e7e5 d4d5 c7c6 d5c6 d7c6"),
    ("modern",              "d2d4 g7g6 e2e4 f8g7 g1f3 d7d6 b1c3 e7e6"),
    ("alekhine-four-pawns", "e2e4 g8f6 e4e5 f6d5 d2d4 d7d6 c2c4 d5b6 f2f4"),
    ("two-knights",         "e2e4 e7e5 g1f3 b8c6 f1c4 g8f6 f3g5 d7d6"),
    ("sicilian-dragon",     "e2e4 c7c5 g1f3 d7d6 d2d4 c5d4 f3d4 g8f6 b1c3 g7g6"),
    ("sicilian-rossolimo",  "e2e4 c7c5 g1f3 b8c6 f1b5 e7e6 d2d4 c5d4 f3d4 g8f6 b1c3"),
    ("french-exchange",     "e2e4 e7e6 d2d4 d7d5 e4d5 d8d5 b1c3 d5a5"),
    ("caro-exchange",       "e2e4 c7c6 d2d4 d7d5 e4d5 c6d5 c2c4 g8f6 b1c3 b8c6"),
    ("ki-classical",        "d2d4 g8f6 c2c4 g7g6 b1c3 f8g7 e2e4 d7d6 g1f3 e8g8 f1e2 e7e5"),
    ("ragozin",             "d2d4 g8f6 c2c4 e7e6 b1c3 f8b4 g1f3 d7d5 c4d5 e6d5"),
    ("qga",                 "d2d4 d7d5 c2c4 d5c4 e2e3 e7e6 f1c4 g8f6"),
    ("ruy-exchange",        "e2e4 e7e5 g1f3 b8c6 f1b5 a7a6 b5c6 d7c6"),
    ("kings-gambit",        "e2e4 e7e5 f2f4 e5f4 g1f3 g8f6 b1c3"),
    ("grunfeld-exchange",   "d2d4 g8f6 c2c4 g7g6 b1c3 d7d5 c4d5 f6d5 e2e4 d5c3 b2c3"),
]


def load_base_book():
    """Import tests/match.py and return its BOOK list [(name, [uci...]), ...]."""
    spec = importlib.util.spec_from_file_location("gm_match", ROOT / "tests" / "match.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return [(name, seq) for name, seq in mod.BOOK]


def validate(name, uci_moves):
    """Push every move on a fresh board; return the final board. Raises on any
    illegal move or a game that ends before the opening is complete."""
    b = chess.Board()
    for u in uci_moves:
        mv = chess.Move.from_uci(u)
        if mv not in b.legal_moves:
            raise ValueError(f"{name}: illegal move {u} in {b.fen()}")
        b.push(mv)
        if b.is_game_over():
            raise ValueError(f"{name}: game over before opening finished ({b.fen()})")
    return b


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "tools" / "openings" / "suite_v1.pgn"))
    args = ap.parse_args()

    base = load_base_book()
    names = [n for n, _ in base]
    dupes = [n for n, _ in ADDITIONAL if n in names]
    if dupes:
        raise SystemExit(f"duplicate opening names vs match.py BOOK: {dupes}")

    openings = [(n, list(u)) for n, u in base] + [(n, u.split()) for n, u in ADDITIONAL]

    boards = {}
    for name, moves in openings:
        boards[name] = validate(name, moves)

    lines = []
    for name, moves in openings:
        b = boards[name]
        lines.append(f"[Event \"GM suite v1 {name}\"]")
        lines.append("[Site \"local\"]")
        lines.append("[Date \"????.??.??\"]")
        lines.append("[Round \"-\"]")
        lines.append("[White \"Unknown\"]")
        lines.append("[Black \"Unknown\"]")
        lines.append("[Result \"*\"]")
        lines.append("")
        # SAN movetext with move numbers, 2 moves per line
        san_board = chess.Board()
        sans = []
        for u in moves:
            sans.append(san_board.san(chess.Move.from_uci(u)))
            san_board.push(chess.Move.from_uci(u))
        mv_lines = []
        cur = ""
        for i, s in enumerate(sans):
            if i % 2 == 0:
                cur = f"{i // 2 + 1}. {s}"
            else:
                cur += f" {s}"
                mv_lines.append(cur)
                cur = ""
        if cur:
            mv_lines.append(cur + " *")
        elif mv_lines:
            mv_lines[-1] += " *"
        else:
            mv_lines.append("*")
        lines.extend(mv_lines)
        lines.append("")

    out = Path(args.out)
    out.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    data = out.read_bytes()
    sha = hashlib.sha256(data).hexdigest()

    firsts = {}
    plies = []
    for name, moves in openings:
        firsts[moves[0][:2]] = firsts.get(moves[0][:2], 0) + 1
        plies.append(len(moves))
    print(f"openings: {len(openings)} (base {len(base)} + additional {len(ADDITIONAL)})")
    print(f"first-move dist: {firsts}")
    print(f"plies: min={min(plies)} max={max(plies)} mean={sum(plies)/len(plies):.1f}")
    print(f"file: {out}")
    print(f"sha256: {sha}")


if __name__ == "__main__":
    sys.exit(main())
