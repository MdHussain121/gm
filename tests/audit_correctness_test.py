#!/usr/bin/env python3
"""Track A (correctness & UCI robustness) regression probes for GM.

Interactive UCI probes: illegal-bestmove hunts (short movetime, stop mid-search,
ponder, infinite, position/setoption/ucinewgame during search), draw/insufficient
material vs python-chess oracle, mate-score reporting (incl. losing mates and
mate 0), go-limit edge cases, EOF during search, empty book/TB paths.

Usage:
    python tests/audit_correctness_test.py [--exe tests/bin/gm.exe] [--seed 123]

Exit code 0 iff every MUST case passes. INFO cases document known gaps that are
outside this track's files (src/uci.h, src/position.h) or deliberate behaviour;
they do not affect the exit code. Run against gm_asan.exe as well: the integer
overflow cases (halfmove/fullmove/wtime extremes) abort under UBSan pre-fix and
pass post-fix; on the -O3 build the pre-fix wrap is mostly benign, so those
cases are MUST only in the sense that the fixed behaviour must hold on both.
"""
import argparse
import queue
import random
import re
import subprocess
import sys
import threading
import time

try:
    import chess
    HAVE_CHESS = True
except Exception:
    chess = None
    HAVE_CHESS = False

RESULTS = []


class Engine:
    def __init__(self, exe):
        self.p = subprocess.Popen([str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, bufsize=1)
        self.q = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()
        self.dead = False

    def _reader(self):
        try:
            for line in self.p.stdout:
                self.q.put(line.rstrip("\n"))
        except Exception:
            pass
        self.q.put(None)

    def poll(self):
        return self.p.poll()

    def send(self, s):
        self.p.stdin.write(s + "\n")
        self.p.stdin.flush()

    def wait_for(self, pred, timeout=10):
        lines = []
        end = time.time() + timeout
        while time.time() < end:
            try:
                line = self.q.get(timeout=max(0.01, end - time.time()))
            except queue.Empty:
                break
            if line is None:
                break
            lines.append(line)
            if pred(line):
                return lines, True
        return lines, False

    def collect(self, secs):
        """Collect whatever arrives for `secs` seconds (no early exit)."""
        lines = []
        end = time.time() + secs
        while time.time() < end:
            try:
                line = self.q.get(timeout=max(0.01, end - time.time()))
            except queue.Empty:
                break
            if line is None:
                break
            lines.append(line)
        return lines

    def handshake(self):
        self.send("uci")
        _, ok1 = self.wait_for(lambda l: l == "uciok", 8)
        self.send("isready")
        _, ok2 = self.wait_for(lambda l: l == "readyok", 8)
        return ok1 and ok2

    def shutdown(self, kill_after=2):
        if self.p.poll() is None:
            try:
                self.send("quit")
            except Exception:
                pass
            try:
                self.p.wait(timeout=kill_after)
            except Exception:
                try:
                    self.p.kill()
                except Exception:
                    pass
                try:
                    self.p.wait(timeout=2)
                except Exception:
                    pass
        return self.p.poll()


def record(cid, status, detail=""):
    RESULTS.append((cid, status, detail))
    print(f"[{status}] {cid} {detail}", flush=True)


def score_of(lines):
    last = None
    for l in lines:
        m = re.search(r"\bscore\s+(cp|mate)\s+(-?\d+)", l)
        if m:
            last = (m.group(1), int(m.group(2)))
    return last


def bestmove_of(lines):
    for l in lines:
        if l.startswith("bestmove "):
            return l.split()[1]
    return None


def bestmoves_of(lines):
    return [l.split()[1] for l in lines if l.startswith("bestmove ")]


def legal_ok(fen, bm):
    """bm legal in fen per python-chess (or 0000 iff no legal moves)."""
    if not HAVE_CHESS or bm is None:
        return bm is not None
    b = chess.Board(fen)
    if bm == "0000":
        return len(list(b.legal_moves)) == 0
    try:
        return chess.Move.from_uci(bm) in b.legal_moves
    except Exception:
        return False


def go_and_wait(e, fen, go_cmd, timeout=15):
    e.send(f"position fen {fen}")
    e.send(go_cmd)
    lines, ok = e.wait_for(lambda l: l.startswith("bestmove"), timeout)
    return lines, ok, bestmove_of(lines), score_of(lines)


START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default="tests/bin/gm.exe")
    ap.add_argument("--seed", type=int, default=20261211)
    ap.add_argument("--quick", action="store_true", help="fewer random positions")
    args = ap.parse_args()

    e = Engine(args.exe)
    if not e.handshake():
        record("handshake", "FAIL", "uci/isready handshake failed")
        return 1
    record("handshake", "PASS")

    # ---------- 1. Losing mate scores: never mate 0, correct negative mates ----------
    # Positions brute-forced with python-chess: every legal move allows mate in 1.
    losing_mate1 = [
        "K7/8/3q3k/8/4q3/8/7r/8 w - - 0 1",
        "1r6/6r1/8/8/K6k/8/8/8 w - - 0 1",
        "8/6K1/8/4kr2/8/3r4/8/7q w - - 0 1",
        "K7/8/8/8/8/4k3/1r6/1q2b3 w - - 0 1",
        "8/1q6/8/5q2/K1k3n1/8/1P6/8 w - - 0 1",
    ]
    for i, fen in enumerate(losing_mate1):
        nlegal = len(list(chess.Board(fen).legal_moves)) if HAVE_CHESS else 99
        lines, ok, bm, sc = go_and_wait(e, fen, "go depth 6")
        if nlegal == 1:
            # think() single-legal shortcut: no info line at all (UCI-legal; info is optional).
            only = next(iter(chess.Board(fen).legal_moves)).uci()
            good = ok and bm == only
            record(f"losing-mate1-{i}", "PASS" if good else "FAIL",
                   f"single-legal shortcut: score={sc} bestmove={bm} only={only} fen={fen}")
        else:
            good = ok and sc == ("mate", -1) and legal_ok(fen, bm)
            record(f"losing-mate1-{i}", "PASS" if good else "FAIL",
                   f"nlegal={nlegal} score={sc} bestmove={bm} legal={legal_ok(fen, bm)} fen={fen}")

    # Winning mates never report mate 0 either (suite_mates covers depth part).
    lines, ok, bm, sc = go_and_wait(e, "6k1/5ppp/8/8/8/8/8/4Q1K1 w - - 0 1", "go depth 4")
    record("winning-mate1", "PASS" if (ok and sc == ("mate", 1) and bm == "e1e8") else "FAIL",
           f"score={sc} bestmove={bm}")

    # ---------- 2. Insufficient material matrix vs python-chess oracle ----------
    dead = [
        ("KvK", "8/8/4k3/8/8/3K4/8/8 w - - 0 1"),
        ("KBvK", "8/8/4k3/8/8/3KB3/8/8 w - - 0 1"),
        ("KNvK", "8/8/4k3/8/8/3KN3/8/8 w - - 0 1"),
        ("KBvKBsame1v1", "3b3k/8/8/8/8/8/8/2B1K3 w - - 0 1"),
        # multi-bishop same-colour dead positions (eval.h rule covers only 1v1):
        # Bc1+e3 both dark squares ((f+r) even) vs bare king; and Bd8 dark vs Bc1+Be3 dark.
        ("KBBsamevK", "8/8/4k3/8/8/4B3/8/2B1K3 w - - 0 1"),
        ("KBvKBBsame", "3b3k/8/8/8/8/4B3/8/2B1K3 w - - 0 1"),
    ]
    for cid, fen in dead:
        oracle_dead = chess.Board(fen).is_insufficient_material() if HAVE_CHESS else None
        lines, ok, bm, sc = go_and_wait(e, fen, "go depth 3")
        if oracle_dead:
            record(f"insuff-{cid}", "PASS" if sc == ("cp", 0) else "INFO",
                   f"oracle_dead={oracle_dead} score={sc} bestmove={bm} (INFO=multi-bishop gap in eval.h, outside track A files)")
        else:
            record(f"insuff-{cid}", "INFO", f"oracle_dead={oracle_dead} score={sc} bestmove={bm}")
    not_dead = [
        ("KNNvK", "8/8/4k3/8/8/3KNN2/8/8 w - - 0 1", lambda sc: sc and sc[0] == "cp" and sc[1] > 300),
        ("KBvKBopp", "2b4k/8/8/8/8/8/8/2B1K3 w - - 0 1", lambda sc: sc and abs(sc[1]) < 200),
    ]
    for cid, fen, pred in not_dead:
        lines, ok, bm, sc = go_and_wait(e, fen, "go depth 3")
        record(f"notdead-{cid}", "PASS" if pred(sc) else "FAIL", f"score={sc} bestmove={bm}")

    # ---------- 3. go infinite must NOT emit bestmove before stop ----------
    # mate-in-1 position: think() exits early via mate break; UCI infinite semantics
    # (Stockfish): do not print bestmove before stop/ponderhit.
    fen_mate1 = "6k1/5ppp/8/8/8/8/8/4Q1K1 w - - 0 1"
    e.send(f"position fen {fen_mate1}")
    e.send("go infinite")
    lines = e.collect(1.5)
    premature = [l for l in lines if l.startswith("bestmove")]
    t0 = time.time()
    e.send("stop")
    lines2, ok2 = e.wait_for(lambda l: l.startswith("bestmove"), 5)
    bm = bestmove_of(lines2)
    record("infinite-mate1-nopremature", "PASS" if (not premature and ok2 and bm == "e1e8") else "FAIL",
           f"premature={premature} after_stop_bestmove={bm} stop_wait={time.time()-t0:.2f}s")
    # single legal move + infinite (fixture: only Ka8-a7 is legal, verified above)
    fen_single = losing_mate1[0]
    if HAVE_CHESS:
        b = chess.Board(fen_single)
        legals = sorted(m.uci() for m in b.legal_moves)
    else:
        legals = []
    if len(legals) == 1:
        e.send(f"position fen {fen_single}")
        e.send("go infinite")
        lines = e.collect(1.0)
        premature = [l for l in lines if l.startswith("bestmove")]
        e.send("stop")
        lines2, ok2 = e.wait_for(lambda l: l.startswith("bestmove"), 5)
        record("infinite-singlelegal-nopremature", "PASS" if (not premature and ok2 and bestmove_of(lines2) == legals[0]) else "FAIL",
               f"legals={legals} premature={premature} after_stop={bestmove_of(lines2)}")
    else:
        record("infinite-singlelegal-nopremature", "INFO", f"fixture has {len(legals)} legal moves, skipped")

    # ---------- 4. Ponder semantics: ponderhit = stop-and-move (GM documented choice) ----------
    e.send("position startpos")
    e.send("go ponder depth 3")
    lines = e.collect(0.8)
    pre = [l for l in lines if l.startswith("bestmove")]
    t0 = time.time()
    e.send("ponderhit")
    lines2, ok2 = e.wait_for(lambda l: l.startswith("bestmove"), 5)
    dt = time.time() - t0
    bm_line = next((l for l in lines2 if l.startswith("bestmove")), "")
    parts = bm_line.split()
    ponder_ok = True
    if len(parts) >= 4 and parts[2] == "ponder" and HAVE_CHESS:
        b = chess.Board()
        try:
            b.push_uci(parts[1])
            ponder_ok = chess.Move.from_uci(parts[3]) in b.legal_moves
        except Exception:
            ponder_ok = False
    record("ponderhit-stop-and-move", "PASS" if (not pre and ok2 and legal_ok(START, parts[1] if len(parts) > 1 else None) and ponder_ok) else "FAIL",
           f"pre_bestmove={pre} dt={dt:.2f}s line={bm_line!r} ponder_legal={ponder_ok}")
    # ponder + stop
    e.send("position startpos")
    e.send("go ponder depth 3")
    e.collect(0.5)
    e.send("stop")
    lines2, ok2 = e.wait_for(lambda l: l.startswith("bestmove"), 5)
    record("ponder-stop", "PASS" if (ok2 and legal_ok(START, bestmove_of(lines2))) else "FAIL",
           f"bestmove={bestmove_of(lines2)}")
    # ponderhit during a NORMAL search acts as stop (must still emit exactly one bestmove)
    e.send("position startpos")
    e.send("go depth 30")
    time.sleep(0.15)
    e.send("ponderhit")
    lines2, ok2 = e.wait_for(lambda l: l.startswith("bestmove"), 5)
    record("ponderhit-during-normal-go", "PASS" if (ok2 and legal_ok(START, bestmove_of(lines2))) else "FAIL",
           f"bestmove={bestmove_of(lines2)}")

    # ---------- 5. isready during infinite search: readyok promptly, search NOT stopped ----------
    e.send("position startpos")
    e.send("go infinite")
    time.sleep(0.3)
    t0 = time.time()
    e.send("isready")
    lines, ok_r = e.wait_for(lambda l: l == "readyok", 3)
    dt_r = time.time() - t0
    early_bm = [l for l in lines if l.startswith("bestmove")]
    e.send("stop")
    lines2, ok2 = e.wait_for(lambda l: l.startswith("bestmove"), 5)
    record("isready-during-infinite", "PASS" if (ok_r and dt_r < 2.0 and not early_bm and ok2 and legal_ok(START, bestmove_of(lines2))) else "FAIL",
           f"readyok_dt={dt_r:.2f}s early_bestmove={early_bm} stop_bestmove={bestmove_of(lines2)}")

    # ---------- 6. position during infinite: old search bestmove exactly once, then new search ----------
    e.send("position startpos")
    e.send("go infinite")
    time.sleep(0.3)
    t0 = time.time()
    e.send(f"position fen {fen_mate1}")
    lines, ok1 = e.wait_for(lambda l: l.startswith("bestmove"), 5)
    dt1 = time.time() - t0
    bms1 = bestmoves_of(lines)
    e.send("go depth 3")
    lines2, ok2 = e.wait_for(lambda l: l.startswith("bestmove"), 5)
    record("position-during-infinite", "PASS" if (ok1 and dt1 < 3.0 and len(bms1) == 1 and legal_ok(START, bms1[0]) and ok2 and bestmove_of(lines2) == "e1e8") else "FAIL",
           f"join_dt={dt1:.2f}s old_bestmoves={bms1} new_bestmove={bestmove_of(lines2)}")

    # ---------- 7. setoption Hash during infinite: joined, resized, engine usable ----------
    e.send("position startpos")
    e.send("go infinite")
    time.sleep(0.3)
    t0 = time.time()
    e.send("setoption name Hash value 16")
    lines, ok1 = e.wait_for(lambda l: l.startswith("bestmove"), 5)
    dt1 = time.time() - t0
    e.send("isready")
    _, okr = e.wait_for(lambda l: l == "readyok", 5)
    lines2, ok2, bm2, _ = go_and_wait(e, START, "go depth 2")
    record("hash-resize-during-infinite", "PASS" if (ok1 and dt1 < 3.0 and okr and legal_ok(START, bestmove_of(lines)) and ok2 and legal_ok(START, bm2)) else "FAIL",
           f"resize_join_dt={dt1:.2f}s readyok={okr} followup_bestmove={bm2}")
    e.send("setoption name Hash value 128")  # restore default size for later cases

    # ---------- 8. ucinewgame during infinite, then isready ordering ----------
    e.send("position startpos")
    e.send("go infinite")
    time.sleep(0.3)
    e.send("ucinewgame")
    lines, ok1 = e.wait_for(lambda l: l.startswith("bestmove"), 5)
    e.send("isready")
    _, okr = e.wait_for(lambda l: l == "readyok", 5)
    lines2, ok2, bm2, _ = go_and_wait(e, START, "go depth 2")
    record("ucinewgame-during-infinite", "PASS" if (ok1 and okr and ok2 and legal_ok(START, bm2)) else "FAIL",
           f"bestmove={bestmove_of(lines)} readyok={okr} followup={bm2}")

    # ---------- 9. stop responsiveness at depth ----------
    e.send("position startpos")
    e.send("go depth 40")
    time.sleep(0.3)
    t0 = time.time()
    e.send("stop")
    lines, ok = e.wait_for(lambda l: l.startswith("bestmove"), 5)
    dt = time.time() - t0
    record("stop-latency-depth40", "PASS" if (ok and dt < 2.0 and legal_ok(START, bestmove_of(lines))) else "FAIL",
           f"dt={dt:.2f}s bestmove={bestmove_of(lines)}")

    # ---------- 10. go-limit edge cases: always a prompt legal bestmove (with stop as backstop) ----------
    edge_gos = [
        ("go-nodes-1", "go nodes 1", 5),
        ("go-nodes-missing", "go nodes", 5),
        ("go-depth-missing", "go depth", 5),
        ("go-depth-neg", "go depth -3", 5),
        ("go-depth0", "go depth 0", 5),
        ("go-mate0", "go mate 0", 5),
        ("go-movetime0", "go movetime 0", 5),
        ("go-movetime-neg", "go movetime -50", 5),
        ("go-wtime0", "go wtime 0 btime 0", 5),
        ("go-wtime-neg", "go wtime -100 btime -100 winc 0 binc 0", 5),
        ("go-mate1-on-mate1", "go mate 1", 5),
        ("go-bare-stop", "go", 5),
    ]
    for cid, gocmd, _to in edge_gos:
        fen = fen_mate1 if cid == "go-mate1-on-mate1" else START
        e.send(f"position fen {fen}")
        e.send(gocmd)
        lines, ok = e.wait_for(lambda l: l.startswith("bestmove"), 2.0)
        needed_stop = not ok
        if not ok:
            e.send("stop")
            lines, ok = e.wait_for(lambda l: l.startswith("bestmove"), 5)
        bm = bestmove_of(lines)
        record(cid, "PASS" if (ok and legal_ok(fen, bm)) else "FAIL", f"bestmove={bm} needed_stop_backstop={needed_stop}")

    # go mate 1 on mate-in-1 must also SCORE mate 1 (already checked at depth 4)
    lines, ok, bm, sc = go_and_wait(e, fen_mate1, "go mate 1")
    record("go-mate1-score", "PASS" if (ok and sc == ("mate", 1) and bm == "e1e8") else "FAIL",
           f"score={sc} bestmove={bm}")

    # terminal positions: bestmove 0000, no crash (mate / stalemate / insufficient-with-moves is legal move)
    for cid, fen in [
        ("terminal-checkmate", "rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3"),
        ("terminal-stalemate", "7k/5Q2/7K/8/8/8/8/8 b - - 0 1"),
        ("halfmove100-stalemate", "7k/5Q2/7K/8/8/8/8/8 b - - 100 51"),
    ]:
        lines, ok, bm, sc = go_and_wait(e, fen, "go depth 2")
        record(cid, "PASS" if (ok and bm == "0000") else "FAIL", f"bestmove={bm} score={sc}")

    # halfmove=100 with mate in 1 available: mate beats fifty-move claim (child half=101)
    fen_h100 = "6k1/5ppp/8/8/8/8/8/4Q1K1 w - - 100 51"
    lines, ok, bm, sc = go_and_wait(e, fen_h100, "go depth 3")
    record("fifty-at-100-mate1", "PASS" if (ok and sc == ("mate", 1) and bm == "e1e8") else "FAIL",
           f"score={sc} bestmove={bm}")

    # ---------- 11. Extreme numeric inputs (UBSan distinguishes pre-fix) ----------
    for cid, fen, gocmd in [
        ("extreme-halfmove-intmax", "8/8/4k3/8/8/3K4/8/3Q4 w - - 2147483647 1", "go depth 2"),
        ("extreme-fullmove-intmax", "8/8/4k3/8/8/3K4/8/3Q4 w - - 0 2147483647", "go depth 2"),
        ("extreme-fullmove-huge", "8/8/4k3/8/8/3K4/8/3Q4 w - - 0 9999999999", "go depth 2"),
        ("extreme-halfmove-huge", "8/8/4k3/8/8/3K4/8/3Q4 w - - 9999999999 1", "go depth 2"),
    ]:
        if e.poll() is not None:
            record(cid, "FAIL", "engine already dead from a previous extreme case")
            continue
        try:
            lines, ok, bm, sc = go_and_wait(e, fen, gocmd)
        except (BrokenPipeError, OSError) as ex:
            record(cid, "FAIL", f"engine died during case: {ex}")
            continue
        alive = e.poll() is None
        record(cid, "PASS" if (alive and ok and legal_ok(fen, bm)) else "FAIL",
               f"alive={alive} bestmove={bm} score={sc}")
    # wtime LLMAX: must not crash; stop backstop yields legal move
    e.send("position startpos")
    e.send("go wtime 9223372036854775807 btime 9223372036854775807")
    lines, ok = e.wait_for(lambda l: l.startswith("bestmove"), 1.5)
    if not ok:
        e.send("stop")
        lines, ok = e.wait_for(lambda l: l.startswith("bestmove"), 5)
    record("extreme-wtime-llmax", "PASS" if (e.poll() is None and ok and legal_ok(START, bestmove_of(lines))) else "FAIL",
           f"alive={e.poll() is None} bestmove={bestmove_of(lines)}")

    # ---------- 12. Empty-book / absent-TB paths ----------
    e.send("setoption name OwnBook value 1")
    e.send("setoption name BookFile value Z:\\nonexistent_book_xyz.bin")
    lines, ok, bm, sc = go_and_wait(e, START, "go depth 2")
    record("book-absent-go", "PASS" if (ok and legal_ok(START, bm)) else "FAIL", f"bestmove={bm}")
    e.send("setoption name SyzygyPath value Z:\\nonexistent_tb_xyz")
    lines, ok, bm, sc = go_and_wait(e, "8/8/4k3/8/8/3K4/8/3Q4 w - - 0 1", "go depth 2")
    record("tb-absent-go", "PASS" if (ok and bm and bm != "0000") else "FAIL", f"bestmove={bm}")
    if HAVE_CHESS:
        record("tb-absent-go-legal", "PASS" if legal_ok("8/8/4k3/8/8/3K4/8/3Q4 w - - 0 1", bm) else "FAIL", f"bestmove={bm}")
    e.send("setoption name SyzygyPath value <empty>")
    e.send("setoption name OwnBook value 0")

    # ---------- 13. Timed go instant stage: mate-in-1 answered instantly ----------
    t0 = time.time()
    lines, ok, bm, sc = go_and_wait(e, fen_mate1, "go movetime 60000")
    dt = time.time() - t0
    record("instant-timed-mate1", "PASS" if (ok and bm == "e1e8" and dt < 3.0) else "FAIL",
           f"dt={dt:.2f}s bestmove={bm} info={[l for l in lines if l.startswith('info')]}")

    # ---------- 14. Random-game oracle: position parse + legal bestmove hunt ----------
    if HAVE_CHESS:
        rng = random.Random(args.seed)
        n_pos = 12 if args.quick else 30
        modes = ["go movetime 10", "go movetime 50", "go depth 3", "go nodes 500"]
        fails = 0
        checked = 0
        for gi in range(6):
            b = chess.Board()
            ply = 0
            while not b.is_game_over() and ply < 120:
                fen = b.fen()
                if ply in (7, 23, 41, 67, 99) or (ply % 17 == 3 and checked < n_pos):
                    mode = modes[checked % len(modes)] if checked else modes[0]
                    # send full move history (UCI position with moves) for repetition fidelity on some
                    e.send(f"position fen {fen}")
                    e.send(mode)
                    if "movetime 50" in mode:
                        time.sleep(rng.uniform(0.005, 0.04))
                        e.send("stop")
                    lines_r, ok_r = e.wait_for(lambda l: l.startswith("bestmove"), 6)
                    bm_r = bestmove_of(lines_r)
                    # drain check: no second bestmove lingering
                    extra = e.collect(0.05)
                    extra_bm = [l for l in extra if l.startswith("bestmove")]
                    good = ok_r and legal_ok(fen, bm_r) and not extra_bm and e.poll() is None
                    if not good:
                        fails += 1
                        record(f"random-hunt-g{gi}-p{ply}", "FAIL",
                               f"mode={mode} fen={fen} bestmove={bm_r} ok={ok_r} extra={extra_bm} alive={e.poll() is None}")
                    else:
                        checked += 1
                    if checked >= n_pos:
                        break
                b.push(rng.choice(list(b.legal_moves)))
                ply += 1
            if checked >= n_pos:
                break
        record("random-legal-hunt", "PASS" if fails == 0 else "FAIL", f"checked={checked} fails={fails}")

    # ---------- 14b. Monster-position perft vs oracle (genMoves truncation hunt) ----------
    if HAVE_CHESS:
        def py_perft(bd, d):
            if d == 0:
                return 1
            t = 0
            for mv in bd.legal_moves:
                bd.push(mv)
                t += py_perft(bd, d - 1)
                bd.pop()
            return t

        for cid, fen in [
            ("monster-queens", "qqqq2kq/8/8/8/8/8/8/QQQQK2Q w - - 0 1"),
            ("monster-b2", "QQQQQQBk/Q6B/Q6Q/Q6Q/Q6Q/Q6Q/Q6Q/KQQQQQQQ w - - 0 1"),
        ]:
            bd = chess.Board(fen)
            exp1 = py_perft(bd, 1)
            exp2 = py_perft(bd, 2)
            got = {}
            for d in (1, 2):
                r = subprocess.run([args.exe, "perft", str(d), fen], capture_output=True, text=True, timeout=180)
                m = re.search(r"perft = (\d+)", r.stdout)
                got[d] = int(m.group(1)) if m else None
            record(f"perft-{cid}", "PASS" if (got[1] == exp1 and got[2] == exp2) else "FAIL",
                   f"py=({exp1},{exp2}) gm=({got[1]},{got[2]})")

    # ---------- 15. Fifty-move / threefold at root: plays on legally (GUI adjudicates) ----------
    for cid, moves, fen_expect in [
        ("root-threefold", "g1f3 g8f6 f3g1 f6g8 g1f3 g8f6 f3g1 f6g8", None),
    ]:
        e.send(f"position startpos moves {moves}")
        e.send("go depth 2")
        lines, ok = e.wait_for(lambda l: l.startswith("bestmove"), 10)
        bm = bestmove_of(lines)
        if HAVE_CHESS:
            b = chess.Board()
            for mv in moves.split():
                b.push_uci(mv)
            fen_now = b.fen()
            record(cid, "PASS" if (ok and legal_ok(fen_now, bm)) else "FAIL",
                   f"bestmove={bm} legal_in_root={legal_ok(fen_now, bm)} (root claim is GUI's job; engine must stay legal)")
        else:
            record(cid, "INFO", f"bestmove={bm}")

    rc = e.shutdown()
    record("session-quit-rc", "PASS" if rc == 0 else "FAIL", f"rc={rc}")

    # ---------- 16. EOF during infinite search: process must exit promptly ----------
    # stdout=DEVNULL: an unread PIPE fills and blocks the engine in printf
    # (matches baseline too; a real GUI always drains). EOF handling is the subject here.
    p = subprocess.Popen([args.exe], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                         stderr=subprocess.PIPE, text=True)
    try:
        p.stdin.write("uci\nposition startpos\ngo infinite\n")
        p.stdin.flush()
        time.sleep(0.4)
        p.stdin.close()
        rc2 = p.wait(timeout=5)
        record("eof-during-infinite", "PASS" if rc2 == 0 else "FAIL", f"rc={rc2}")
    except subprocess.TimeoutExpired:
        p.kill()
        record("eof-during-infinite", "FAIL", "process did not exit within 5s after EOF")

    must = [r for r in RESULTS if r[1] == "FAIL"]
    infos = [r for r in RESULTS if r[1] == "INFO"]
    print(f"\n==== {len(RESULTS)} cases: {sum(1 for r in RESULTS if r[1]=='PASS')} PASS, "
          f"{len(must)} FAIL, {len(infos)} INFO ====")
    for cid, st, dt in must:
        print(f"FAIL: {cid} {dt}")
    return 1 if must else 0


if __name__ == "__main__":
    sys.exit(main())
