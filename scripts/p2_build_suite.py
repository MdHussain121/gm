#!/usr/bin/env python3
"""P2 strength-proxy suite sampler.

Deterministically samples positions from archived match PGNs:
  - skip the first 10 plies of each game (board.ply() < 10)
  - skip positions where the side to move is in check
  - skip terminal positions (no legal move: mate/stalemate)
  - dedupe by full FEN
  - stratify by material count (both sides, pawn=1 N/B=3 R=5 Q=9);
    buckets are round-robined so any prefix of the output is stratified
Seed is fixed (see --seed, default 20261210) and printed to stdout.

Output: positions.fen with a `# src=...` comment line before each FEN.
"""
import argparse
import glob
import json
import os
import random
import sys
from collections import Counter, defaultdict

import chess
import chess.pgn

VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9}


def material(board):
    return sum(VALUES[piece.piece_type] for piece in board.piece_map().values()
               if piece.piece_type in VALUES)


def bucket_of(mat):
    if mat >= 60:
        return "mat60+"
    if mat >= 45:
        return "mat45-59"
    if mat >= 30:
        return "mat30-44"
    if mat >= 15:
        return "mat15-29"
    return "mat0-14"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pgn-glob", default="tests/results/matches/*/games.pgn")
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=20261210)
    ap.add_argument("--target", type=int, default=2000)
    ap.add_argument("--min-ply", type=int, default=10)
    args = ap.parse_args()

    files = sorted(glob.glob(args.pgn_glob))
    if not files:
        print(f"no PGNs matched {args.pgn_glob}", file=sys.stderr)
        return 2

    seen = set()
    by_bucket = defaultdict(list)
    stats = Counter()
    for path in files:
        match = os.path.basename(os.path.dirname(path))
        with open(path, errors="replace") as fh:
            idx = -1
            while True:
                game = chess.pgn.read_game(fh)
                if game is None:
                    break
                idx += 1
                stats["games"] += 1
                white = game.headers.get("White", "?")
                black = game.headers.get("Black", "?")
                gid = f"{match}/g{idx:04d}"
                board = game.board()
                for ply, mv in enumerate(game.mainline_moves()):
                    board.push(mv)
                    stats["ply_positions"] += 1
                    if board.ply() < args.min_ply:
                        stats["skip_ply_lt10"] += 1
                        continue
                    if board.is_game_over():
                        stats["skip_terminal"] += 1
                        continue
                    if board.is_check():
                        stats["skip_in_check"] += 1
                        continue
                    fen = board.fen()
                    if fen in seen:
                        stats["skip_dup_fen"] += 1
                        continue
                    seen.add(fen)
                    mat = material(board)
                    by_bucket[bucket_of(mat)].append({
                        "fen": fen,
                        "src": gid,
                        "white": white, "black": black,
                        "ply": board.ply(), "material": mat,
                        "bucket": bucket_of(mat),
                    })
                    stats["kept_candidates"] += 1

    # Shuffle each bucket with a per-bucket derived RNG (fully deterministic),
    # then round-robin across buckets so any prefix stays stratified.
    order = ["mat60+", "mat45-59", "mat30-44", "mat15-29", "mat0-14"]
    for b in order:
        random.Random(args.seed * 1000 + order.index(b)).shuffle(by_bucket.get(b, []))
    pool = []
    i = 0
    while len(pool) < args.target:
        progressed = False
        for b in order:
            lst = by_bucket.get(b, [])
            if i < len(lst):
                pool.append(lst[i])
                progressed = True
                if len(pool) >= args.target:
                    break
        i += 1
        if not progressed:
            break

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w") as fh:
        fh.write(f"# P2 proxy suite seed={args.seed} target={args.target} "
                 f"generated_from={args.pgn_glob}\n")
        for r in pool:
            fh.write(f"# src={r['src']} ply={r['ply']} material={r['material']} "
                     f"bucket={r['bucket']} white={r['white']!r} black={r['black']!r}\n")
            fh.write(r["fen"] + "\n")

    print(json.dumps({
        "seed": args.seed, "target": args.target, "selected": len(pool),
        "stats": dict(stats),
        "bucket_candidates": {b: len(v) for b, v in sorted(by_bucket.items())},
        "bucket_selected": dict(Counter(r["bucket"] for r in pool)),
        "pgn_files": len(files),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
