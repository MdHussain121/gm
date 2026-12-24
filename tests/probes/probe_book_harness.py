#!/usr/bin/env python3
"""BOOK-HARNESS probe (opt/book-harness track): does the GM Polyglot book fire?

Proves, against a real engine process (default: the FROZEN BASELINE binary,
cwd = an empty temp dir so only the ABSOLUTE --book-file path can load the
book):
  a    `position startpos moves e2e4 e7e5` + go movetime -> book line, nodes 0
  b    same position via `position fen <fen>`            -> full search
  b2   `position fen <exact START> moves ...`            -> book line
       (engine accepts the exact-START FEN as standard-start-derived)
  b3   `position fen <non-START fen> moves ...`          -> full search
       (fen+moves does NOT probe for non-start openings)
  c    tests/match.py's own build_position_command() output fed verbatim to
       the engine -> book fires; book_mode=False output is byte-identical to
       the legacy `position fen {fen}` string (non-book regression).
  d    bench 12 signature unchanged (engine untouched by this track).

Usage:
  python tests/probes/probe_book_harness.py [--exe <gm.exe>] [--book-file <path>]
      [--movetime 300] [--core 2] [--skip-bench]
Exit code 0 iff every case passes. Timing distinction (book = ~0 ms/nodes 0
vs search = full movetime) is robust to host load; the child is pinned to
--core (default 2) best-effort via SetProcessAffinityMask (core 0 is ~5x
slow on the reference host).
"""
import argparse, ctypes, importlib.util, json, os, queue, re, subprocess, sys, tempfile, threading, time
from pathlib import Path

import chess

ROOT = Path(__file__).resolve().parent.parent.parent
START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
DEFAULT_EXE = str(ROOT / "tests" / "bin" / ("gm.exe" if os.name == "nt" else "gm"))
DEFAULT_BOOK = str(ROOT / "book.bin")
EXPECTED_BENCH_SIG = "52bd11a23cf308b2"
EXPECTED_BENCH_NODES = "7192786"

results = []


def record(case, ok, detail):
    results.append(dict(case=case, ok=bool(ok), detail=detail))
    print(f"PROBE {case} {'PASS' if ok else 'FAIL'}  {detail}", flush=True)


def pin_core(proc, core):
    """Best-effort affinity pin of the child; returns True if applied."""
    try:
        handle = proc._handle  # windows HANDLE (int)
        ok = ctypes.windll.kernel32.SetProcessAffinityMask(ctypes.c_void_p(handle), 1 << int(core))
        return bool(ok)
    except Exception:
        return False


