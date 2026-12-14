#!/usr/bin/env python3
"""
Section 2 test harness for the GM UCI chess engine (../gm.cpp, single file).

Builds the engine and runs: perft (+divide, added test-only), FEN round-trip,
white-box Zobrist (tests/zobrist_test.cpp), draw detection, mate suites,
seeded UCI fuzzing, and sanitizer attempts (ASan/UBSan via Clang if found;
GCC sanitizer attempts recorded; TSan predicted-only on Windows).

Usage:
  python tests/run_tests.py                # full run (target < ~10 min)
  python tests/run_tests.py --quick         # smoke run (fewer fuzz/zobrist, shallow perft)
  python tests/run_tests.py --suites perft,zobrist
  python tests/run_tests.py --fuzz-iters 300 --zobrist-games 100000 --seed 424242

Exit code: 0 iff no case has status FAIL. KNOWN-FAIL = failure matching a
Section-1 finding (numbered in `known_bug`); INFO/SKIP are not counted.
Results: tests/results/results.json + tests/results/summary.md (+ logs/).
Requires: g++ (or CXX env), python3. Optional: python-chess (oracle cases
are SKIPped, not failed, if it is unavailable).
"""
import argparse, glob, hashlib, json, os, random, re, shutil, subprocess, sys, threading, time, queue
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # dir containing gm.cpp
TESTS = Path(__file__).resolve().parent
BIN = TESTS / "bin"; RESULTS = TESTS / "results"; LOGS = RESULTS / "logs"
GM_EXE = BIN / ("gm.exe" if os.name == "nt" else "gm")
ORIG_EXE = BIN / ("gm_original.exe" if os.name == "nt" else "gm_original")
ZOB_EXE = BIN / ("zobrist_test.exe" if os.name == "nt" else "zobrist_test")
QPROBE_EXE = BIN / ("qsearch_probe.exe" if os.name == "nt" else "qsearch_probe")
QUIET_EXE = BIN / ("quietlist_probe.exe" if os.name == "nt" else "quietlist_probe")
HASH_EXE = BIN / ("hash_probe.exe" if os.name == "nt" else "hash_probe")
IIRPROBE_EXE = BIN / ("iir_probe.exe" if os.name == "nt" else "iir_probe")
CXX = os.environ.get("CXX", "g++")

try:
    import chess
    HAVE_CHESS = True
except Exception:
    chess = None
    HAVE_CHESS = False

CASES = []
SUITE_TIMES = {}

def record(suite, cid, desc, status, expected, actual, detail="", known_bug=None, secs=0.0):
    c = dict(suite=suite, id=cid, desc=desc, status=status, expected=str(expected),
             actual=str(actual), detail=detail, known_bug=known_bug, secs=round(secs, 3))
    CASES.append(c)
    tag = {"PASS": "PASS", "FAIL": "FAIL", "KNOWN-FAIL": "KNOWN-FAIL", "INFO": "INFO", "SKIP": "SKIP"}[status]
    kb = f" [bug#{known_bug}]" if known_bug else ""
    print(f"[{suite}] {cid}: {tag}{kb} ({secs:.1f}s) expected={c['expected']} actual={c['actual']}", flush=True)
    if status in ("FAIL", "KNOWN-FAIL") and detail:
        for ln in detail.splitlines()[:8]:
            print(f"    | {ln}", flush=True)
    return c

def outcome(ok, known_bug=None):
    if ok:
        return "PASS"
    return "KNOWN-FAIL" if known_bug else "FAIL"

@contextmanager
def suite_timer(name):
    t = time.time()
    try:
        yield
    finally:
        SUITE_TIMES[name] = time.time() - t

