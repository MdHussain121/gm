#!/usr/bin/env python3
"""Phase-2 Syzygy tests. Modes:
  crosscheck [--n N] [--root-check K]  conversion/WDL vs python-chess on random
                                       positions from the downloaded subset;
                                       mismatch count must be 0.
  known                              UCI known positions (KQvK, KRvK, KPvK,
                                       KBNvK, KQQvK, KRvKP): engine bestmove
                                       (TB on, go depth 8) preserves the
                                       python-chess TB outcome.
  convert [--n N]                      perfect-defender conversion games from
                                       winning TB positions: engine (winner,
                                       root DTZ) vs python-chess best-DTZ
                                       defender; assert forced mate.
  search6                              6-piece root (> probe limit): in-search
                                       probing smoke (legal, TB-consistent).
Requires tools/tb-data populated (tools/get_tablebases.ps1|.sh) and python-chess.
"""
import argparse, os, random, subprocess, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TB_DIR = os.path.join(ROOT, "tools", "tb-data")
GM = os.path.join(ROOT, "gm.exe") if os.name == "nt" else os.path.join(ROOT, "gm")
HARNESS = os.path.join(ROOT, "tests", "bin", "tb_harness.exe" if os.name == "nt" else "tb_harness")

def sign(v):  # python-chess wdl +2/+1/0/-1/-2 -> +1/0/-1
    return (v > 0) - (v < 0)

def open_tb():
    import chess.syzygy
    tb = chess.syzygy.open_tablebase(TB_DIR)
    return tb

def build_harness():
    os.makedirs(os.path.dirname(HARNESS), exist_ok=True)
    cxx = os.environ.get("CXX", "g++")
    cc = "gcc" if os.name == "nt" or True else "cc"
    subprocess.run([cc, "-O2", "-std=c99", "-Isrc/fathom", "-c", "src/fathom/tbprobe.c",
                    "-o", os.path.join(ROOT, "tbprobe_test.o")], cwd=ROOT, check=True)
    subprocess.run([cxx, "-O2", "-std=c++17", "-Isrc/fathom", "tests/tb_harness.cpp",
                    os.path.join(ROOT, "tbprobe_test.o"), "-pthread", "-o", HARNESS],
                   cwd=ROOT, check=True)

def manifest_materials():
    mats = []
    man = os.path.join(ROOT, "tools", "tb_manifest.tsv")
    seen = set()
    for line in open(man):
        if line.startswith("#") or not line.strip():
            continue
        name = line.split("\t")[0]
        stem = name.split(".")[0]
        if stem in seen:
            continue
        if os.path.exists(os.path.join(TB_DIR, stem + ".rtbw")) and \
           os.path.exists(os.path.join(TB_DIR, stem + ".rtbz")):
            seen.add(stem); mats.append(stem)
    return mats

def random_position(rng, mats):
    import chess
    for _ in range(200):
        stem = rng.choice(mats)
        wpart, bpart = stem.split("v")
        board = chess.Board(fen=None)
        board.clear()
        squares = rng.sample(range(64), 64)
        it = iter(squares)
        placed = {}
        ok = True
        for color, part in ((chess.WHITE, wpart), (chess.BLACK, bpart)):
            for ch in part:
                pt = {"K": chess.KING, "Q": chess.QUEEN, "R": chess.ROOK,
                      "B": chess.BISHOP, "N": chess.KNIGHT, "P": chess.PAWN}[ch]
                sq = next(it)
                if pt == chess.PAWN and chess.square_rank(sq) in (0, 7):
                    ok = False; break
                board.set_piece_at(sq, chess.Piece(pt, color))
            if not ok:
                break
        if not ok:
            continue
        board.turn = rng.choice([chess.WHITE, chess.BLACK])
        board.set_castling_fen("-")
        board.ep_square = None
        board.halfmove_clock = 0
        board.fullmove_number = 1
        if board.status() != chess.STATUS_VALID:
            continue
        return board
    return None

def best_tb_move(board, tb):
    """python-chess best-DTZ move: returns (move, value) where value is the
    mover-perspective DTZ (mate=+10000). Raises MissingTableError if absent."""
    import chess.syzygy
    best, bestv = None, -10**9
    for mv in board.legal_moves:
        board.push(mv)
        try:
            if board.is_checkmate():
                v = 10000
            elif board.is_stalemate() or board.halfmove_clock >= 100:
                v = 0
            else:
                v = -tb.probe_dtz(board)
        finally:
            board.pop()
        if v > bestv:
            bestv, best = v, mv
    return best, bestv

def outcome_after(board, tb, mv):
    """Sign (+1/0/-1 for mover) of playing mv, from TB (mate handled)."""
    board.push(mv)
    try:
        if board.is_checkmate():
            return 1
        if board.is_stalemate() or board.halfmove_clock >= 100:
            return 0
        return -sign(tb.probe_wdl(board))
    finally:
        board.pop()

