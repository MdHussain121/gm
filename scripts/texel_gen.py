#!/usr/bin/env python3
"""
texel_gen.py -- Phase-4 Texel dataset generator helper.

Converts a tests/match.py output directory into texel_dump input:
    game_id <TAB> result_wdl <TAB> fen
(result_wdl in {-1,0,1} from White's perspective; game_id is stable and
unique per game, which is what texel_train.py splits on -- positions of
one game never cross the train/val boundary.)

Inputs (one of):
  * <dir>/games.jsonl and/or <dir>/games.pgn  (match.py outputs; .jsonl is
    preferred when both exist because it carries opening_moves+moves)
  * --pgn FILE (explicit PGN, overrides --dir)
  * --synthetic-games N : random playouts with python-chess (startpos,
    random legal moves, optional book prefix from match.py's BOOK is NOT
    imported -- playouts are uniform-random after --synthetic-book-plies
    random plies are simply the playout itself). Labels come from the
    playout outcome (mate/stalemate/material-cap draw at --max-plies).
    This is a smoke-test fallback only; real datasets must be self-play
    games (README_MATCHES.md: movetime >= 100ms, 4k-12k games).

Sampling per game: positions after ply >= --min-ply (default 10), every
--stride-th ply (default 1), at most --max-per-game (default 0 = all).
--limit-games caps input games (handy for smoke sets).

Affinity: best-effort E-core pin (mask 65280) on Windows, like spsa.py.

Examples:
  python scripts/texel_gen.py --dir tests/results/matches/b1_see \
      --out tuning/texel/in.tsv --min-ply 10 --stride 4 --max-per-game 20
  python scripts/texel_gen.py --synthetic-games 12 --out tuning/texel/synth.tsv
"""
import argparse
import ctypes
import json
import random
import sys
from pathlib import Path

import chess
import chess.pgn

RESULT_WDL = {"1-0": 1, "0-1": -1, "1/2-1/2": 0}
BAD_REASON_PREFIXES = ("crash:", "crash_timeout:", "illegal_bestmove:", "flag:")


def set_affinity(mask=65280):
    if not mask or sys.platform != "win32":
        return
    try:
        k = ctypes.windll.kernel32
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        k.SetProcessAffinityMask.restype = ctypes.c_int
        print(f"[texel_gen] ProcessorAffinity mask={mask} ok={bool(k.SetProcessAffinityMask(k.GetCurrentProcess(), int(mask)))}", flush=True)
    except Exception as e:
        print(f"[texel_gen] WARNING affinity not set: {e}", flush=True)


def sample_positions(board_factory_moves, min_ply, stride, max_per_game, quiet_only=True):
    """board_factory_moves: list of UCI moves from startpos (opening+moves).
    Returns list of FENs sampled after ply>=min_ply, every stride-th ply.
    When quiet_only is True, skips positions in check or reached by a
    capture/promotion move."""
    board = chess.Board()
    fens = []
    for ply, uci in enumerate(board_factory_moves, start=1):
        mv = chess.Move.from_uci(uci)
        if mv not in board.legal_moves:
            break
        is_capture = board.is_capture(mv)
        is_promo = mv.promotion is not None
        board.push(mv)
        if ply >= min_ply and (ply - min_ply) % stride == 0:
            if quiet_only and (is_capture or is_promo or board.is_check()):
                continue
            fens.append(board.fen())
            if max_per_game and len(fens) >= max_per_game:
                break
    return fens


def games_from_jsonl(path, include_bad_reasons=False):
    games = []
    skipped_bad = 0
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            reason = str(r.get("reason") or "")
            if not include_bad_reasons and reason.startswith(BAD_REASON_PREFIXES):
                skipped_bad += 1
                continue
            moves = list(r.get("opening_moves", [])) + list(r.get("moves", []))
            games.append((moves, r.get("result", "*")))
    if skipped_bad:
        print(f"[texel_gen] skipped {skipped_bad} crash/timeout/illegal/flag game(s)", flush=True)
    return games


def games_from_pgn(path, include_bad_reasons=False):
    games = []
    skipped_bad = 0
    with open(path) as f:
        while True:
            game = chess.pgn.read_game(f)
            if game is None:
                break
            reason = str(game.headers.get("Reason") or "")
            term = str(game.headers.get("Termination") or "").lower()
            if not include_bad_reasons and (
                reason.startswith(BAD_REASON_PREFIXES)
                or any(k in term for k in ("time forfeit", "crash", "illegal", "disconnect", "abandoned"))
            ):
                skipped_bad += 1
                continue
            moves = []
            for mv in game.mainline_moves():
                moves.append(mv.uci())
            games.append((moves, game.headers.get("Result", "*")))
    if skipped_bad:
        print(f"[texel_gen] skipped {skipped_bad} crash/timeout/illegal/flag game(s)", flush=True)
    return games


