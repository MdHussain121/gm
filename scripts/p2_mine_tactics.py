#!/usr/bin/env python3
"""Mine tactics-candidate positions (mate-in-<=5 hunting) from the PGN archive.

Candidate enrichment (deterministic, seed fixed):
  A: positions within 20 plies before a checkmate-final game (same filters
     as the main suite: ply>=10, side to move not in check, non-terminal)
  B: absolute material difference >= 6 at ply >= 40
  C: absolute material difference >= 4, total material <= 24, ply >= 55
Output order is A then B then C (each shuffled with the seed), deduped by
FEN and excluding FENs already in the main suite, so a prefix of the file
is the highest-yield pool. Labelling itself is done by p2_label.py at
depth 18; a position joins tactics.fen iff its label has 1 <= mate_in <= 5.
"""
import argparse
import glob
import os
import random

import chess
import chess.pgn

VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9}


def mats(board):
    w = sum(VALUES[p.piece_type] for p in board.piece_map().values()
            if p.color == chess.WHITE and p.piece_type in VALUES)
    b = sum(VALUES[p.piece_type] for p in board.piece_map().values()
            if p.color == chess.BLACK and p.piece_type in VALUES)
    return w, b


def load_main_fens(path):
    out = set()
    for line in open(path):
        line = line.strip()
        if line and not line.startswith("#"):
            out.add(line)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pgn-glob", default="tests/results/matches/*/games.pgn")
    ap.add_argument("--main-suite", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=20261210)
    ap.add_argument("--cap", type=int, default=6000)
    args = ap.parse_args()

    main_fens = load_main_fens(args.main_suite)
    pools = {"A": [], "B": [], "C": []}
    seen = set(main_fens)
    for path in sorted(glob.glob(args.pgn_glob)):
        match = os.path.basename(os.path.dirname(path))
        with open(path, errors="replace") as fh:
            idx = -1
            while True:
                game = chess.pgn.read_game(fh)
                if game is None:
                    break
                idx += 1
                moves = list(game.mainline_moves())
                board = game.board()
                # final-checkmate? walk once to know the final ply
                tmp = game.board()
                for mv in moves:
                    tmp.push(mv)
                final_ply = tmp.ply() if tmp.is_checkmate() else None
                b = game.board()
                for mv in moves:
                    b.push(mv)
                    if b.ply() < 10 or b.is_game_over() or b.is_check():
                        continue
                    w, bl = mats(b)
                    diff = abs(w - bl)
                    cat = None
                    if final_ply is not None and b.ply() >= final_ply - 20:
                        cat = "A"
                    elif diff >= 6 and b.ply() >= 40:
                        cat = "B"
                    elif diff >= 4 and (w + bl) <= 24 and b.ply() >= 55:
                        cat = "C"
                    if cat is None:
                        continue
                    fen = b.fen()
                    if fen in seen:
                        continue
                    seen.add(fen)
                    pools[cat].append({
                        "fen": fen,
                        "src": f"{match}/g{idx:04d}",
                        "ply": b.ply(), "matdiff": diff, "cat": cat,
                    })
    out = []
    for cat in "ABC":
        lst = pools[cat]
        random.Random(args.seed + ord(cat)).shuffle(lst)
        out.extend(lst)
        print(cat, len(lst))
    out = out[:args.cap]
    with open(args.out, "w") as fh:
        fh.write(f"# P2 tactics candidates seed={args.seed}\n")
        for r in out:
            fh.write(f"# src={r['src']} ply={r['ply']} matdiff={r['matdiff']} pool={r['cat']}\n")
            fh.write(r["fen"] + "\n")
    print("written", len(out), "to", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