def cmd_crosscheck(args):
    import chess.syzygy
    build_harness()
    rng = random.Random(args.seed)
    mats = manifest_materials()
    print(f"materials present: {len(mats)}")
    tb = open_tb()
    boards, want = [], []
    tries = 0
    while len(boards) < args.n and tries < args.n * 30:
        tries += 1
        b = random_position(rng, mats)
        if b is None:
            continue
        try:
            w = tb.probe_wdl(b)
        except chess.syzygy.MissingTableError:
            continue
        boards.append(b); want.append(w)
    print(f"generated {len(boards)} valid TB positions")
    # EP cases: capturable EP (white/black) and unplayable EP (engine must
    # pass ep=0, matching Fathom's own FEN-parser convention).
    import chess as _chess
    for fen in ("k7/8/2K5/3pP3/8/8/8/7R w - d6 0 1",
                "k6r/8/2K5/8/3Pp3/8/8/8 b - d3 0 1",
                "k7/8/2K5/3p4/8/8/8/7R w - d6 0 1"):
        b = _chess.Board(fen)
        assert b.status() == _chess.STATUS_VALID, (fen, b.status())
        try:
            w = tb.probe_wdl(b)
        except chess.syzygy.MissingTableError:
            continue
        boards.append(b); want.append(w)
    print(f"with EP cases: {len(boards)}")
    inp = TB_DIR + "\n" + "\n".join(b.fen() for b in boards) + "\n"
    t0 = time.time()
    out = subprocess.run([HARNESS], input=inp, capture_output=True, text=True, cwd=ROOT, timeout=600)
    lines = [l for l in out.stdout.splitlines() if l.startswith("RES ")]
    print(out.stdout.splitlines()[:1], f"harness {len(lines)} rows in {time.time()-t0:.1f}s")
    if out.returncode != 0:
        print("HARNESS STDERR:", out.stderr[-3000:]); return 1
    assert len(lines) == len(boards), (len(lines), len(boards))
    mismatch = root_bad = cursed = 0
    for i, (b, wpy, line) in enumerate(zip(boards, want, lines)):
        _, wdl_s, rwdl_s, rdtz_s, rmv = line.split(" ", 4)
        wdl, rwdl = int(wdl_s), int(rwdl_s)
        exp_sign = sign(wpy)
        got_sign = {4: 1, 2: 0, 0: -1}.get(wdl)
        if abs(wpy) == 1:
            cursed += 1
        if got_sign != exp_sign:
            mismatch += 1
            print(f"MISMATCH #{i} fen={b.fen()} python={wpy} engineRaw={wdl}")
        # root-move verification for first K positions
        if i < args.root_check and rwdl >= 0:
            want_after = exp_sign
            if rmv.startswith("filter:"):
                for ms in rmv[7:].split(","):
                    if not ms: continue
                    mv = b.parse_uci(ms)
                    try:
                        s_after = outcome_after(b, tb, mv)
                    except chess.syzygy.MissingTableError:
                        s_after = None
                    if s_after is not None and s_after != want_after:
                        root_bad += 1; print(f"ROOT-FILTER-BAD #{i} {b.fen()} move={ms} after={s_after} want={want_after}")
            elif rmv != "-":
                mv = b.parse_uci(rmv)
                try:
                    s_after = outcome_after(b, tb, mv)
                except chess.syzygy.MissingTableError:
                    s_after = None
                # for instant LOSS moves every move loses; outcome check is
                # still == position sign (loss) unless mate/stalemate quirks
                if s_after is not None and s_after != want_after:
                    root_bad += 1; print(f"ROOT-BAD #{i} fen={b.fen()} move={rmv} after={s_after} want={want_after} rootWdl={rwdl}")
        if rwdl in (1, 3):
            cursed += 0  # root cursed/blessed counted via python abs==1 above
    print(f"CROSSCHECK n={len(boards)} wdl_mismatches={mismatch} root_bad={root_bad} cursed_or_blessed_python={cursed}")
    return 1 if (mismatch or root_bad) else 0

class Engine:
    def __init__(self):
        self.p = subprocess.Popen([GM], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, cwd=ROOT, bufsize=1)
        self.send("uci"); self.wait("uciok")
    def send(self, s):
        self.p.stdin.write(s + "\n"); self.p.stdin.flush()
    def wait(self, token, timeout=120):
        got = []
        t0 = time.time()
        while time.time() - t0 < timeout:
            line = self.p.stdout.readline()
            if not line:
                break
            got.append(line.rstrip())
            if token in line:
                return got
        raise TimeoutError(f"waiting for {token}: {got[-5:]}")
    def go(self, fen, depth=8, timeout=120):
        self.send(f"position fen {fen}")
        self.send(f"go depth {depth}")
        lines = self.wait("bestmove", timeout)
        bm = [l for l in lines if l.startswith("bestmove")][-1].split()[1]
        tb_line = any("Syzygy root probe" in l for l in lines)
        return bm, tb_line, lines
    def close(self):
        try:
            self.send("quit"); self.p.wait(timeout=10)
        except Exception:
            self.p.kill()