def synthetic_games(n, seed, max_plies):
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        board = chess.Board()
        moves = []
        while True:
            if board.is_checkmate():
                result = "0-1" if board.turn == chess.WHITE else "1-0"; break
            if board.is_stalemate() or board.is_insufficient_material() or board.can_claim_threefold_repetition() or board.halfmove_clock >= 100:
                result = "1/2-1/2"; break
            if board.ply() >= max_plies:
                result = "1/2-1/2"; break
            legal = list(board.legal_moves)
            if not legal:
                result = "1/2-1/2"; break
            mv = rng.choice(legal)
            moves.append(mv.uci()); board.push(mv)
        out.append((moves, result))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="match.py output dir -> texel_dump TSV")
    ap.add_argument("--dir", default=None, help="match.py output dir containing games.jsonl/games.pgn")
    ap.add_argument("--pgn", default=None, help="explicit PGN file")
    ap.add_argument("--jsonl", default=None, help="explicit games.jsonl file")
    ap.add_argument("--synthetic-games", type=int, default=0, help="random playouts instead of files (smoke fallback)")
    ap.add_argument("--synthetic-seed", type=int, default=7)
    ap.add_argument("--out", required=True, help="output TSV path")
    ap.add_argument("--min-ply", type=int, default=10)
    ap.add_argument("--stride", type=int, default=1)
    ap.add_argument("--max-per-game", type=int, default=0, help="0 = unlimited")
    ap.add_argument("--limit-games", type=int, default=0, help="0 = all games")
    ap.add_argument("--max-plies", type=int, default=300, help="synthetic playout cap only")
    ap.add_argument("--game-prefix", default=None, help="default: input dir stem, or 'synth'")
    ap.add_argument("--include-nonquiet", action="store_true", help="keep positions in check or after capture/promotion")
    ap.add_argument("--include-timeouts", action="store_true", help="keep crash/timeout/illegal/flag games")
    ap.add_argument("--no-dedup", action="store_true", help="disable global FEN deduplication")
    args = ap.parse_args(argv)
    set_affinity()

    games = None
    prefix = args.game_prefix
    if args.synthetic_games:
        games = synthetic_games(args.synthetic_games, args.synthetic_seed, args.max_plies)
        prefix = prefix or "synth"
        source = f"synthetic random playouts n={args.synthetic_games} seed={args.synthetic_seed}"
    elif args.jsonl:
        games = games_from_jsonl(args.jsonl, include_bad_reasons=args.include_timeouts); source = args.jsonl
        prefix = prefix or Path(args.jsonl).parent.name or "games"
    elif args.pgn:
        games = games_from_pgn(args.pgn, include_bad_reasons=args.include_timeouts); source = args.pgn
        prefix = prefix or Path(args.pgn).parent.name or "games"
    elif args.dir:
        d = Path(args.dir)
        if (d / "games.jsonl").exists():
            games = games_from_jsonl(d / "games.jsonl", include_bad_reasons=args.include_timeouts); source = str(d / "games.jsonl")
        elif (d / "games.pgn").exists():
            games = games_from_pgn(d / "games.pgn", include_bad_reasons=args.include_timeouts); source = str(d / "games.pgn")
        else:
            print(f"[texel_gen] ERROR: no games.jsonl/games.pgn in {d}", file=sys.stderr); return 2
        prefix = prefix or d.name
    else:
        print("[texel_gen] ERROR: give --dir, --pgn/--jsonl, or --synthetic-games", file=sys.stderr); return 2

    if args.limit_games:
        games = games[: args.limit_games]

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    npos = 0
    skipped_unknown = 0
    skipped_dup = 0
    seen_fens = set()
    quiet_only = not args.include_nonquiet
    with open(out_path, "w", newline="\n") as f:
        for gi, (moves, result) in enumerate(games):
            if result not in RESULT_WDL:
                skipped_unknown += 1
                continue
            wdl = RESULT_WDL[result]
            gid = f"{prefix}#{gi}"
            for fen in sample_positions(moves, args.min_ply, args.stride, args.max_per_game, quiet_only=quiet_only):
                if not args.no_dedup:
                    epd = " ".join(fen.split()[:4])
                    if epd in seen_fens:
                        skipped_dup += 1
                        continue
                    seen_fens.add(epd)
                f.write(f"{gid}\t{wdl}\t{fen}\n")
                npos += 1
    print(f"[texel_gen] source={source} games={len(games)} positions={npos} "
          f"skipped_unknown_result={skipped_unknown} skipped_dups={skipped_dup} -> {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