# ---------------------------------------------------------------- subprocess helpers
def run_cli(exe, args, timeout=120):
    """Returns (rc, stdout, stderr, secs). rc='TIMEOUT' on timeout."""
    t = time.time()
    try:
        r = subprocess.run([str(exe)] + [str(a) for a in args], capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr, time.time() - t
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return "TIMEOUT", out, err, time.time() - t

def run_uci_batch(exe, cmds, timeout=20):
    """Feed all commands at once, close stdin, collect. Returns (rc,out,err,secs)."""
    t = time.time()
    try:
        r = subprocess.run([str(exe)], input="\n".join(cmds) + "\n", capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr, time.time() - t
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return "TIMEOUT", out, err, time.time() - t

def build(cmd, timeout=300):
    t = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout, r.stderr, time.time() - t


_TB_OBJS = {}
def _tb_tag(compiler):
    """Stable tag for a compiler executable: stem + short hash of its resolved
    path (case-folded on Windows). Distinct compilers (e.g. MinGW g++ vs LLVM
    clang++ targeting windows-msvc) must never share a tbprobe object."""
    raw = str(compiler)
    resolved = shutil.which(raw) or raw
    key = resolved.lower() if os.name == "nt" else resolved
    digest = hashlib.sha1(key.encode("utf-8", "surrogatepass")).hexdigest()[:8]
    base = re.sub(r"[^A-Za-z0-9_.-]+", "-", Path(resolved).stem).strip("-.") or "cc"
    return f"{base}-{digest}"

def tb_obj(compiler=None):
    """Compile vendored Fathom (src/fathom/tbprobe.c, separate C TU) once PER
    COMPILER and return its object path (tbprobe_<compiler-tag>.o, keyed by
    compiler executable name/path hash). Every gm.cpp-including build below
    links it (Phase 2 Syzygy: gm.cpp now references tb_* symbols), so the
    object MUST be compiled by the same compiler/driver as the engine object
    it links with: a MinGW g++-built tbprobe.o references MinGW runtime
    symbols (e.g. ___chkstk_ms) that a Clang/MSVC-target link cannot resolve.
    `compiler` defaults to CXX (the harness's main compiler)."""
    compiler = CXX if compiler is None else compiler
    tag = _tb_tag(compiler)
    if tag in _TB_OBJS:
        return _TB_OBJS[tag]
    BIN.mkdir(parents=True, exist_ok=True)
    obj = BIN / f"tbprobe_{tag}.o"
    rc, out, err, secs = build([str(compiler), "-x", "c", "-O2", "-std=c99", "-DTB_NO_HW_POP_COUNT",
                                 f"-I{ROOT / 'src' / 'fathom'}", "-c",
                                 str(ROOT / "src" / "fathom" / "tbprobe.c"), "-o", str(obj)], timeout=300)
    if rc != 0:
        raise RuntimeError(f"tbprobe.c build failed (compiler={compiler!r}) rc={rc}: {(out + err)[:2000]}")
    _TB_OBJS[tag] = obj
    return obj

# ---------------------------------------------------------------- interactive UCI engine
class Engine:
    def __init__(self, exe):
        self.p = subprocess.Popen([str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, bufsize=1)
        self.q = queue.Queue()
        self._t = threading.Thread(target=self._reader, daemon=True)
        self._t.start()
        self.dead = False

    def _reader(self):
        try:
            for line in self.p.stdout:
                self.q.put(line.rstrip("\n"))
        except Exception:
            pass
        self.q.put(None)  # EOF marker

    def poll(self):
        return self.p.poll()

    def send(self, s):
        if self.p.poll() is not None:
            raise BrokenPipeError(f"engine dead rc={self.p.poll()} while sending {s!r}")
        self.p.stdin.write(s + "\n"); self.p.stdin.flush()

    def wait_for(self, pred, timeout=10):
        """Collect lines until pred(line) true -> (lines, ok). Stops early on EOF/death."""
        lines = []; end = time.time() + timeout
        while time.time() < end:
            if self.p.poll() is not None and self.q.empty():
                break
            try:
                line = self.q.get(timeout=0.15)
            except queue.Empty:
                continue
            if line is None:
                break
            lines.append(line)
            if pred(line):
                return lines, True
        return lines, False

    def drain(self, secs=0.25):
        out = []; end = time.time() + secs
        while time.time() < end:
            try:
                line = self.q.get(timeout=max(0.01, end - time.time()))
            except queue.Empty:
                break
            if line is None:
                break
            out.append(line)
        return out

    def read_board(self, timeout=8):
        """Send `d`, return 8 strings of 8 chars (rank8..rank1), '.' = empty, or None."""
        self.send("d")
        lines, ok = self.wait_for(lambda l: "a b c d e f g h" in l, timeout)
        rows = []
        for l in lines:
            parts = l.split()
            if len(parts) == 9 and parts[0].isdigit() and parts[0] in "12345678":
                rows.append("".join(parts[1:]))
        if len(rows) != 8:
            return None, lines
        return rows, lines

    def go_and_wait(self, fen_or_none, go_cmd, timeout=20):
        if fen_or_none:
            self.send(f"position fen {fen_or_none}")
        self.send(go_cmd)
        lines, ok = self.wait_for(lambda l: l.startswith("bestmove"), timeout)
        return lines, ok

    def handshake(self, timeout=8):
        self.send("uci")
        lines, ok1 = self.wait_for(lambda l: l == "uciok", timeout)
        self.send("isready")
        lines2, ok2 = self.wait_for(lambda l: l == "readyok", timeout)
        return ok1 and ok2, lines + lines2

    def shutdown(self, kill_after=3):
        rc = self.p.poll()
        if rc is None:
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
                    self.p.wait(timeout=3)
                except Exception:
                    pass
        return self.p.poll()

def parse_score(info_lines):
    """Last (kind, value) from info lines, e.g. ('mate', 2) / ('cp', -14); None if none."""
    last = None
    for l in info_lines:
        m = re.search(r"\bscore\s+(cp|mate)\s+(-?\d+)", l)
        if m:
            last = (m.group(1), int(m.group(2)))
    return last

def bestmove_of(lines):
    for l in lines:
        if l.startswith("bestmove "):
            return l.split()[1]
    return None

def parse_board_rows(text):
    """First 8x8 board block in `d` output text -> rows list or None."""
    rows = []
    for l in text.splitlines():
        parts = l.split()
        if len(parts) == 9 and parts[0].isdigit() and parts[0] in "12345678":
            rows.append("".join(parts[1:]))
    return rows if len(rows) == 8 else None

def board_rows_of_fen(fen):
    """8 rows rank8..rank1, '.' empty, from a python-chess Board or FEN placement field."""
    if HAVE_CHESS:
        b = chess.Board(fen)
        pf = b.board_fen()
    else:
        pf = fen.split()[0]
    rows = []
    for rank in pf.split("/"):
        row = ""
        for ch in rank:
            row += "." * int(ch) if ch.isdigit() else ch
        rows.append(row)
    return rows

def py_perft(board, d):
    if d == 0:
        return 1
    t = 0
    for m in board.legal_moves:
        board.push(m); t += py_perft(board, d - 1); board.pop()
    return t

# ---------------------------------------------------------------- Suite 1: perft
START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
KIWIPETE = "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"
CPW3 = "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"
CPW4 = "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1"
CPW5 = "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8"
CPW6 = "r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10"
EP_SMALL = "8/8/8/3Pp3/8/8/8/K6k w - e6 0 1"
PROMO_PUSH = "8/P7/8/8/8/8/k6K/8 w - - 0 1"
PROMO_CAP = "1r6/P7/8/8/8/8/k6K/8 w - - 0 1"
CASTLE_SPARSE = "r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1"
CASTLE_THROUGH = "r3k2r/8/8/8/8/8/5r2/R3K2R w KQkq - 0 1"
EP_PIN = "8/8/3p4/KPp4r/1R3p1k/8/4P1P1/8 w - c6 0 1"

# Canonical values: Chess Programming Wiki "Perft Results" positions 1-6.
# CPW5 depth5: published-table value recalled during harness development was
# 89941105, engine gives 89941194; independent python-chess perft(4) after
# each of the 44 root moves sums to 89941194 (see tests/probes/). The value
# below is therefore the oracle-verified 89941194.
CANONICAL = [
    ("pos1-startpos", START_FEN, [(1,20),(2,400),(3,8902),(4,197281),(5,4865609),(6,119060324)]),
    ("pos2-kiwipete", KIWIPETE, [(1,48),(2,2039),(3,97862),(4,4085603),(5,193690690)]),
    ("pos3-cpw", CPW3, [(1,14),(2,191),(3,2812),(4,43238),(5,674624),(6,11030083)]),
    ("pos4-cpw", CPW4, [(1,6),(2,264),(3,9467),(4,422333),(5,15833292)]),
    ("pos5-cpw", CPW5, [(1,44),(2,1486),(3,62379),(4,2103487),(5,89941194)]),
    ("pos6-cpw", CPW6, [(1,46),(2,2079),(3,89890),(4,3894594),(5,164075551)]),
    ("ep-small-hand", EP_SMALL, [(1,5)]),          # hand count: Ka1 x3 (a2,b1,b2) + d6 + dxe6ep = 5
    ("promo-push-hand", PROMO_PUSH, [(1,9)]),      # hand: Kh2 x5 + a8=q/r/b/n x4 = 9
    ("promo-cap-hand", PROMO_CAP, [(1,13)]),       # hand: Kh2 x5 + a8= x4 + axb8= x4 = 13
]

def engine_perft(exe, fen, depth, timeout=300):
    rc, out, err, secs = run_cli(exe, ["perft", str(depth), fen], timeout=timeout)
    got = None
    if "perft = " in out:
        try:
            got = int(out.split("perft = ")[1].split()[0])
        except Exception:
            got = None
    return rc, got, out.strip(), err.strip(), secs

def suite_perft(args):
    S = "perft"
    with suite_timer(S):
        stored = {}  # (posname,depth)->actual, for divide-regression subset
        for name, fen, depths in CANONICAL:
            for d, exp in depths:
                if args.quick and d > 4:
                    record(S, f"{name}-d{d}", f"perft {name} depth {d} (quick: skipped)", "SKIP", exp, "skipped (--quick)")
                    continue
                rc, got, out, err, secs = engine_perft(GM_EXE, fen, d)
                stored[(name, d)] = got
                record(S, f"{name}-d{d}", f"perft {name} depth {d}", outcome(got == exp and rc == 0),
                       exp, got if got is not None else f"rc={rc} out={out!r} err={err[:120]!r}",
                       detail=f"cmd: gm perft {d} \"{fen}\"\nstdout: {out}\nstderr: {err[:400]}", secs=secs)
        # python-chess oracle positions (independent implementation)
        oracle_positions = [
            ("ep-small", EP_SMALL, 3), ("promo-push", PROMO_PUSH, 3), ("promo-cap", PROMO_CAP, 3),
            ("castle-sparse", CASTLE_SPARSE, 3), ("castle-through-check", CASTLE_THROUGH, 3),
            ("ep-pin", EP_PIN, 3), ("cpw6", CPW6, 3),
        ]
        if HAVE_CHESS:
            for name, fen, d in oracle_positions:
                b = chess.Board(fen)
                if b.status() != chess.STATUS_VALID:
                    record(S, f"oracle-{name}-d{d}", f"oracle perft {name} d{d} (position invalid per python-chess status={b.status()})",
                           "SKIP", "valid position", f"status={b.status()}")
                    continue
                t = time.time(); exp = py_perft(b, d); pysecs = time.time() - t
                rc, got, out, err, secs = engine_perft(GM_EXE, fen, d, timeout=120)
                record(S, f"oracle-{name}-d{d}", f"perft {name} depth {d} vs python-chess oracle ({pysecs:.1f}s)",
                       outcome(got == exp and rc == 0), exp, got if got is not None else f"rc={rc} out={out!r}",
                       detail=f"cmd: gm perft {d} \"{fen}\"", secs=secs)
            # random-position oracle cross-checks (seeded)
            rng = random.Random(777)
            made = 0
            for gi in range(3):
                b = chess.Board()
                checkpoints = {9, 21, 33}
                ply = 0
                while not b.is_game_over() and ply < 45:
                    if ply in checkpoints:
                        fen = b.fen()
                        exp = py_perft(b, 3)
                        rc, got, out, err, secs = engine_perft(GM_EXE, fen, 3, timeout=120)
                        record(S, f"oracle-random-g{gi}-p{ply}-d3", f"perft random game{gi} ply{ply} d3 vs oracle",
                               outcome(got == exp and rc == 0), exp, got if got is not None else f"rc={rc} out={out!r}",
                               detail=f"FEN={fen}\ncmd: gm perft 3 \"{fen}\"", secs=secs)
                        made += 1
                    b.push(rng.choice(list(b.legal_moves))); ply += 1
            if made == 0:
                record(S, "oracle-random", "random oracle positions", "SKIP", ">=1 position", "none generated")
        else:
            record(S, "oracle-positions", "python-chess oracle positions", "SKIP", "python-chess available", "not installed")
            record(S, "oracle-random", "python-chess oracle positions", "SKIP", "python-chess available", "not installed")
        # divide cases
        divide_cases = [
            ("divide-startpos-d3", START_FEN, 3, 8902, 20, None, None),
            ("divide-kiwipete-d3", KIWIPETE, 3, 97862, 48, None, None),
            ("divide-cpw3-d2", CPW3, 2, 191, 14, None, None),
            ("divide-ep-small-d2", EP_SMALL, 2, None, None, "d5e6", None),
            ("divide-promo-cap-d1", PROMO_CAP, 1, 13, 13, None, ["a7a8q", "a7b8n", "a7b8q"]),
            ("divide-ep-pin-d1", EP_PIN, 1, None, None, None, None),
        ]
        for cid, fen, d, exp_total, exp_lines, must_contain, must_contain_list in divide_cases:
            rc, out, err, secs = run_cli(GM_EXE, ["divide", str(d), fen], timeout=120)
            lines = {}
            total = None
            for ln in out.splitlines():
                parts = ln.split()
                if len(parts) == 2 and parts[0] == "Total":
                    total = int(parts[1])
                elif len(parts) == 2:
                    try:
                        lines[parts[0]] = int(parts[1])
                    except Exception:
                        pass
            problems = []
            ssum = sum(lines.values())
            if rc != 0 or total is None:
                problems.append(f"rc={rc} out={out[:200]!r} err={err[:200]!r}")
            if total != ssum:
                problems.append(f"Total {total} != sum(lines) {ssum}")
            if exp_total is not None and total != exp_total:
                problems.append(f"Total {total} != expected {exp_total}")
            if exp_lines is not None and len(lines) != exp_lines:
                problems.append(f"line count {len(lines)} != expected {exp_lines}")
            if must_contain and must_contain not in lines:
                problems.append(f"missing expected line {must_contain}")
            if must_contain_list:
                for mv in must_contain_list:
                    if mv not in lines:
                        problems.append(f"missing expected line {mv}")
            if cid == "divide-ep-pin-d1":
                if "b5c6" in lines:
                    problems.append("b5c6 (illegal e.p. exposing Ka5 to Rh5) present in divide - must be absent")
                if HAVE_CHESS:
                    exp1 = py_perft(chess.Board(EP_PIN), 1)
                    if total != exp1:
                        problems.append(f"divide total {total} != python-chess perft1 {exp1}")
            if cid == "divide-ep-small-d2" and HAVE_CHESS:
                exp2 = py_perft(chess.Board(EP_SMALL), 2)
                if total != exp2:
                    problems.append(f"divide total {total} != python-chess perft2 {exp2}")
            record(S, cid, f"divide depth {d} on {cid[7:]}", outcome(not problems),
                   f"Total={exp_total} lines={exp_lines} contains={must_contain or must_contain_list or ('no b5c6' if cid=='divide-ep-pin-d1' else 'sum-consistent')}",
                   f"Total={total} lines={len(lines)} sum={ssum} moves={sorted(lines)[:8]}",
                   detail="; ".join(problems) + f"\nstdout:\n{out[:1500]}", secs=secs)
        # perft 0 and edge / known-bug cases (subprocess-isolated)
        rc, got, out, err, secs = engine_perft(GM_EXE, START_FEN, 0)
        record(S, "perft0", "perft depth 0 = 1 by definition", outcome(got == 1 and rc == 0), 1, got, detail=out, secs=secs)
        rc, out, err, secs = run_cli(GM_EXE, ["perft", "-1"], timeout=10)
        record(S, "perft-neg1", "perft -1 must not crash (graceful rejection)", outcome(rc == 0, known_bug=8),
               "graceful rc=0 output", f"rc={rc} out={out[:120]!r} err={err[:160]!r}",
               detail="Section-1 bug#8: perft(-1) recursion does not terminate (d==0 base case only) -> stack overflow 0xC00000FD expected.",
               known_bug=8, secs=secs)
        rc, out, err, secs = run_cli(GM_EXE, ["perft", "2", "garbage"], timeout=10)
        record(S, "perft-badfen", "perft on garbage FEN must not crash", outcome(rc == 0, known_bug=3),
               "graceful rc=0 output", f"rc={rc} out={out[:120]!r} err={err[:160]!r}",
               detail="Section-1 bug#3: no FEN validation.", known_bug=3, secs=secs)
        # phantom-castling differential: rights field must not invent moves.
        # Control = same board with castling '-'; expected(phantom) == perft(control).
        for cid, fen_bad, fen_ctl in [
            ("perft-phantom-norook", "4k3/8/8/8/8/8/8/4K3 w K - 0 1", "4k3/8/8/8/8/8/8/4K3 w - - 0 1"),
            ("perft-phantom-kingnothome", "4k3/8/8/8/8/8/4K3/7R w K - 0 1", "4k3/8/8/8/8/8/4K3/7R w - - 0 1"),
        ]:
            rc1, got1, out1, err1, s1 = engine_perft(GM_EXE, fen_ctl, 2, timeout=30)
            rc, got, out, err, secs = engine_perft(GM_EXE, fen_bad, 2, timeout=30)
            ok = (rc == 0 and got == got1)
            record(S, cid, f"{cid}: castling rights without rook/king-home must not change perft2 (control={'-'})",
                   outcome(ok, known_bug=4), f"perft2(control)={got1}",
                   got if got is not None else f"rc={rc} out={out[:120]!r} err={err[:160]!r}",
                   detail=f"Section-1 bug#4 phantom castling. control cmd: gm perft 2 \"{fen_ctl}\" -> {got1}; phantom cmd: gm perft 2 \"{fen_bad}\" -> {got} rc={rc} err={err[:300]}",
                   known_bug=4, secs=secs)
        # divide-patch regression: patched gm.exe vs pristine gm_original.cpp build on canonical subset
        if (TESTS / "gm_original.cpp").exists() and not args.quick:
            rc_b, out_b, err_b, sb = build([CXX, "-O2", "-std=c++17", "-o", str(ORIG_EXE), str(TESTS / "gm_original.cpp")], timeout=180)
            subset = [("pos1-startpos", START_FEN, 5, 4865609), ("pos2-kiwipete", KIWIPETE, 4, 4085603),
                      ("pos3-cpw", CPW3, 6, 11030083), ("pos4-cpw", CPW4, 5, 15833292),
                      ("pos5-cpw", CPW5, 5, 89941194), ("pos6-cpw", CPW6, 4, 3894594)]
            if rc_b != 0:
                record(S, "divide-regression", "build pristine gm_original.cpp for regression compare", "SKIP",
                       "build ok", f"rc={rc_b} err={err_b[:200]!r}")
            else:
                diffs = []
                for nm, fen, d, exp in subset:
                    rc_o, got_o, _, _, _ = engine_perft(ORIG_EXE, fen, d, timeout=300)
                    got_n = stored.get((nm, d))
                    if got_n is None:
                        _, got_n, _, _, _ = engine_perft(GM_EXE, fen, d, timeout=300)
                    if got_o != got_n or got_o != exp:
                        diffs.append(f"{nm} d{d}: original={got_o} patched={got_n} published/oracle={exp}")
                record(S, "divide-regression", "test-only divide patch must not change any perft total (original vs patched, 6 canonical positions)",
                       outcome(not diffs), "original == patched == expected for all 6 subset cases",
                       "identical" if not diffs else "; ".join(diffs),
                       detail="gm_original.cpp is the pre-patch copy (SHA recorded in results). Divide branch added before perft branch in main(); perft/genMoves/makeMove untouched.")
        else:
            record(S, "divide-regression", "divide-patch regression vs pristine original", "SKIP",
                   "gm_original.cpp present and not --quick", "skipped")

# ---------------------------------------------------------------- Suite 2: FEN round-trip
FEN_VALID = [
    ("startpos", START_FEN),
    ("kiwipete", KIWIPETE),
    ("cpw3", CPW3),
    ("cpw4", CPW4),
    ("cpw5", CPW5),
    ("cpw6", CPW6),
    ("black-to-move-ep-e3", "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"),
    ("castle-sparse", CASTLE_SPARSE),
    ("promo-cap", PROMO_CAP),
    ("kvk-half37", "8/8/4k3/8/8/3K4/8/8 w - - 37 42"),
]

def suite_fen(args):
    S = "fen"
    with suite_timer(S):
        e = Engine(GM_EXE)
        try:
            ok_hs, _ = e.handshake()
            if not ok_hs:
                record(S, "handshake", "uci/isready handshake", "FAIL", "uciok+readyok", "no handshake")
                return
            for name, fen in FEN_VALID:
                if HAVE_CHESS and chess.Board(fen).status() != chess.STATUS_VALID:
                    record(S, f"roundtrip-{name}", f"FEN round-trip placement {name}", "SKIP", "valid FEN",
                           f"python-chess status={chess.Board(fen).status()}")
                    continue
                exp_rows = board_rows_of_fen(fen)
                e.send(f"position fen {fen}")
                rows, lines = e.read_board()
                ok_place = (rows == exp_rows)
                # functional side test: play first (sorted) legal move for side-to-move, board must follow
                detail = ""
                ok_move = False
                mv = None
                if HAVE_CHESS:
                    b = chess.Board(fen)
                    legais = sorted(m.uci() for m in b.legal_moves)
                    if legais:
                        mv = legais[0]
                        b.push_uci(mv)
                        exp_after = board_rows_of_fen(b.fen())
                        e.send(f"position fen {fen} moves {mv}")
                        rows2, _ = e.read_board()
                        ok_move = (rows2 == exp_after)
                        detail = f"first legal move {mv}: board-after match={ok_move}"
                    else:
                        ok_move = True; detail = "no legal moves (terminal)"
                else:
                    ok_move = True; detail = "no python-chess: move probe skipped"
                record(S, f"roundtrip-{name}", f"FEN round-trip placement+side-move {name}",
                       outcome(ok_place and ok_move),
                       f"placement={exp_rows} then after {mv}",
                       f"placement_match={ok_place} move_match={ok_move} {detail} got={rows}",
                       detail=detail + f"\nraw d lines: {lines}")
            # explicit castling functional probes
            castle_probes = [("castle-OO-white", CASTLE_SPARSE, "e1g1"), ("castle-OOO-white", CASTLE_SPARSE, "e1c1"),
                             ("castle-OO-black", "r3k2r/8/8/8/8/8/8/R3K2R b KQkq - 0 1", "e8g8")]
            for cid, fen, mv in castle_probes:
                if HAVE_CHESS:
                    b = chess.Board(fen); b.push_uci(mv); exp_rows = board_rows_of_fen(b.fen())
                else:
                    exp_rows = None
                e.send(f"position fen {fen} moves {mv}")
                rows, lines = e.read_board()
                record(S, cid, f"castling functional {mv} from {cid}", outcome(rows == exp_rows and rows is not None),
                       exp_rows, rows, detail=f"cmd: position fen {fen} moves {mv}")
            # en-passant functional probe
            if HAVE_CHESS:
                b = chess.Board(EP_SMALL); b.push_uci("d5e6"); exp_rows = board_rows_of_fen(b.fen())
                e.send(f"position fen {EP_SMALL} moves d5e6")
                rows, lines = e.read_board()
                record(S, "ep-capture-functional", "e.p. capture d5e6 applied via UCI moves; captured pawn gone",
                       outcome(rows == exp_rows), exp_rows, rows, detail="cmd: position fen <ep> moves d5e6")
            try:
                e.send("isready"); e.wait_for(lambda l: l == "readyok", 5)
            except Exception:
                pass
        finally:
            rc = e.shutdown()
        record(S, "fen-session-exit", "round-trip session exits cleanly on quit", outcome(rc == 0), 0, rc,
               detail=f"engine rc after quit = {rc}")
        # unobservable fields (honest black-box limits)
        record(S, "roundtrip-halfmove-field", "halfmove field round-trip via `d`", "SKIP",
               "halfmove printed by `d`", "not observable: `d` prints only the 8x8 placement grid (no side/castle/ep/half/fullmove fields). Halfmove is covered functionally in draw suite (mate-at-half=99).",
               detail="printBoard() in gm.cpp emits only ranks/files; no UCI command echoes FEN state. Hence placement is tested exactly; side via legal-move application; castling/ep via functional probes above.")
        record(S, "roundtrip-fullmove-field", "fullmove field round-trip", "SKIP",
               "fullmove printed by `d`", "not observable black-box (no command prints it; search is insensitive to fullmove)",
               detail="Fullmove affects neither movegen nor search in this engine; cannot be round-tripped via UCI/`d` without a test hook.")
        # invalid FEN cases: each isolated, expected graceful rejection (no crash, board not corrupted)
        invalid_cases = [
            # (id, fen, mode) mode: 'board' = d only; 'go1' = also go depth 1, expect rejection/no phantom
            ("invalid-piece-x-lower", "x7/8/4k3/8/8/8/8/4K3 w - - 0 1", "board"),
            ("invalid-piece-X-upper", "4k3/8/8/8/8/8/8/X3K3 w - - 0 1", "board"),
            ("invalid-ep-z9", "4k3/8/8/3Pp3/8/8/8/4K2k w - z9 0 1", "go1"),
            ("invalid-side-x", "4k3/8/8/8/8/8/8/4K3 x - - 0 1", "board"),
            ("invalid-rank-9wide", "9/8/4k3/8/8/8/8/4K3 w - - 0 1", "board"),
            ("invalid-missing-fields", "4k3/8/8/8/8/8/8/4K3", "board"),
            ("invalid-empty-fen", "", "board"),
            ("invalid-halfmove-alpha", "4k3/8/8/8/8/8/8/4K3 w - - abc def", "board"),
            ("invalid-nokings-queen-go", "8/8/8/8/8/8/8/Q7 w - - 0 1", "go1"),
            ("invalid-no-kings-board", "8/8/8/8/8/8/8/8 w - - 0 1", "go1"),
        ]
        for cid, fen, mode in invalid_cases:
            cmds = []
            if fen:
                cmds.append(f"position fen {fen}")
            else:
                cmds.append("position fen")
            cmds.append("d")
            if mode == "go1":
                cmds.append("go depth 1")
            cmds.append("quit")
            rc, out, err, secs = run_uci_batch(GM_EXE, cmds, timeout=12)
            # Graceful rejection := rc==0 AND the `d` board is still the untouched startpos board
            # (the position in force before the invalid FEN). Any other board = silently accepted.
            rows = parse_board_rows(out)
            rejected = (rc == 0 and rows == board_rows_of_fen(START_FEN))
            phantom = False
            if cid == "invalid-piece-x-lower":
                # engine maps unknown letter via string.find() -> -1 -> black KING on a8 (observed in probes)
                phantom = bool(rows and rows[0].startswith("K"))
            crashed = (rc != 0)
            got_best = bestmove_of(out.splitlines()) if mode == "go1" else None
            is_fail = crashed or phantom or (not rejected)
            status = outcome(not is_fail, known_bug=3)
            exp_txt = "rejection: rc=0 and board unchanged (startpos)"
            act_txt = f"rc={rc} rejected={rejected} phantomPiece={phantom} bestmove={got_best} board={rows} out_tail={out[-240:]!r} err={err[:200]!r}"
            record(S, cid, f"invalid FEN ({cid}) graceful handling", status, exp_txt, act_txt,
                   detail=f"Section-1 bug#3 (no FEN validation). cmds={cmds}", known_bug=3, secs=secs)
        # phantom castling via UCI search (bestmove must never be a phantom castle)
        phantom_search = [
            ("phantom-castle-norook-go", "4k3/8/8/8/8/8/8/4K3 w K - 0 1", "e1g1"),
            ("phantom-castle-kingnothome-go", "4k3/8/8/8/8/8/4K3/7R w K - 0 1", "e1g1"),
        ]
        e2 = Engine(GM_EXE)
        try:
            e2.handshake()
            for cid, fen, badmv in phantom_search:
                e2.send(f"position fen {fen}")
                e2.send("go depth 2")
                lines, ok = e2.wait_for(lambda l: l.startswith("bestmove"), timeout=15)
                bm = bestmove_of(lines)
                crashed = (e2.poll() is not None and e2.poll() != 0)
                is_bad = crashed or (bm == badmv) or (not ok)
                sc = parse_score(lines)
                record(S, cid, f"phantom castling must not be played ({cid})", outcome(not is_bad, known_bug=4),
                       f"bestmove != {badmv}, no crash", f"bestmove={bm} score={sc} rc_poll={e2.poll()}",
                       detail=f"Section-1 bug#4. FEN={fen} go depth 2. cmd repro via UCI position/go.", known_bug=4)
        finally:
            e2.shutdown()

# ---------------------------------------------------------------- Suite 3: Zobrist (white-box)
def suite_zobrist(args):
    S = "zobrist"
    with suite_timer(S):
        rc, out, err, secs = build([CXX, "-O2", "-std=c++17", "-Wall", "-Wextra", "-o", str(ZOB_EXE), str(TESTS / "zobrist_test.cpp"), str(tb_obj(CXX))], timeout=300)
        if rc != 0:
            record(S, "zobrist-build", "build zobrist_test.cpp (includes gm.cpp with main renamed)", "FAIL",
                   "build ok", f"rc={rc}", detail=out + err[:2000], secs=secs)
            return
        record(S, "zobrist-build", "build zobrist_test.cpp (includes gm.cpp with main renamed)", "PASS", "build ok", "rc=0", secs=secs)
        games = args.zobrist_games
        rc, out, err, secs = run_cli(ZOB_EXE, [str(games), str(args.seed), "400"], timeout=900)
        (LOGS / "zobrist.log").write_text(out + "\n--- stderr ---\n" + err)
        mres = "RESULT PASS" in out
        record(S, f"zobrist-random-{games}games", f"incremental key == from-scratch key every ply over {games} seeded random games (seed={args.seed}); copy-make original-unchanged; half/castle/ep fields; FEN round-trip+replay per game",
               outcome(rc == 0 and mres), f"rc=0 RESULT PASS mismatches key=0 fields=0 copy=0 fen=0",
               f"rc={rc} RESULT {'PASS' if mres else 'FAIL'}",
               detail="\n".join([l for l in (out + err).splitlines() if any(k in l for k in ("random:", "counters:", "scripted:", "mismatches:", "MISMATCH", "FAIL"))][:20]),
               secs=secs)
        m = re.search(r"doublePushNoAdjacentEnemyPawn=(\d+)", out)
        m2 = re.search(r"doublePushes=(\d+)", out)
        if m and m2:
            record(S, "zobrist-ep-key-convention", "ep-square hashing convention (INFO)",
                   "INFO", "ep hash set only when e.p. capture is actually possible (common convention)",
                   f"engine hashes ep file on every double push: {m.group(1)}/{m2.group(1)} double pushes had NO adjacent enemy pawn yet ep key was set (recompute mirrors engine convention, so consistency PASSes; two positions differing only by an unplayable ep square get different keys - repetition detection can miss that identity)",
                   detail="Not counted as failure: incremental==recomputed holds under the engine's own convention (gm.cpp setFen/makeMove XOR zEp). Noted for repetition-detection semantics. The counted F9 regression case is zobrist-ep-unplayable-key below.")
        # F9 (report §3): EP square hashed only when an e.p. capture is possible.
        # Markers printed by checkEpHashConvention() in zobrist_test.cpp. NOTE:
        # known_bug=9 uses the §3 F-number (see suite_probes note).
        mu = re.search(r"^ep-unplayable-key-equal: (PASS|FAIL)\b(.*)$", out, re.M)
        mp = re.search(r"^ep-playable-key-differ: (PASS|FAIL)\b(.*)$", out, re.M)
        ep_ev = "; ".join(l for l in out.splitlines() if l.startswith("F9CHECK") or l.startswith("ep-"))
        if mu and mp:
            ep_ok = (mu.group(1) == "PASS" and mp.group(1) == "PASS")
            ep_act = f"unplayable={mu.group(1)}{mu.group(2).strip()} playable={mp.group(1)}{mp.group(2).strip()}"
        else:
            ep_ok = False
            ep_act = f"F9 markers missing (unplayable={bool(mu)} playable={bool(mp)})"
        record(S, "zobrist-ep-unplayable-key", "EP square hashed only when e.p. capture possible (report §3 F9)",
               outcome(ep_ok, known_bug=9), "unplayable-EP twin keys equal; playable-EP twin keys differ",
               ep_act,
               detail=f"F9: setFen()/makeMove() in src/position.h XOR zEp whenever ep>=0, even when no pawn can capture (missed TT hits/repetitions). Twin-key checks in zobrist_test.cpp via setFen and via makeMove double pushes (e2e4 unplayable, d7d5 playable by Pe5). Fixer must also update recomputeKey() in zobrist_test.cpp to the new convention. Evidence: {ep_ev}",
               known_bug=9, secs=secs)

# ---------------------------------------------------------------- Suite 4: draws
def suite_draws(args):
    S = "draws"
    with suite_timer(S):
        e = Engine(GM_EXE)
        try:
            e.handshake()
            def go(fen, depth, timeout=20):
                e.send(f"position fen {fen}"); e.send(f"go depth {depth}")
                lines, ok = e.wait_for(lambda l: l.startswith("bestmove"), timeout)
                return lines, ok, parse_score(lines), bestmove_of(lines)
            # repetition: root threefold is claimable in FIDE, not automatic; document engine behaviour (INFO)
            for cid, moves, label in [
                ("rep-twofold-root", "g1f3 g8f6 f3g1 f6g8", "twofold"),
                ("rep-threefold-root", "g1f3 g8f6 f3g1 f6g8 g1f3 g8f6 f3g1 f6g8", "threefold"),
            ]:
                e.send(f"position startpos moves {moves}"); e.send("go depth 3")
                lines, ok = e.wait_for(lambda l: l.startswith("bestmove"), 20)
                sc = parse_score(lines); bm = bestmove_of(lines)
                record(S, cid, f"knight-shuffle {label} at root, go depth 3 (FIDE threefold is claimable, not automatic)",
                       "INFO", "claimable draw (cp 0) if engine claims; playing on is also UCI-legal",
                       f"score={sc} bestmove={bm} (identical for twofold/threefold in probes: root repetition is not claimed; search repetition test in search() applies at ply>0 only, gm.cpp:420)",
                       detail=f"moves={moves}. Black-box limitation: no `d`/info field reports repetition count; console gameOver() repetition exists only in `play` mode (gm.cpp:591-592), unreachable from UCI without engine opponent moves.")
            # 50-move before mate: KNOWN-FAIL bug#2
            fen99 = "6k1/5ppp/8/8/8/8/8/4Q1K1 w - - 99 50"
            lines, ok, sc, bm = go(fen99, 3)
            record(S, "fifty-move-mate99", "mate-in-1 at halfmove=99 must score mate 1 (mate on move 100 halfmoves beats the 50-move claim)",
                   outcome(sc == ("mate", 1) and bm == "e1e8", known_bug=2),
                   "score mate 1, bestmove e1e8",
                   f"score={sc} bestmove={bm}",
                   detail=f"Section-1 bug#2: search() checks p.half>=100 at ply>0 (gm.cpp:419) before mate discovery, child after Qe8# has half=100 -> scored 0. FEN={fen99} go depth 3. Control (halfmove=0) passes in mate suite.",
                   known_bug=2)
            # stalemate + checkmate at root
            lines, ok, sc, bm = go("7k/5Q2/7K/8/8/8/8/8 b - - 0 1", 2)
            record(S, "stalemate-root", "stalemate position -> bestmove 0000, no mate/cp info claiming a win",
                   outcome(ok and bm == "0000" and sc is None), "bestmove 0000, no score lines",
                   f"bestmove={bm} score={sc} ok={ok}")
            lines, ok, sc, bm = go("rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3", 2)
            record(S, "checkmate-at-root", "checkmated side to move -> bestmove 0000",
                   outcome(ok and bm == "0000"), "bestmove 0000", f"bestmove={bm} ok={ok}")
            # insufficient material (final info score from side-to-move perspective)
            insuff = [
                ("insuff-KvK", "8/8/4k3/8/8/3K4/8/8 w - - 0 1", "cp0", True),
                ("insuff-KBvK", "8/8/4k3/8/8/3KB3/8/8 w - - 0 1", "cp0", True),
                ("insuff-KNvK", "8/8/4k3/8/8/3KN3/8/8 w - - 0 1", "cp0", True),
            ]
            for cid, fen, expct, strict in insuff:
                lines, ok, sc, bm = go(fen, 3)
                record(S, cid, f"insufficient material {cid} -> cp 0 (evaluate() <=1 minor heuristic, gm.cpp:313)",
                       outcome(sc == ("cp", 0)), "cp 0", f"score={sc} bestmove={bm}", detail=f"FEN={fen} go depth 3")
            # KNNvK: mate position exists with cooperation (FIDE not dead) -> INFO with actual
            lines, ok, sc, bm = go("8/8/4k3/8/8/3KNN2/8/8 w - - 0 1", 3)
            record(S, "insuff-KNNvK", "KNN vs K (INFO: not a FIDE dead position; engine evaluates material)",
                   "INFO", "non-zero material score expected (mate is reachable with help; python-chess is_insufficient_material()=False)",
                   f"score={sc} bestmove={bm}", detail="Engine has no KNN special case; evaluate() <=1-minor shortcut does not fire (2 minors).")
            # KBvKB same-colour bishops: FIDE dead (python-chess insufficient=True). PASS iff cp0 else INFO-documented.
            fen_same = "3b3k/8/8/8/8/8/8/2B1K3 w - - 0 1"  # Bd8 + Bc1, both dark squares
            fen_opp = "2b4k/8/8/8/8/8/8/2B1K3 w - - 0 1"   # Bc8 light vs Bc1 dark
            lines, ok, sc, bm = go(fen_same, 3)
            if HAVE_CHESS:
                b = chess.Board(fen_same)
                detail_same = f"python-chess status={b.status()} insufficient_material={b.is_insufficient_material()}"
            else:
                detail_same = "python-chess unavailable"
            record(S, "insuff-KBvKB-samecolour", "KB vs KB same-colour bishops (dead position) -> cp 0",
                   "PASS" if sc == ("cp", 0) else "INFO",
                   "cp 0 (dead draw)", f"score={sc} bestmove={bm}", detail=detail_same + f" FEN={fen_same}. If not cp0: engine lacks a dead-position detector beyond the <=1-minor shortcut; documented, not counted FAIL (pre-registered).")
            lines, ok, sc, bm = go(fen_opp, 3)
            record(S, "insuff-KBvKB-oppositecolour", "KB vs KB opposite-colour bishops (INFO)",
                   "INFO", "small material-equal score acceptable (not dead by python-chess: insufficient=False)",
                   f"score={sc} bestmove={bm}", detail=f"FEN={fen_opp} go depth 3")
            # legal KQvK winning score (contrast with illegal-position crash in fen suite)
            lines, ok, sc, bm = go("8/8/4k3/8/8/3K4/8/Q7 w - - 0 1", 3)
            win = ok and sc is not None and sc[0] == "cp" and sc[1] >= 500
            record(S, "kqvsk-winning", "legal KQ vs K (Qa1, black king NOT en prise) -> winning cp >= 500",
                   outcome(win), "cp >= 500", f"score={sc} bestmove={bm}",
                   detail="FEN=8/8/4k3/8/8/3K4/8/Q7 w - - 0 1 go depth 3. (The illegal variant with Qe3 aiming at Ke6 crashes search - see fen invalid-nokings / sanitizer ctz(0) evidence.)")
        finally:
            e.shutdown()

# ---------------------------------------------------------------- Suite 5: mates
MATES = [
    ("mate1-backrank", "6k1/5ppp/8/8/8/8/8/4Q1K1 w - - 0 1", 4, 1, ["e1e8"], "back-rank Qe8#"),
    ("mate1-scholar", "r1bqkbnr/pppp1ppp/2n5/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4", 4, 1, ["h5f7"], "Scholar's mate Qxf7#"),
    ("mate1-smothered", "6rk/6pp/7N/8/8/8/8/K7 w - - 0 1", 4, 1, ["h6f7"], "smothered Nf7# (own Rg8/pawns trap Kh8)"),
    ("mate1-fool-black", "rnbqkbnr/pppp1ppp/8/4p3/6P1/5P2/PPPPP2P/RNBQKBNR b KQkq - 0 2", 4, 1, ["d8h4"], "Fool's mate ...Qh4# (black to move)"),
    ("mate1-promotion", "6k1/P4ppp/8/8/8/8/8/4K3 w - - 0 1", 4, 1, ["a7a8q", "a7a8r"], "promotion mate a8=Q/R#"),
    ("mate2-deflection", "2rr2k1/5ppp/8/8/8/3Q4/8/3R2K1 w - - 0 1", 6, 2, ["d3d8"], "Qxd8+ deflection: Rcxd8 Rd8# (python-chess verified unique)"),
    ("mate2-philidor-smothered", "5rrk/6pp/4Q2N/8/8/8/8/K7 w - - 0 1", 6, 2, ["e6g8"], "Philidor smothered mate-in-2: Qxg8+ Rxg8 Nf7# (python-chess verified unique)"),
    ("mate3-triple-deflection", "2rr2k1/1n3ppp/8/Q7/8/3Q4/8/3R2K1 w - - 0 1", 8, 3, ["a5d8", "d3d8"], "triple deflection on d8 (Q/R/Q captures in some order, Nb7/Rc8 recapture) - Anastasia-style diversion family; python-chess verified mate-in-3, no mate<=2"),
]

def suite_mates(args):
    S = "mates"
    with suite_timer(S):
        e = Engine(GM_EXE)
        try:
            e.handshake()
            for cid, fen, depth, n, winning, label in MATES:
                if HAVE_CHESS:
                    st = chess.Board(fen).status()
                    if st != chess.STATUS_VALID:
                        record(S, cid, f"mate suite {label}", "SKIP", "valid FEN", f"python-chess status={st}")
                        continue
                e.send(f"position fen {fen}"); e.send(f"go depth {depth}")
                lines, ok = e.wait_for(lambda l: l.startswith("bestmove"), timeout=30)
                sc = parse_score(lines); bm = bestmove_of(lines)
                good = ok and sc == ("mate", n) and bm in winning
                record(S, cid, f"mate-in-{n}: {label} (go depth {depth})", outcome(good),
                       f"score mate {n}, bestmove in {winning}", f"score={sc} bestmove={bm}",
                       detail=f"FEN={fen}\nlast info: {[l for l in lines if l.startswith('info')][-1] if any(l.startswith('info') for l in lines) else 'none'}")
        finally:
            e.shutdown()

# ---------------------------------------------------------------- Suite 6: UCI robustness + fuzz
def suite_fuzz(args):
    S = "fuzz"
    with suite_timer(S):
        # --- directed UCI-limit cases (bugs #6/#7 + stop race), interactive ---
        e = Engine(GM_EXE)
        try:
            e.handshake()
            # go nodes ignored
            e.send("position startpos"); e.send("go nodes 100")
            lines, ok = e.wait_for(lambda l: l.startswith("bestmove"), timeout=3)
            last_nodes = None
            for l in lines:
                m = re.search(r"\bnodes\s+(\d+)", l)
                if m:
                    last_nodes = int(m.group(1))
            pre_best = ok
            t = time.time(); e.send("stop")
            lines2, ok2 = e.wait_for(lambda l: l.startswith("bestmove"), timeout=6)
            stop_secs = time.time() - t
            record(S, "go-nodes-ignored", "go nodes 100 must stop at ~100 nodes and return bestmove promptly",
                   outcome(pre_best and (last_nodes is not None and last_nodes <= 2000) or False, known_bug=7),
                   "bestmove within 3s with reported nodes ~<=100 (small overshoot tolerated to 2000)",
                   f"bestmove_within_3s={pre_best} last_reported_nodes={last_nodes} after-stop bestmove={bestmove_of(lines2)} stop_dt={stop_secs:.2f}s",
                   detail="Section-1 bug#7: UCI parser has no 'nodes' token (gm.cpp go handler). Sequence: position startpos / go nodes 100 / (3s) stop. Last info before stop shows nodes far beyond limit.",
                   known_bug=7)
            # go mate ignored (on startpos: a correct engine answers mate-1 search quickly)
            e.send("position startpos"); e.send("go mate 1")
            lines, ok = e.wait_for(lambda l: l.startswith("bestmove"), timeout=3)
            pre_best = ok
            last_depth = None
            for l in lines:
                m = re.search(r"\bdepth\s+(\d+)", l)
                if m:
                    last_depth = int(m.group(1))
            e.send("stop"); e.wait_for(lambda l: l.startswith("bestmove"), timeout=6)
            record(S, "go-mate-ignored", "go mate 1 on startpos must return promptly (no mate in 1 exists)",
                   outcome(pre_best, known_bug=7), "bestmove within 3s (mate-distance-limited search)",
                   f"bestmove_within_3s={pre_best} reached_depth={last_depth} in 3s (then stop rescued it)",
                   detail="Section-1 bug#7: no 'mate' token in go parser; engine searches to maxDepth=64 with softMs huge. Sequence: position startpos / go mate 1 / (3s) stop.",
                   known_bug=7)
            # ponder unsupported: must NOT emit bestmove before ponderhit/stop
            e.send("position startpos"); e.send("go ponder depth 2")
            lines, ok = e.wait_for(lambda l: l.startswith("bestmove"), timeout=3)
            bm_pre = bestmove_of(lines)
            if not ok:
                e.send("stop"); e.wait_for(lambda l: l.startswith("bestmove"), timeout=6)
            record(S, "go-ponder-unsupported", "go ponder must ponder (no bestmove until ponderhit/stop) and emit ponder move",
                   outcome(not ok, known_bug=6), "no bestmove within 3s pre-stop; bestmove+ponder after stop",
                   f"bestmove_before_any_ponderhit/stop={bm_pre}",
                   detail="Section-1 bug#6: 'ponder' token ignored (treated as plain go, gm.cpp go handler), immediate bestmove, no ponder move ever emitted.",
                   known_bug=6)
            # go depth 0 -> atoi 0 -> treated as unlimited (INFO: depth 0 is ill-formed UCI input)
            e.send("position startpos"); e.send("go depth 0")
            lines, ok = e.wait_for(lambda l: l.startswith("bestmove"), timeout=3)
            if not ok:
                e.send("stop"); e.wait_for(lambda l: l.startswith("bestmove"), timeout=6)
            record(S, "go-depth0-unbounded", "go depth 0 behaviour (INFO: ill-formed input; engine treats 0 as unlimited)",
                   "INFO", "ill-formed; acceptable behaviours: instant bestmove or unlimited-until-stop",
                   f"bestmove_within_3s={ok} reached infos={len(lines)}",
                   detail="go handler: maxDepth = depth ? depth : 64 (gm.cpp:653). Not counted pass/fail.")
        finally:
            rc = e.shutdown()
        # stop race: stop sent immediately after go (before search thread enters think() which resets stopFlag)
        race_results = []
        for trial in range(2):
            er = Engine(GM_EXE)
            try:
                er.handshake()
                er.send("position startpos"); er.send("go depth 30"); er.send("stop")  # immediate, no sleep
                lines, ok = er.wait_for(lambda l: l.startswith("bestmove"), timeout=6)
                race_results.append(ok)
            except Exception as ex:
                race_results.append(False)
            finally:
                er.shutdown(kill_after=1)
        record(S, "stop-immediate-race", "immediate `stop` right after `go` must promptly yield bestmove (UCI GUIs do this)",
               outcome(all(race_results)), "bestmove within 6s in both trials",
               f"bestmove_within_6s trials={race_results}",
               detail="NEW finding (not in Section-1 list): search thread's think() begins with stopFlag=false (gm.cpp:524); a stop processed between thread spawn and think() entry sets stopFlag=true + join(), then think() clears it and searches to depth 30 ignoring the stop; main thread blocks in join(). Deterministic when piped/inputs are already queued (observed 3/3 in probes). Fuzz loop below deliberately sleeps 0.8s before stop to avoid masking other cases with this race.")

        # --- long move list (bug#1) flagged separately, own subprocess ---
        cyc = ["g1f3", "g8f6", "f3g1", "f6g8"]
        moves2100 = " ".join(cyc[i % 4] for i in range(2100))
        rc, out, err, secs = run_uci_batch(GM_EXE, [f"position startpos moves {moves2100}", "isready", "quit"], timeout=20)
        record(S, "longlist-2100plies", "2100-ply UCI move list must be handled without memory corruption",
               outcome(rc == 0 and "readyok" in out, known_bug=1), "rc=0 + readyok",
               f"rc={rc} readyok={'readyok' in out} err={err[:160]!r} out_tail={out[-160:]!r}",
               detail="Section-1 bug#1: applyMove() pushes histKeys[histN++] unchecked (gm.cpp:572, array size 2048); 2040 plies OK in probes, 2050+ corrupts heap (rc 0xC0000374 STATUS_HEAP_CORRUPTION on exit). ASan signature in sanitizer suite.",
               known_bug=1, secs=secs)
        # --- Hash large-but-survivable (housekeeping round-2 redesign) ---
        # Formerly "hash-unclamped-huge" sent Hash 999999999, which the engine
        # clamps to 4096 MB and REALLY allocated (~4 GiB) merely to prove the
        # clamp. No test may allocate > ~1 GiB any more. Hash 1024 (1 GiB
        # table) proves a large resize stays responsive (readyok twice,
        # shrink back to 16, clean exit); it does NOT prove the [1,4096]
        # UCI clamp. That clamp is verified by code inspection of clampOpt
        # in src/uci.h only, and the F12 keep-old failure path is covered
        # white-box by tests/hash_probe.cpp (suite_probes) with no big
        # allocation. Bug-coverage argument: equal-or-better -- the old case
        # proved clamp+survive at the cost of a real 4 GiB allocation and
        # would flap on small-RAM hosts; the new pair proves responsiveness
        # at 1 GiB via UCI and the keep-old-on-throw path directly (sentinel
        # entry + ttMask consistency + search still works), which the old
        # case could not observe at all.
        rc, out, err, secs = run_uci_batch(GM_EXE, ["setoption name Hash value 1024", "isready", "setoption name Hash value 16", "isready", "quit"], timeout=30)
        record(S, "hash-large-1024-responsive", "setoption Hash 1024 (1 GiB table) stays responsive: readyok after resize and after shrink to 16, clean exit",
               outcome(rc == 0 and out.count("readyok") == 2), "rc=0 + readyok x2 (no test allocates > ~1 GiB; 4096 clamp NOT proven by this case)",
               f"rc={rc} readyok_count={out.count('readyok')} out={out[:120]!r} err={err[:200]!r}",
               detail="Housekeeping redesign of former hash-unclamped-huge (Section-1 bug#5: Hash 999999999 -> clamped 4096 MB real allocation -> bad_alloc terminate, pre-F12). NOT covered here: the UCI-string clamp to exactly 4096 (src/uci.h clampOpt(v, 1, 4096)) is verified by code inspection only -- no test allocates the clamped 4096 MB table. F12 ttResize keep-old-on-failure path: see white-box tests/hash_probe.cpp in suite_probes (absurd size refused instantly, old table kept, search works), no large allocation.",
               secs=secs)
        # --- randomised fuzz loop (fresh subprocess per iteration) ---
        seed = args.seed
        iters = args.fuzz_iters
        rng = random.Random(seed)
        malformed_fens = [
            "4k3/8/8/3Pp3/8/8/8/4K2k w - z9 0 1",
            "8/8/8/8/8/8/8/8 w - - 0 1",
            "x7/8/4k3/8/8/8/8/4K3 w - - 0 1",
            "4k3/8/8/8/8/8/8/4K3 w - - 99999999999999999999 1",
            "4k3/8/8/8/8/8/8/4K3",
            "garbage",
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1 moves e2e5 e9e9",
        ]
        failures = []
        malformed_failures = []
        transcript_path = LOGS / "fuzz_failures.log"
        with open(transcript_path, "w") as tf:
            for it in range(iters):
                irng = random.Random(seed * 1000003 + it)
                transcript = []
                outcome_txt = "OK"
                malformed_iter = False
                exe_rc = None
                e = None
                try:
                    e = Engine(GM_EXE)
                    def SND(s):
                        transcript.append(s); e.send(s)
                    SND("uci")
                    lns, okk = e.wait_for(lambda l: l == "uciok", 6)
                    if not okk:
                        outcome_txt = f"NO-UCI-OK rc={e.poll()}"
                        raise RuntimeError(outcome_txt)
                    SND("isready")
                    lns, okk = e.wait_for(lambda l: l == "readyok", 6)
                    if not okk:
                        outcome_txt = f"NO-READYOK rc={e.poll()}"
                        raise RuntimeError(outcome_txt)
                    mode = irng.random()
                    if mode < 0.18 and HAVE_CHESS:
                        malformed_iter = True
                        fen = irng.choice(malformed_fens)
                        SND(f"position fen {fen}")
                        e.drain(0.3)
                        SND("d"); e.drain(0.5)
                        transcript.append("(malformed-fen iteration: no go issued)")
                    else:
                        # valid position from a random python-chess playout (or startpos fallback)
                        if HAVE_CHESS:
                            b = chess.Board(); mvlist = []
                            for _ in range(irng.randint(0, 40)):
                                if b.is_game_over():
                                    break
                                m = irng.choice(list(b.legal_moves)); mvlist.append(m.uci()); b.push(m)
                            k = irng.randint(0, len(mvlist)) if mvlist else 0
                            b2 = chess.Board()
                            for u in mvlist[:k]:
                                b2.push_uci(u)
                            if irng.random() < 0.5:
                                cmd = "position startpos" + ((" moves " + " ".join(mvlist[:k])) if k else "")
                            else:
                                cmd = f"position fen {b2.fen()}" + ((" moves " + " ".join(mvlist[k:])) if len(mvlist) > k else "")
                            if irng.random() < 0.15:
                                cmd += " x9x9"  # illegal move token: engine must stop applying, not crash
                            SND(cmd)
                        else:
                            SND("position startpos moves e2e4 e7e5 g1f3")
                        # 1-3 benign commands
                        for _ in range(irng.randint(1, 3)):
                            c = irng.random()
                            if c < 0.3:
                                SND("d"); e.drain(0.4)
                            elif c < 0.5:
                                SND("isready"); e.wait_for(lambda l: l == "readyok", 5)
                            elif c < 0.65:
                                SND(f"setoption name Hash value {irng.choice(['0','-1','abc','1','16','128'])}")
                                SND("isready"); e.wait_for(lambda l: l == "readyok", 5)
                            elif c < 0.8:
                                SND(irng.choice(["foobar hello", "", "dumps", "position", "go banana-notused"]))
                                e.drain(0.2)
                            else:
                                SND("ucinewgame")
                        # one go (bounded mostly; unbounded/ponder with delayed stop to avoid stop-race masking)
                        g = irng.random()
                        if g < 0.65:
                            SND(f"go depth {irng.choice([1,2,2,3])}")
                            lns, okk = e.wait_for(lambda l: l.startswith("bestmove"), 12)
                            if not okk:
                                outcome_txt = f"GO-TIMEOUT rc={e.poll()}"
                        elif g < 0.85:
                            SND("go movetime 120")
                            lns, okk = e.wait_for(lambda l: l.startswith("bestmove"), 12)
                            if not okk:
                                outcome_txt = f"MOVETIME-TIMEOUT rc={e.poll()}"
                        else:
                            SND(irng.choice(["go ponder depth 2", "go infinite", "go depth 2"]))
                            time.sleep(0.8)
                            drained = e.drain(0.2)
                            if bestmove_of(drained) is not None:
                                okk = True  # bounded/ponder search already finished; drain consumed the line
                            else:
                                SND("stop")
                                lns, okk = e.wait_for(lambda l: l.startswith("bestmove"), 8)
                            if not okk:
                                outcome_txt = f"STOP-NO-BESTMOVE rc={e.poll()}"
                    if outcome_txt == "OK":
                        if e.poll() is None:
                            SND("isready")
                            lns, okk = e.wait_for(lambda l: l == "readyok", 6)
                            if not okk:
                                outcome_txt = f"POST-READYOK-FAIL rc={e.poll()}"
                    exe_rc = e.shutdown(kill_after=2) if e else None
                    if outcome_txt == "OK" and exe_rc not in (0, None):
                        outcome_txt = f"CRASH-ON-EXIT rc={exe_rc}"
                except Exception as ex:
                    outcome_txt = f"EXC {ex!r} rc={e.poll() if e else '?'}"
                    try:
                        exe_rc = e.shutdown(kill_after=1) if e else None
                    except Exception:
                        pass
                if outcome_txt != "OK":
                    (malformed_failures if malformed_iter else failures).append((it, outcome_txt))
                    tf.write(f"\n=== fuzz iter {it} seed={seed} irng_seed={seed*1000003+it} outcome={outcome_txt} rc={exe_rc}\n")
                    for s in transcript:
                        tf.write(f">> {s}\n")
                    tf.flush()
                if (it + 1) % 25 == 0:
                    print(f"[fuzz] {it+1}/{iters} iterations, failures so far: {len(failures)}", flush=True)
        all_fail = failures + malformed_failures
        fuzz_status = outcome(len(failures) == 0, known_bug=3 if malformed_failures else None)
        record(S, f"fuzz-random-{iters}", f"seeded random UCI fuzz: {iters} fresh-subprocess iterations (seed={seed}); valid positions+moves, malformed FENs (no-go), benign/malformed commands, bounded/unbounded go with delayed stop; crashes/hangs/nonzero exits recorded with transcripts",
               fuzz_status,
               "all iterations OK (readyok/uciok honoured, bestmove after go/stop, rc=0 on quit)",
               f"{iters - len(all_fail)}/{iters} OK; valid-mode failures={failures[:10]} malformed-FEN failures={malformed_failures[:10]}",
               detail=f"Valid-mode failures are NEW engine failures; malformed-FEN failures map to Section-1 bug#3 (no FEN validation). Transcripts appended to {transcript_path}. Reproduce iteration i with irng seed {seed}*1000003+i by re-running driver with same --seed/--fuzz-iters (deterministic generation; engine timing may vary).",
               known_bug=3 if (malformed_failures and not failures) else None)

# ---------------------------------------------------------------- Suite 6b: white-box probes (F2/F5/F10/F12)
def suite_probes(args):
    # White-box probes (#include "../gm.cpp" with main renamed, like zobrist_test).
    # NOTE on known_bug numbers in this suite: they use report.md §3 F-numbers
    # (F2=2, F5=5, F10=10, F12=12), unlike older suites whose numbers are Section-1
    # finding numbers. The desc/detail of each case states the §3 F-id.
    S = "probes"
    with suite_timer(S):
        rc, out, err, secs = build([CXX, "-O2", "-std=c++17", "-Wall", "-Wextra", "-o", str(QPROBE_EXE), str(TESTS / "qsearch_probe.cpp"), str(tb_obj(CXX))], timeout=300)
        if rc != 0:
            record(S, "qsearch-probe-build", "build qsearch_probe.cpp (F2/F10 white-box)", "FAIL",
                   "build ok", f"rc={rc}", detail=out + err[:2000], secs=secs)
            return
        record(S, "qsearch-probe-build", "build qsearch_probe.cpp (F2/F10 white-box)", "PASS", "build ok", "rc=0", secs=secs)
        rc, out, err, secs = run_cli(QPROBE_EXE, [], timeout=120)
        (LOGS / "qsearch_probe.log").write_text(out + "\n--- stderr ---\n" + err)
        ev = "; ".join(l for l in out.splitlines() if l.startswith("evidence") or l.startswith("qsearch-"))
        m = re.search(r"^qsearch-halfmove-draw: (PASS|FAIL)\b(.*)$", out, re.M)
        grp = m.group(2).strip() if m else "marker missing"
        ok = bool(m and m.group(1) == "PASS")
        record(S, "qsearch-halfmove-draw", "qsearch scores halfmove>=100 descendants as draw 0, mate-at-100 stays mate (report §3 F2)",
               outcome(ok, known_bug=2), "marker PASS (half100=0, half99-in-check-evasion=0, mated-at-100=-MATE+1)",
               f"marker={'PASS' if ok else 'FAIL'} {grp}",
               detail=f"F2: qsearch() in src/search.h has no halfmove test (search() does). Probe calls qsearch at ply=1: report repro 'k7/8/8/8/4N3/8/8/4K2R b - - 100 60' and an in-check quiet-evasion crossing 99->100. The mated-at-100 sub-check guards against a blind entry-return-0 fix (legal==0 mate test must precede the half test, as in search()). Evidence: {ev}\n{out}\n{err[:500]}",
               known_bug=2, secs=secs)
        m = re.search(r"^qsearch-knightpromo-mate: (PASS|FAIL)\b(.*)$", out, re.M)
        grp = m.group(2).strip() if m else "marker missing"
        ok = bool(m and m.group(1) == "PASS")
        record(S, "qsearch-knightpromo-mate", "qsearch generates knight underpromotion (mate) not queen-only (report §3 F10)",
               outcome(ok, known_bug=10), "marker PASS (root qsearch >=30000 mate-ish via b7b8=N#; queen line is not mate)",
               f"marker={'PASS' if ok else 'FAIL'} {grp}",
               detail=f"F10: genMoves(caps=true) in src/position.h generates queen promotions only. Position 8/pP6/k1K5/b7/8/8/8/8 w (python-chess verified b7b8=N checkmate, b7b8=Q not mate/stalemate): main search() finds the mate, qsearch at the horizon misevaluates. Evidence: {ev}\n{out}\n{err[:500]}",
               known_bug=10, secs=secs)
        rc, out, err, secs = build([CXX, "-O2", "-std=c++17", "-Wall", "-Wextra", "-o", str(QUIET_EXE), str(TESTS / "quietlist_probe.cpp"), str(tb_obj(CXX))], timeout=300)
        if rc != 0:
            record(S, "quietlist-probe-build", "build quietlist_probe.cpp (F5 white-box)", "FAIL",
                   "build ok", f"rc={rc}", detail=out + err[:2000], secs=secs)
            return
        record(S, "quietlist-probe-build", "build quietlist_probe.cpp (F5 white-box)", "PASS", "build ok", "rc=0", secs=secs)
        rc, out, err, secs = run_cli(QUIET_EXE, [], timeout=120)
        (LOGS / "quietlist_probe.log").write_text(out + "\n--- stderr ---\n" + err)
        ev = "; ".join(l for l in out.splitlines() if l.startswith("evidence") or l.startswith("quietlist-"))
        m = re.search(r"^quietlist-cutoff-bonus: (PASS|FAIL|INCONCLUSIVE)\b(.*)$", out, re.M)
        grp = m.group(2).strip() if m else "marker missing"
        verdict = m.group(1) if m else "INCONCLUSIVE"
        if verdict == "PASS":
            status, kb = "PASS", 5
        elif verdict == "FAIL":
            status, kb = outcome(False, known_bug=5), 5
        else:  # probe precondition broken - harness/probe failure, not the engine bug verdict
            status, kb = "FAIL", None
        record(S, "quietlist-cutoff-bonus", "beta-cutoff by 65th+ searched quiet receives history bonus (report §3 F5)",
               status, "marker PASS (cutoff quiet searched past index 64 gets history bonus > 0)",
               f"marker={verdict} {grp}",
               detail=f"F5: quietList[64] cap in src/search.h search() - cutoff quiets beyond the first 64 searched get no bonus while earlier quiets are penalized. Probe seeds history to force a PV depth-1 cutoff on the 72nd searched quiet in '4k3/8/8/8/8/8/QQQ5/4K2Q w' and inspects history[]. Evidence: {ev}\n{out}\n{err[:500]}",
               known_bug=kb, secs=secs)
        # --- hash probe (F12 ttResize failure path, no big allocation) ---
        rc, out, err, secs = build([CXX, "-O2", "-std=c++17", "-Wall", "-Wextra", "-o", str(HASH_EXE), str(TESTS / "hash_probe.cpp"), str(tb_obj(CXX))], timeout=300)
        if rc != 0:
            record(S, "hash-probe-build", "build hash_probe.cpp (F12 white-box)", "FAIL",
                   "build ok", f"rc={rc}", detail=out + err[:2000], secs=secs)
            return
        record(S, "hash-probe-build", "build hash_probe.cpp (F12 white-box)", "PASS", "build ok", "rc=0", secs=secs)
        rc, out, err, secs = run_cli(HASH_EXE, [], timeout=120)
        (LOGS / "hash_probe.log").write_text(out + "\n--- stderr ---\n" + err)
        ev = "; ".join(l for l in out.splitlines() if l.startswith("evidence") or l.startswith("hash-"))
        m = re.search(r"^hash-absurd-keeps-old: (PASS|FAIL)\b(.*)$", out, re.M)
        grp = m.group(2).strip() if m else "marker missing"
        ok = bool(m and m.group(1) == "PASS")
        record(S, "hash-absurd-keeps-old", "ttResize with absurd size (allocator refuses instantly, no large allocation) keeps old tt size/ttMask/contents and search still works (report §3 F12)",
               outcome(ok, known_bug=12), "marker PASS (1<<42 MB refused instantly; size/mask/sentinel unchanged; legal bestmove after)",
               f"marker={'PASS' if ok else 'FAIL'} {grp}",
               detail=f"F12: ttResize() in src/search.h builds-then-swaps and must keep the old tt/ttMask on allocation failure. Probe ttResize(128), plants a sentinel TT entry, calls ttResize((size_t)1<<42) -- vector refuses beyond max_size() instantly (0 ms observed), no 4 GiB touch -- then asserts size/mask/sentinel unchanged and a depth-3 search returns a legal bestmove. NOT covered: the UCI-string clamp to exactly 4096 (src/uci.h clampOpt(v, 1, 4096)) is verified by code inspection only; no test allocates the clamped 4096 MB table. Evidence: {ev}\n{out}\n{err[:500]}",
               known_bug=12, secs=secs)
        m = re.search(r"^hash-shrink-restore: (PASS|FAIL)\b(.*)$", out, re.M)
        grp = m.group(2).strip() if m else "marker missing"
        ok = bool(m and m.group(1) == "PASS")
        record(S, "hash-shrink-restore", "ttResize(1) shrinks to minimal consistent table (search works) and ttResize(128) restores a fresh table (report §3 F12)",
               outcome(ok, known_bug=12), "marker PASS (1 MiB table consistent + legal search; 128 MiB restored, sentinel slot rezeroed, legal search)",
               f"marker={'PASS' if ok else 'FAIL'} {grp}",
               detail=f"F12 companion: after the absurd-size failure, probe shrinks via ttResize(1) (power-of-two entries, ttMask=size-1, <=1 MiB) and searches, then ttResize(128) restores the original size/mask with a fresh zeroed table and searches again. NOT covered: UCI-string clamp to exactly 4096 remains code-inspection only (src/uci.h clampOpt). Evidence: {ev}\n{out}\n{err[:500]}",
               known_bug=12, secs=secs)
        # --- IIR probe (R12 corrected PV-tier gating, spec05 Item B) ---
        rc, out, err, secs = build([CXX, "-O2", "-std=c++17", "-Wall", "-Wextra", "-o", str(IIRPROBE_EXE), str(TESTS / "iir_probe.cpp"), str(tb_obj(CXX))], timeout=300)
        if rc != 0:
            record(S, "iir-probe-build", "build iir_probe.cpp (R12 IIR gating white-box)", "FAIL",
                   "build ok", f"rc={rc}", detail=out + err[:2000], secs=secs)
            return
        record(S, "iir-probe-build", "build iir_probe.cpp (R12 IIR gating white-box)", "PASS", "build ok", "rc=0", secs=secs)
        rc, out, err, secs = run_cli(IIRPROBE_EXE, [], timeout=120)
        (LOGS / "iir_probe.log").write_text(out + "\n--- stderr ---\n" + err)
        ev = "; ".join(l for l in out.splitlines() if l.startswith("evidence") or l.startswith("iir-"))
        for cid, marker, desc, exp in [
            ("iir-gating-helper", "iir-gating-helper", "iirEligible all-combos (enabled x pv x ttMove x chk x ply x depth vs spec05 tier-1 table)", "marker PASS (checked=144 mismatches=0)"),
            ("iir-gating-behaviour", "iir-gating-behaviour", "real search(): PV/no-TT/ply>0 fires (fewer nodes); non-PV (IIRNonPV=1), root ply0, TT-move-present, and in-check nodes are node-identical ON vs OFF", "marker PASS (cases A-E all 1)"),
        ]:
            m = re.search(rf"^{marker}: (PASS|FAIL)\b(.*)$", out, re.M)
            grp = m.group(2).strip() if m else "marker missing"
            ok = bool(m and m.group(1) == "PASS")
            record(S, cid, desc, outcome(ok), exp,
                   f"marker={'PASS' if ok else 'FAIL'} {grp}",
                   detail=f"R12: iirEligible() in src/search.h is the corrected gate (PV tier only, ply>0, ttMove==0, !chk, depth>=IIRDepth); optIIRNonPV deprecated-inert. Behavioural cases isolate the node under test via optIIRDepth==call depth. Evidence: {ev}\n{out}\n{err[:500]}",
                   secs=secs)

# ---------------------------------------------------------------- Suite 7: sanitizers
def find_clang():
    searched = []
    w = shutil.which("clang++")
    if w:
        return w, [f"PATH: {w}"]
    cands = [
        r"C:\Program Files\LLVM\bin\clang++.exe",
        r"C:\Program Files (x86)\LLVM\bin\clang++.exe",
        str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "LLVM" / "bin" / "clang++.exe"),
        str(Path(os.environ.get("USERPROFILE", "")) / "scoop" / "shims" / "clang++.exe"),
        r"C:\ProgramData\chocolatey\bin\clang++.exe",
        r"C:\msys64\mingw64\bin\clang++.exe",
        r"C:\msys64\ucrt64\bin\clang++.exe",
        r"C:\msys64\clang64\bin\clang++.exe",
    ]
    for c in cands:
        searched.append(c)
        if c and Path(c).exists():
            return c, searched
    for pat in (r"C:\msys64\*\bin\clang++.exe", r"C:\tools\*\bin\clang++.exe"):
        for hit in glob.glob(pat):
            searched.append(hit)
            return hit, searched
    return None, searched

def suite_sanitizers(args):
    S = "sanitizers"
    with suite_timer(S):
        notes = []
        # GCC attempts (measured)
        for label, san in [("gcc-asan-ubsan", "address,undefined"), ("gcc-tsan", "thread")]:
            exe = BIN / f"gm_san_{label}.exe"
            rc, out, err, secs = build([CXX, "-O1", "-std=c++17", f"-fsanitize={san}", "-o", str(exe), str(ROOT / "gm.cpp"), str(tb_obj(CXX))], timeout=180)
            sig = "; ".join([l for l in err.splitlines() if "cannot find" in l or "error" in l][:2])
            if rc == 0:
                record(S, label, f"{CXX} -fsanitize={san} build", "PASS", "build ok", "rc=0 (unexpected: sanitizer libs present)",
                       detail=err[:500], secs=secs)
            else:
                record(S, label, f"{CXX} -fsanitize={san} build attempt", "INFO",
                       "build ok if sanitizer libs installed", f"rc={rc} UNAVAILABLE: {sig}",
                       detail=f"Exact command: {CXX} -O1 -std=c++17 -fsanitize={san} -o <out> gm.cpp\nstderr: {err[:1200]}", secs=secs)
        # GCC _GLIBCXX_DEBUG + stack protector (whatever is possible locally)
        dbg_exe = BIN / "gm_glibcxx_debug.exe"
        rc, out, err, secs = build([CXX, "-O0", "-g", "-std=c++17", "-D_GLIBCXX_DEBUG", "-o", str(dbg_exe), str(ROOT / "gm.cpp"), str(tb_obj(CXX))], timeout=300)
        if rc == 0:
            rc2, out2, err2, s2 = run_cli(dbg_exe, ["perft", "3", KIWIPETE], timeout=120)
            ok = rc2 == 0 and "97862" in out2
            record(S, "gcc-glibcxx-debug", "_GLIBCXX_DEBUG build + perft3 kiwipete", outcome(ok),
                   "rc=0 perft=97862", f"rc={rc2} out={out2.strip()!r} err={err2[:300]!r}", secs=secs + s2)
        else:
            record(S, "gcc-glibcxx-debug", "_GLIBCXX_DEBUG build attempt", "INFO", "build ok if libstdc++dbg present",
                   f"rc={rc} err={err[:600]!r}", detail=err[:1500], secs=secs)
        sp_exe = BIN / "gm_stackprotector.exe"
        rc, out, err, secs = build([CXX, "-O2", "-std=c++17", "-fstack-protector-strong", "-o", str(sp_exe), str(ROOT / "gm.cpp"), str(tb_obj(CXX))], timeout=300)
        if rc == 0:
            rc2, out2, err2, s2 = run_cli(sp_exe, ["perft", "4", START_FEN], timeout=120)
            record(S, "gcc-stack-protector", "-fstack-protector-strong build + perft4 startpos", outcome(rc2 == 0 and "197281" in out2),
                   "rc=0 perft=197281", f"rc={rc2} out={out2.strip()!r} err={err2[:200]!r}", secs=secs + s2)
        else:
            record(S, "gcc-stack-protector", "-fstack-protector-strong build attempt", "INFO", "build ok", f"rc={rc} err={err[:400]!r}", secs=secs)
        # Clang discovery (thorough: PATH, LLVM installs, scoop/choco, MSYS2) — Section 1 looked only at PATH.
        clang, searched = find_clang()
        if not clang:
            record(S, "clang-discovery", "search for Clang (PATH, LLVM dirs, scoop/choco shims, MSYS2)", "SKIP",
                   "clang++ found", "not found", detail="Searched:\n" + "\n".join(searched))
            record(S, "tsan-predicted", "TSan prediction (clang also unavailable)", "INFO",
                   "predicted analysis", "see detail", detail="Without any TSan-capable toolchain, TSan analysis remains PREDICTED only (see tsan-predicted case in a run where the toolchain search is logged).")
            return
        record(S, "clang-discovery", "Clang found off-PATH (Section 1 checked PATH only and reported unavailable)",
               "PASS", "clang++ located", clang, detail="Searched:\n" + "\n".join(searched))
        rcv, outv, errv, _ = run_cli(clang, ["--version"], timeout=30)
        ver = (outv + errv).splitlines()[0] if (outv + errv) else "?"
        # TSan attempt (expected unsupported on windows-msvc)
        rc, out, err, secs = build([clang, "-O1", "-std=c++17", "-fsanitize=thread", "-o", str(BIN / "gm_tsan_clang.exe"), str(ROOT / "gm.cpp"), str(tb_obj(clang))], timeout=180)
        sig = "; ".join([l for l in (out + err).splitlines() if "error" in l][:2])
        record(S, "clang-tsan-attempt", "Clang -fsanitize=thread build attempt (Windows target)", "INFO",
               "builds if TSan supported on target", f"rc={rc} {sig if rc!=0 else 'built (unexpected)'}",
               detail=f"Exact: \"{clang}\" -O1 -std=c++17 -fsanitize=thread -o gm_tsan_clang.exe gm.cpp\n{(out+err)[:1200]}", secs=secs)
        # ASan+UBSan build (windows-msvc target; VS BuildTools STL found by clang driver)
        asan_exe = BIN / ("gm_asanubsan_clang.exe" if os.name == "nt" else "gm_asanubsan_clang")
        rc, out, err, secs = build([clang, "-O1", "-std=c++17", "-fsanitize=address,undefined", "-o", str(asan_exe), str(ROOT / "gm.cpp"), str(tb_obj(clang))], timeout=300)
        if rc != 0:
            record(S, "clang-asanubsan-build", "Clang ASan+UBSan build", "INFO", "build ok on windows-msvc target with VS STL",
                   f"rc={rc} err={(out+err)[:800]!r}", detail=f"clang={ver}\n{(out+err)[:2000]}", secs=secs)
            return
        record(S, "clang-asanubsan-build", f"Clang ASan+UBSan build ({ver})", "PASS", "build ok", "rc=0", secs=secs)
        # ASan runtime DLL must sit beside the exe (clang_rt.asan_dynamic-*.dll not on PATH)
        dlls = glob.glob(str(Path(clang).parent.parent / "lib" / "clang" / "*" / "lib" / "windows" / "clang_rt.asan_dynamic-*.dll"))
        for d in dlls:
            shutil.copy(d, BIN / Path(d).name)
        # clean runs
        rc, out, err, secs = run_cli(asan_exe, ["perft", "4", START_FEN], timeout=120)
        record(S, "asan-clean-perft4", "ASan+UBSan perft4 startpos clean (no sanitizer diagnostics)",
               outcome(rc == 0 and "197281" in out and "runtime error" not in err and "AddressSanitizer" not in err),
               "rc=0 perft=197281 stderr clean", f"rc={rc} out={out.strip()!r} err_head={err[:300]!r}", secs=secs)
        # ASan zobrist test build + run (small)
        zob_asan = BIN / ("zobrist_test_asan.exe" if os.name == "nt" else "zobrist_test_asan")
        rc, out, err, secs = build([clang, "-O1", "-std=c++17", "-fsanitize=address,undefined", "-o", str(zob_asan), str(TESTS / "zobrist_test.cpp"), str(tb_obj(clang))], timeout=300)
        if rc == 0:
            rc2, out2, err2, s2 = run_cli(zob_asan, ["2000", str(args.seed), "400"], timeout=600)
            clean = ("runtime error" not in err2 and "AddressSanitizer" not in err2 and rc2 == 0 and "RESULT PASS" in out2)
            record(S, "asan-clean-zobrist2000", "ASan+UBSan zobrist_test 2000 games clean on legal playouts",
                   outcome(clean), "rc=0 RESULT PASS, no sanitizer diagnostics",
                   f"rc={rc2} out_tail={out2.strip().splitlines()[-1] if out2.strip() else ''!r} err_head={err2[:300]!r}",
                   detail="\n".join([l for l in out2.splitlines() if "mismatches" in l or "random:" in l]), secs=secs + s2)
        else:
            record(S, "asan-clean-zobrist2000", "ASan zobrist build", "INFO", "build ok", f"rc={rc} err={err[:800]!r}", secs=secs)
        # detection cases: sanitizer MUST report the known bugs (PASS = detection works & signature recorded)
        def asan_case(cid, desc, mode, args_or_cmds, needles, bug):
            if mode == "cli":
                rc, out, err, secs = run_cli(asan_exe, args_or_cmds, timeout=60)
            else:
                rc, out, err, secs = run_uci_batch(asan_exe, args_or_cmds, timeout=60)
            found = all(n in err for n in needles)
            first = ""
            for l in err.splitlines():
                if "runtime error" in l or "ERROR: AddressSanitizer" in l or "SUMMARY" in l:
                    first += l.strip() + " ;; "
                    if len(first) > 600:
                        break
            record(S, cid, desc + " [detection]", outcome(found), f"stderr contains {needles}",
                   f"rc={rc} found={found} signature: {first} err_head={err[:400]!r}",
                   detail=f"Engine bug#{bug} (plain-build counterpart case in its own suite). err first lines:\n" + "\n".join(err.splitlines()[:12]),
                   secs=secs)
        cyc = ["g1f3", "g8f6", "f3g1", "f6g8"]
        # F6 (report §3): S7 fixed the histKeys[2048] overflow (array now 8192 in
        # src/search.h + window-drop guard in src/uci.h applyMove), so the 2100-ply
        # move list must PASS clean - no sanitizer diagnostic, engine still responsive.
        rc, out, err, secs = run_uci_batch(
            asan_exe, [f"position startpos moves {' '.join(cyc[i%4] for i in range(2100))}", "isready", "quit"], timeout=60)
        hist_clean = (rc == 0 and "readyok" in out and "AddressSanitizer" not in err
                      and "runtime error" not in err and "histKeys" not in err)
        record(S, "asan-detect-histkeys-overflow",
               "histKeys guard on 2100-ply move list (F6: S7-fixed, must pass clean)",
               outcome(hist_clean), "rc=0 + readyok, stderr clean (no AddressSanitizer/histKeys diagnostic)",
               f"rc={rc} readyok={'readyok' in out} err_head={err[:400]!r}",
               detail="F6 (report §3 P1): expectation flipped from the pre-S7 histKeys[2048] overflow detection to the fixed behaviour. Guard: histKeys[8192] (src/search.h) + window-drop in applyMove() (src/uci.h). Plain-build counterpart: longlist-2100plies in fuzz suite. Repro: ASan exe, 'position startpos moves <2100 knight shuffles>', isready, quit.",
               secs=secs)
        # Phase-1 (F4/F7 fixes): the three former detection cases must now PASS
        # clean - phantom castling is blocked in genMoves (F4) and kingless /
        # invalid-EP FENs degrade to startpos in setFen (F7), so no sanitizer
        # diagnostic may appear. Same flip pattern as F6 histkeys above.
        def asan_clean(cid, desc, mode, args, out_needle, detail):
            if mode == "cli":
                rc, out, err, secs = run_cli(asan_exe, args, timeout=60)
            else:
                rc, out, err, secs = run_uci_batch(asan_exe, args, timeout=60)
            clean = (rc == 0 and out_needle in out and "AddressSanitizer" not in err
                     and "runtime error" not in err)
            record(S, cid, desc + " (fixed: must pass clean under ASan+UBSan)",
                   outcome(clean), f"rc=0, stdout contains {out_needle!r}, stderr clean",
                   f"rc={rc} out={out.strip()[:200]!r} err_head={err[:300]!r}",
                   detail=detail, secs=secs)
        asan_clean("asan-detect-phantom-castle-oob", "phantom castling with king not on e1 (was bb[12] OOB write, bug#4/F4)",
                   "cli", ["perft", "2", "4k3/8/8/8/8/8/4K3/7R w K - 0 1"],
                   "perft = 101",
                   "F4: castling requires king-on-home + rook-on-corner in genMoves (src/position.h), and F7 validation keeps the FEN parseable, so perft equals the no-castling-rights control (101). Previously: UBSan 'index 12 out of bounds' at delPiece from a phantom castle in makeMove.")
        asan_clean("asan-detect-noking-ctz0", "search with no kings (was ctz(0) UB, bug#3/F7)",
                   "uci", ["position fen 8/8/8/8/8/8/8/Q7 w - - 0 1", "go depth 1"],
                   "bestmove",
                   "F7: kingless FEN fails strict validation (exactly one king/side) and degrades to startpos, so `go depth 1` emits a legal bestmove instead of ctzll(0)/pawnAtt[64] UB in search.")
        asan_clean("asan-detect-ep-shift89", "invalid ep square z9 (was shift exponent 89 UB, bug#3/F7)",
                   "cli", ["perft", "2", "4k3/8/8/3Pp3/8/8/8/4K2k w - z9 0 1"],
                   "perft = 400",
                   "F7: EP token 'z9' fails file/rank validation and the whole FEN degrades to startpos, so perft 2 = 400. Previously: UBSan shift exponent 89 at bit().")
        # TSan predicted analysis (NOT measured)
        record(S, "tsan-predicted", "TSan: PREDICTED (not measured) shared-global analysis", "INFO",
               "measured TSan report", "UNAVAILABLE on this host: GCC libtsan missing (above) and Clang: '-fsanitize=thread unsupported for target x86_64-pc-windows-msvc' (above). Prediction follows.",
               detail=(
                   "PREDICTED races if built on Linux with TSan:\n"
                   "- tt (vector<TTE>): search thread reads/writes entries on every node; main thread only touches it via ttResize/setoption/ucinewgame AFTER stopSearch() joins the search thread (gm.cpp:632,636) -> serialized by join, predicted NO race.\n"
                   "- pvTable/pvLen, killers, history, nodes: written/read only inside think()/search() = the search thread itself; ucinewgame's history memset is after join -> predicted NO race.\n"
                   "- histKeys/histN: main thread writes in position/resetHist/applyMove; search thread pushes/pops during search. Position/setoption/ucinewgame handlers join first, BUT the `d` handler does NOT stop the search (it reads gamePos, which the search thread never writes - it works on a copy `root`). Predicted NO race on histKeys via UCI handlers as written.\n"
                   "- gamePos: main thread only (position writes, go copies it by value into the thread lambda, d reads it) -> predicted NO race.\n"
                   "- softMs/hardMs/maxDepth/t0: main thread writes them in the go handler before thread creation (happens-before), search reads them after -> predicted NO race.\n"
                   "- stopFlag is std::atomic<bool> -> no data race, BUT there is a LOGIC race TSan cannot flag: think() resets stopFlag=false at entry (gm.cpp:524); an immediate stop sets it true and joins, then think() clears it and searches on (measured deterministically in fuzz stop-immediate-race case).\n"
                   "- printf() from search thread (info lines) concurrent with main-thread printf (readyok/board): libc-generic, TSan typically silent; at most line interleaving.\n"
                   "VERDICT (predicted): TSan would most likely report CLEAN on this codebase; the real concurrency defect is the stopFlag logic race, which is atomic and therefore invisible to TSan. Do not quote this as measured."))

# ---------------------------------------------------------------- driver
def main():
    ap = argparse.ArgumentParser(description="Section-2 test harness for gm.cpp")
    ap.add_argument("--quick", action="store_true", help="smoke run: shallow perft, 1000 zobrist games, 40 fuzz iters")
    ap.add_argument("--suites", default="perft,fen,zobrist,draws,mates,probes,fuzz,sanitizers", help="comma list")
    ap.add_argument("--zobrist-games", type=int, default=None)
    ap.add_argument("--fuzz-iters", type=int, default=None)
    ap.add_argument("--seed", type=int, default=424242, help="seed for zobrist playouts and fuzz generation (default 424242)")
    ap.add_argument("--skip-sanitizers", action="store_true")
    args = ap.parse_args()
    if args.zobrist_games is None: args.zobrist_games = 1000 if args.quick else 100000
    if args.fuzz_iters is None: args.fuzz_iters = 40 if args.quick else 150
    BIN.mkdir(parents=True, exist_ok=True); RESULTS.mkdir(parents=True, exist_ok=True); LOGS.mkdir(parents=True, exist_ok=True)
    suites = [s.strip() for s in args.suites.split(",") if s.strip()]
    if args.skip_sanitizers and "sanitizers" in suites:
        suites.remove("sanitizers")
    print(f"=== Section-2 harness === root={ROOT} python-chess={'OK' if HAVE_CHESS else 'MISSING'} quick={args.quick} seed={args.seed}")
    print(f"suites={suites} zobrist_games={args.zobrist_games} fuzz_iters={args.fuzz_iters}")
    t_all = time.time()
    # build engine under test
    rc, out, err, secs = build([CXX, "-O2", "-std=c++17", "-Wall", "-Wextra", "-Wpedantic", "-o", str(GM_EXE), str(ROOT / "gm.cpp"), str(tb_obj(CXX))], timeout=300)
    (LOGS / "engine_build.log").write_text(out + err)
    if rc != 0:
        print(f"FATAL: engine build failed rc={rc}\n{out}\n{err}", file=sys.stderr)
        record("build", "engine-build", "build gm.cpp -O2 -Wall -Wextra -Wpedantic", "FAIL", "rc=0", f"rc={rc}", detail=(out + err)[:3000])
        write_results(0)
        return 1
    warns = [l for l in (out + err).splitlines() if "warning" in l]
    record("build", "engine-build", "build gm.cpp -O2 -Wall -Wextra -Wpedantic (warnings listed)", "PASS", "rc=0",
           f"rc=0 warnings={len(warns)}", detail="\n".join(warns[:20]) if warns else "(no warnings)", secs=secs)
    fn = {"perft": suite_perft, "fen": suite_fen, "zobrist": suite_zobrist, "draws": suite_draws,
          "mates": suite_mates, "probes": suite_probes, "fuzz": suite_fuzz, "sanitizers": suite_sanitizers}
    for s in suites:
        if s not in fn:
            print(f"unknown suite {s!r} skipped"); continue
        print(f"\n----- suite: {s} -----", flush=True)
        try:
            fn[s](args)
        except Exception as ex:
            import traceback
            record(s, "suite-crash", f"harness exception in suite {s} (harness bug, not engine result)", "FAIL",
                   "suite completes", f"{ex!r}", detail=traceback.format_exc()[-3000:])
            (LOGS / f"suite_{s}_crash.log").write_text(traceback.format_exc())
    total = time.time() - t_all
    write_results(total)
    fails = [c for c in CASES if c["status"] == "FAIL"]
    print(f"\n=== SUMMARY: {len(CASES)} cases, wall {total:.1f}s ===")
    for s in suites + ["build"]:
        cs = [c for c in CASES if c["suite"] == s]
        if not cs:
            continue
        p = sum(c["status"] == "PASS" for c in cs); f = sum(c["status"] == "FAIL" for c in cs)
        kf = sum(c["status"] == "KNOWN-FAIL" for c in cs); sk = sum(c["status"] == "SKIP" for c in cs); inf = sum(c["status"] == "INFO" for c in cs)
        print(f"  {s:12s} ran={len(cs):3d} PASS={p:3d} FAIL={f} KNOWN-FAIL={kf} SKIP={sk} INFO={inf} secs={SUITE_TIMES.get(s,0):.1f}")
    print(f"RESULT: {'FAIL' if fails else 'PASS'} ({len(fails)} FAIL cases; KNOWN-FAIL/INFO/SKIP excluded)")
    return 1 if fails else 0

def write_results(total_secs):
    RESULTS.mkdir(parents=True, exist_ok=True)
    data = dict(generated=time.strftime("%Y-%m-%dT%H:%M:%S%z"), wall_secs=round(total_secs, 1),
                suite_secs={k: round(v, 1) for k, v in SUITE_TIMES.items()}, cases=CASES)
    (RESULTS / "results.json").write_text(json.dumps(data, indent=1))
    lines = ["# Section 2 test results (generated by tests/run_tests.py)", "",
             f"- wall time: {total_secs:.1f}s", f"- total cases: {len(CASES)}", ""]
    order = ["build", "perft", "fen", "zobrist", "draws", "mates", "probes", "fuzz", "sanitizers"]
    for s in order:
        cs = [c for c in CASES if c["suite"] == s]
        if not cs:
            continue
        p = sum(c["status"] == "PASS" for c in cs); f = sum(c["status"] == "FAIL" for c in cs)
        kf = sum(c["status"] == "KNOWN-FAIL" for c in cs); sk = sum(c["status"] == "SKIP" for c in cs); inf = sum(c["status"] == "INFO" for c in cs)
        lines.append(f"## {s} — ran {len(cs)}, PASS {p}, FAIL {f}, KNOWN-FAIL {kf}, SKIP {sk}, INFO {inf} ({SUITE_TIMES.get(s,0):.1f}s)")
        lines.append("")
        lines.append("| case | status | expected | actual |")
        lines.append("|---|---|---|---|")
        for c in cs:
            exp = c["expected"].replace("|", "\\|")[:120]
            act = c["actual"].replace("|", "\\|")[:160]
            kb = f" (bug#{c['known_bug']})" if c["known_bug"] else ""
            lines.append(f"| {c['id']}{kb} | {c['status']} | {exp} | {act} |")
        lines.append("")
    lines.append("Full expected/actual/detail per case: results.json in this directory.")
    (RESULTS / "summary.md").write_text("\n".join(lines))

if __name__ == "__main__":
    sys.exit(main())