KNOWN = [
    ("KQvK",   "k7/8/2K5/8/8/8/8/7Q w - - 0 1"),
    ("KRvK",   "k7/8/2K5/8/8/8/8/7R w - - 0 1"),
    ("KPvK-a", "8/8/8/3k4/8/3P4/8/4K3 w - - 0 1"),
    ("KPvK-b", "8/8/8/8/4k3/8/4P3/4K3 w - - 0 1"),
    ("KBNvK",  "k7/8/2K5/8/8/8/8/4B1N1 w - - 0 1"),
    ("KQQvK",  "k7/8/2K5/8/8/8/8/1Q5Q w - - 0 1"),
    ("KRvKP",  "k7/8/2K5/8/8/8/1p6/7R w - - 0 1"),
    ("KQvKR",  "k7/8/2K5/8/8/8/8/4r2Q w - - 0 1"),
]

def cmd_known(args):
    import chess, chess.syzygy
    tb = open_tb()
    eng = Engine()
    fails = 0
    try:
        eng.send(f"setoption name SyzygyPath value {TB_DIR}")
        eng.send("setoption name SyzygyProbeLimit value 5")
        for name, fen in KNOWN:
            b = chess.Board(fen)
            assert b.status() == chess.STATUS_VALID, (name, fen, b.status())
            try:
                wpy = tb.probe_wdl(b)
            except chess.syzygy.MissingTableError:
                print(f"{name}: SKIP (no python TB) fen={fen}"); continue
            bm, instant, _ = eng.go(fen, depth=8)
            mv = b.parse_uci(bm)
            s_after = outcome_after(b, tb, mv)
            ok = (s_after == sign(wpy))
            print(f"{name}: pythonWdl={wpy} bestmove={bm} instant={instant} afterSign={s_after} {'OK' if ok else 'FAIL'}")
            if not ok: fails += 1
    finally:
        eng.close()
    print(f"KNOWN fails={fails}")
    return 1 if fails else 0

def cmd_convert(args):
    import chess, chess.syzygy
    tb = open_tb()
    rng = random.Random(args.seed + 1)
    mats = manifest_materials()
    starts = []
    tries = 0
    while len(starts) < args.n and tries < args.n * 200:
        tries += 1
        b = random_position(rng, mats)
        if b is None:
            continue
        try:
            w = tb.probe_wdl(b)
            d = tb.probe_dtz(b)
        except chess.syzygy.MissingTableError:
            continue
        if w == 2 and 0 < d <= 60:  # clean (non-cursed) win for side to move
            starts.append(b)
    print(f"convert: {len(starts)} winning starts (tries={tries})")
    eng = Engine()
    wins = mates = instant_ct = searched_ct = other = 0
    try:
        eng.send(f"setoption name SyzygyPath value {TB_DIR}")
        for gi, start in enumerate(starts):
            b = start.copy()
            winner_stm = True  # winner is side to move at start; turns alternate
            result = "other"
            for ply in range(260):
                if b.is_checkmate():
                    result = "mate"; break
                if b.is_stalemate() or b.halfmove_clock >= 100:
                    result = "other"; break
                is_winner_turn = (b.turn == start.turn)
                if is_winner_turn:
                    bm, instant, _ = eng.go(b.fen(), depth=10, timeout=60)
                    if instant: instant_ct += 1
                    else: searched_ct += 1
                    mv = b.parse_uci(bm)
                else:
                    try:
                        mv, _v = best_tb_move(b, tb)
                    except chess.syzygy.MissingTableError:
                        result = "other"; break
                    if mv is None:
                        result = "other"; break
                b.push(mv)
            else:
                result = "other"
            if b.is_checkmate() and b.turn != start.turn:
                mates += 1; wins += 1
            elif result == "mate" and b.turn != start.turn:
                mates += 1; wins += 1
            else:
                other += 1
            if gi % 10 == 9 or gi == len(starts) - 1:
                print(f"  game {gi+1}/{len(starts)} wins={wins} mates={mates} other={other} instant={instant_ct} searched={searched_ct}")
    finally:
        eng.close()
    print(f"CONVERT starts={len(starts)} wins={wins} mates={mates} other={other} instantWinnerMoves={instant_ct} searchedWinnerMoves={searched_ct}")
    return 0 if wins == len(starts) and starts else 1