class Engine:
    def __init__(self, exe, cwd, core):
        self.p = subprocess.Popen([exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, bufsize=1, cwd=cwd)
        self.pinned = pin_core(self.p, core)
        self.q = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        try:
            for line in self.p.stdout:
                self.q.put(line.rstrip("\n"))
        except Exception:
            pass
        self.q.put(None)

    def send(self, s):
        self.p.stdin.write(s + "\n"); self.p.stdin.flush()

    def wait_for(self, pred, timeout=20):
        lines, end = [], time.time() + timeout
        while time.time() < end:
            try:
                line = self.q.get(timeout=0.2)
            except queue.Empty:
                continue
            if line is None:
                break
            lines.append(line)
            if pred(line):
                return lines, True
        return lines, False

    def go(self, position_cmd, movetime_ms):
        self.send(position_cmd)
        t0 = time.perf_counter()
        self.send(f"go movetime {movetime_ms}")
        lines, ok = self.wait_for(lambda l: l.startswith("bestmove"), timeout=30)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        bm = None
        for l in lines:
            if l.startswith("bestmove "):
                bm = l.split()[1]
        book_lines = [l for l in lines if l.startswith("info string book move")]
        nodes0 = [l for l in lines if re.search(r"\bdepth 0\b.*\bnodes 0\b", l)]
        depths = [int(m.group(1)) for l in lines for m in [re.search(r"\bdepth (\d+)\b", l)] if m]
        searched = any(int(m.group(1)) >= 1 for l in lines for m in [re.search(r"\bdepth (\d+)\b.*\bnodes ([1-9]\d*)", l)] if m)
        return dict(elapsed_ms=elapsed_ms, bestmove=bm, ok=ok, lines=lines,
                    book_line=book_lines[0] if book_lines else None,
                    nodes0=bool(nodes0), max_depth=max(depths) if depths else 0, searched=searched)

    def quit(self):
        try:
            self.send("quit"); self.p.wait(timeout=5)
        except Exception:
            try: self.p.kill()
            except Exception: pass


def fen_after(moves_uci, base_fen=None):
    b = chess.Board(base_fen) if base_fen else chess.Board()
    for u in moves_uci:
        b.push_uci(u)
    return b


def legal_from(board, bm):
    if bm is None or bm == "0000":
        return False
    try:
        return chess.Move.from_uci(bm) in board.legal_moves
    except Exception:
        return False


def expect_book(case, r, board):
    ok = (r["ok"] and r["book_line"] is not None and r["nodes0"]
          and legal_from(board, r["bestmove"]) and r["elapsed_ms"] < 150)
    record(case, ok, f"elapsed_ms={r['elapsed_ms']:.1f} bestmove={r['bestmove']} "
                     f"book_line={r['book_line']!r} nodes0={r['nodes0']} max_depth={r['max_depth']}")


def expect_search(case, r, board, movetime_ms):
    ok = (r["ok"] and r["book_line"] is None and r["searched"]
          and legal_from(board, r["bestmove"]) and r["elapsed_ms"] >= movetime_ms * 0.6)
    record(case, ok, f"elapsed_ms={r['elapsed_ms']:.1f} bestmove={r['bestmove']} "
                     f"book_line={r['book_line']!r} max_depth={r['max_depth']} searched={r['searched']}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default=DEFAULT_EXE)
    ap.add_argument("--book-file", default=DEFAULT_BOOK)
    ap.add_argument("--movetime", type=int, default=300)
    ap.add_argument("--core", type=int, default=2)
    ap.add_argument("--skip-bench", action="store_true")
    args = ap.parse_args()

    exe, book = Path(args.exe), Path(args.book_file)
    print(f"PROBE setup exe={exe} exists={exe.is_file()} book={book} exists={book.is_file()} "
          f"cwd={Path.cwd()} movetime={args.movetime} core={args.core}", flush=True)
    if not exe.is_file() or not book.is_file():
        record("setup", False, "exe/book missing (worktrees have no book.bin; default points at main checkout)")
        print(json.dumps(results, indent=1)); return 1

    tmpdir = tempfile.mkdtemp(prefix="gm-book-probe-")
    eng = Engine(str(exe), cwd=tmpdir, core=args.core)
    try:
        # --- live UCI defaults (record, from a cwd with NO book.bin) ---
        eng.send("uci")
        lines, ok = eng.wait_for(lambda l: l == "uciok")
        defaults = {}
        for l in lines:
            m = re.match(r"option name (.+?) type \S+ default (\S+)", l)
            if m:
                defaults[m.group(1)] = m.group(2)
        cannot_open = [l for l in lines if "cannot open book file" in l]
        print(f"PROBE uci-defaults OwnBook={defaults.get('OwnBook')} BookFile={defaults.get('BookFile')} "
              f"BookMode={defaults.get('BookMode')} BookMaxPly={defaults.get('BookMaxPly')} "
              f"BookMinWeight={defaults.get('BookMinWeight')} InstantMoves={defaults.get('InstantMoves')} "
              f"Hash={defaults.get('Hash')} pinned_core={eng.pinned} startup_cannot_open={cannot_open}", flush=True)
        record("defaults", ok and defaults.get("OwnBook") == "1" and defaults.get("InstantMoves") == "1",
               f"OwnBook default={defaults.get('OwnBook')} InstantMoves default={defaults.get('InstantMoves')} "
               f"(cwd={tmpdir} has no book.bin; relative default must fail, absolute must load)")

        # --- anchored absolute BookFile (the harness mechanism) ---
        eng.send(f"setoption name BookFile value {book}")
        eng.send("setoption name OwnBook value 1")
        eng.send("isready")
        lines, ok = eng.wait_for(lambda l: l == "readyok")
        loaded = [l for l in lines if "loaded" in l and "entries" in l]
        print(f"PROBE book-load lines={loaded}", flush=True)
        record("book-load-absolute", ok and bool(loaded), f"loaded={loaded} book={book}")

        board_e4e5 = fen_after(["e2e4", "e7e5"])
        fen_e4e5 = board_e4e5.fen()
        fen_e4 = fen_after(["e2e4"]).fen()

        # a: startpos moves -> book fires
        r = eng.go("position startpos moves e2e4 e7e5", args.movetime)
        expect_book("a-startpos-moves", r, board_e4e5)

        # b: same position as fen (legacy match.py form) -> full search
        r = eng.go(f"position fen {fen_e4e5}", args.movetime)
        expect_search("b-position-fen", r, board_e4e5, args.movetime)

        # b2: exact-START fen + moves -> book fires (engine startpos equality)
        r = eng.go(f"position fen {START_FEN} moves e2e4 e7e5", args.movetime)
        expect_book("b2-fen-START-moves", r, board_e4e5)

        # b3: non-START fen + moves -> search (fen+moves does not probe)
        r = eng.go(f"position fen {fen_e4} moves e7e5", args.movetime)
        expect_search("b3-fen-nonstart-moves", r, board_e4e5, args.movetime)
    finally:
        eng.quit()

    # --- c: match.py harness builder, fed verbatim to a fresh engine ---
    spec = importlib.util.spec_from_file_location("gm_match", ROOT / "tests" / "match.py")
    match = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(match)
    except Exception as e:
        record("c-harness-builder", False, f"import tests/match.py failed: {e!r}")
        match = None
    if match is not None:
        italian = dict(match.BOOK)["italian"]
        hist = ["e2e4", "e7e5"]
        b_e4e5 = fen_after(hist)
        checks = []
        try:
            _probe_attrs = (match.build_position_command, match.resolve_book_file, match.apply_book_opts)
        except AttributeError as e:
            record("c-harness-builder", False, f"tests/match.py lacks BOOK-HARNESS helpers: {e} (pre-fix harness gap)")
            _probe_attrs = None
        if _probe_attrs is not None:
            # book mode, startpos-rooted: cumulative startpos form
            c1 = match.build_position_command(b_e4e5.fen(), hist, book_mode=True)
            checks.append(("startpos-2ply", c1 == "position startpos moves e2e4 e7e5", c1))
            # book mode, longer real opening history (string-only)
            c2 = match.build_position_command(fen_after(italian).fen(), list(italian), book_mode=True)
            checks.append(("startpos-italian9", c2 == "position startpos moves " + " ".join(italian), c2))
            # book mode, empty history (game root, no moves yet)
            c3 = match.build_position_command(START_FEN, [], book_mode=True)
            checks.append(("startpos-empty", c3 == "position startpos", c3))
            # NON-BOOK REGRESSION: byte-identical to legacy fen string
            legacy = f"position fen {b_e4e5.fen()}"
            c4 = match.build_position_command(b_e4e5.fen(), hist, book_mode=False)
            checks.append(("legacy-identical", c4 == legacy, c4))
            # non-start opening fen: fen fallback even in book mode
            c5 = match.build_position_command(b_e4e5.fen(), hist, opening_fen=fen_e4, book_mode=True)
            checks.append(("nonstart-fen-fallback", c5 == legacy, c5))
            # anchored BookFile resolution against launch cwd + whitespace reject
            p = match.resolve_book_file("book.bin")
            checks.append(("anchor-relative", p.is_absolute() and p.parent == Path.cwd().resolve()
                           and p.name == "book.bin", str(p)))
            try:
                match.resolve_book_file("some dir/book.bin"); ws_ok = False
            except ValueError:
                ws_ok = True
            checks.append(("anchor-whitespace-rejected", ws_ok, "whitespace path must raise ValueError"))
            # engine-opt injection: defaults applied, explicit per-engine opts win
            inj = match.apply_book_opts({}, str(book))
            checks.append(("inject-defaults", inj.get("OwnBook") == "1" and inj.get("BookFile") == str(book), str(inj)))
            inj_off = match.apply_book_opts({"OwnBook": "0"}, str(book))
            checks.append(("inject-off-arm-wins", inj_off.get("OwnBook") == "0" and inj_off.get("BookFile") == str(book), str(inj_off)))

            all_str_ok = all(ok for _, ok, _ in checks)
            for name, ok, detail in checks:
                print(f"PROBE c-{name} {'PASS' if ok else 'FAIL'}  {detail}", flush=True)

            eng2 = Engine(str(exe), cwd=tmpdir, core=args.core)
            try:
                eng2.send("uci"); eng2.wait_for(lambda l: l == "uciok")
                eng2.send(f"setoption name BookFile value {book}")
                eng2.send("setoption name OwnBook value 1")
                eng2.send("isready"); eng2.wait_for(lambda l: l == "readyok")
                r = eng2.go(c1, args.movetime)  # exact string match.py now emits
                expect_book("c-harness-string-fires", r, b_e4e5)
                record("c-harness-builder", all_str_ok, f"string checks={[(n, o) for n, o, _ in checks]}")
            finally:
                eng2.quit()

    # --- d: bench12 signature (engine untouched) ---
    if not args.skip_bench:
        bp = subprocess.Popen([str(exe), "bench", "12"], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, cwd=tmpdir)
        pin_core(bp, args.core)
        out, _ = bp.communicate(timeout=180)
        m = re.search(r"bench-signature (\S+) total-nodes (\S+)", out)
        sig = (m.group(1), m.group(2)) if m else (None, None)
        record("d-bench12", sig == (EXPECTED_BENCH_SIG, EXPECTED_BENCH_NODES),
               f"bench-signature={sig} expected=({EXPECTED_BENCH_SIG},{EXPECTED_BENCH_NODES})")
    else:
        print("PROBE d-bench12 SKIP (--skip-bench)", flush=True)

    failed = [r["case"] for r in results if not r["ok"]]
    print(f"PROBE SUMMARY {'ALL PASS' if not failed else 'FAILURES: ' + ','.join(failed)} "
          f"({len(results) - len(failed)}/{len(results)} records pass)", flush=True)
    print(json.dumps(results, indent=1))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