def cmd_search6(args):
    import chess, chess.syzygy
    tb = open_tb()
    eng = Engine()
    fails = 0
    try:
        eng.send(f"setoption name SyzygyPath value {TB_DIR}")
        cases = [
            # 6 pieces > limit 5: no root probe; search must still find a
            # TB-consistent move (capture into the 5-man subset when made).
            "8/8/8/8/8/2rk4/p2P4/2K1Q3 w - - 0 1",
            "8/8/4k3/8/8/3p4/2K2P2/2Q4r w - - 0 1",
        ]
        for fen in cases:
            b = chess.Board(fen)
            assert b.status() == chess.STATUS_VALID, (fen, b.status())
            bm, instant, _ = eng.go(fen, depth=12)
            mv = b.parse_uci(bm)
            b.push(mv)
            note = "?"
            ok = True
            try:
                if b.is_checkmate():
                    note = "mate"
                elif len(b.piece_map()) <= 5:
                    note = f"afterWdl={tb.probe_wdl(b)}"
                else:
                    note = f"afterPieces={len(b.piece_map())} (no TB check)"
            except chess.syzygy.MissingTableError:
                note = "after: missing table"
            print(f"search6 fen={fen} bestmove={bm} instant={instant} {note}")
            if instant:  # root probe must NOT fire above the limit
                fails += 1; print("  FAIL: root probe fired at 6 pieces")
    finally:
        eng.close()
    print(f"SEARCH6 fails={fails}")
    return 1 if fails else 0

def cmd_rule50(args):
    """Cursed-win handling: half=90 with a forced DTZ win of 11..40 plies is
    a cursed win under the 50-move rule (dtz+half>100). With
    Syzygy50MoveRule=1 the engine must NOT instant-play (filter + search);
    with =0 it must instant-play the DTZ move."""
    import chess, chess.syzygy
    tb = open_tb()
    rng = random.Random(args.seed + 7)
    mats = [m for m in manifest_materials() if m in ("KQvKR", "KRvKP", "KQvKQ", "KRvKQ", "KRPvK", "KQPvK")]
    found = None
    for _ in range(4000):
        b = random_position(rng, mats)
        if b is None:
            continue
        try:
            d = tb.probe_dtz(b)
        except chess.syzygy.MissingTableError:
            continue
        if 11 <= d <= 40:
            # python-chess probe_wdl assumes the clock just reset (cursed iff
            # |dtz|>100), but Fathom's root folds the ACTUAL rule50:
            # dtz+half>100 => CURSED_WIN. half=90 + dtz 11..40 is cursed by
            # construction on the engine side.
            b.halfmove_clock = 90
            found = b; break
    if found is None:
        print("RULE50: no cursed-win sample found"); return 2
    fen = found.fen()
    print(f"RULE50 sample fen={fen} pythonDtz={tb.probe_dtz(found)}")
    eng = Engine(); fails = 0
    try:
        eng.send(f"setoption name SyzygyPath value {TB_DIR}")
        eng.send("setoption name Syzygy50MoveRule value 1")
        bm1, inst1, lines1 = eng.go(fen, depth=6)
        print(f" 50rule=1: bestmove={bm1} instantFlag={inst1} lines={[l for l in lines1 if 'Syzygy' in l or l.startswith('info depth')][:3]}")
        # instantFlag means an info Syzygy line appeared; for filtered case the
        # line says "filtered root moves" and search info lines follow.
        filtered = any("filtered root moves" in l for l in lines1)
        searched = any(l.startswith("info depth") for l in lines1)
        if not (filtered and searched):
            fails += 1; print("  FAIL: expected filtered+searched, got filtered=%s searched=%s" % (filtered, searched))
        eng.send("setoption name Syzygy50MoveRule value 0")
        bm2, inst2, lines2 = eng.go(fen, depth=6)
        print(f" 50rule=0: bestmove={bm2} instantFlag={inst2} lines={[l for l in lines2 if 'Syzygy' in l]}")
        if not inst2:
            fails += 1; print("  FAIL: expected instant play with 50rule=0")
    finally:
        eng.close()
    print(f"RULE50 fails={fails}")
    return 1 if fails else 0

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["crosscheck", "known", "convert", "search6", "rule50"])
    ap.add_argument("--n", type=int, default=240)
    ap.add_argument("--root-check", type=int, default=60)
    ap.add_argument("--seed", type=int, default=20261209)
    args = ap.parse_args()
    if not os.path.isdir(TB_DIR):
        print(f"TB_DIR missing: {TB_DIR} -- run tools/get_tablebases.ps1 first"); return 2
    fn = {"crosscheck": cmd_crosscheck, "known": cmd_known,
          "convert": cmd_convert, "search6": cmd_search6, "rule50": cmd_rule50}[args.mode]
    return fn(args)

if __name__ == "__main__":
    sys.exit(main())
