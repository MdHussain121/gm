#!/usr/bin/env python3
"""B1 regression test: verifiedMateMove() must not erase a concurrent `stop`.

Bug (engine-study FINDINGS S1, verified in src/uci.h verifiedMateMove):
the stage-6 verification search unconditionally did `stopFlag = false`
before AND after the search, erasing a `stop` that arrived during the
instant-move stages / verification. On verification failure it then fell
through to think() with the stop forgotten, running to the hard deadline.

Why the trigger differs from the study position
-----------------------------------------------
The study script used mate-in-3 FEN
`2rr2k1/1n3ppp/8/Q7/8/3Q4/8/3R2K1 w - - 0 1` (go depth 8, replay PV[0..1],
go movetime 5000 + immediate stop). Measured on baseline: that replayed
position's verification is a depth-3 search (<2048 nodes, <1 ms) that
SUCCEEDS, so the erased stop is masked by a prompt instant bestmove.
To expose the bug reliably this test instead:
  * uses a mate-in-10 middlegame FEN (captured dynamically via go depth 14,
    PV[0..1] replayed exactly as in the study script),
  * sets InstantVerifyNodes=100000 so the stage-6 verification search
    aborts on its own node cap (depth-17 remaining mate) and FAILS
    (returns 0) instead of instant-succeeding hopelessly fast, and
  * clears the TT via `setoption name Hash value 16` after capturing the
    mate (ttResize builds a fresh table; lastMate state is preserved), so
    the fallthrough think() is cold and cannot early-exit on the warm
    mate proof in ~100 ms. On the buggy engine it runs to the 5000 ms
    movetime hard deadline (measured 5031 ms); fixed, it aborts at once.
The piped `go movetime 5000` + `stop` are written together, so the stop
lands during the instant stages/verification window (tens of ms before
verification returns 0), i.e. after the go handler's pre-spawn clear.

Assertions for the B1 case: bestmove <1500 ms after stop, exactly one
bestmove, no `info depth` line received after the stop was sent (any such
line proves think() ran despite the stop), and no depth-0 instant line
(precondition that verification really failed rather than masked the bug).

Control cases (pass before and after the fix): normal go+stop,
go ponder...+ponderhit, go infinite+stop, stop-before-go.

Usage: python tests/study_b1_stop_test.py [engine_path]
Default engine: ./gm.exe (or ./gm) beside the repo root, else tests/bin/gm.exe.
Exit code 0 iff all cases pass.
"""
import os
import queue
import re
import subprocess
import sys
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STUDY_FEN = "2rr2k1/1n3ppp/8/Q7/8/3Q4/8/3R2K1 w - - 0 1"
B1_FEN = "1qrr2k1/1n3ppp/8/Q7/8/3Q1N2/PB1P1PPP/3R2K1 w - - 0 1"
MOVE_RE = re.compile(r"^[a-h][1-8][a-h][1-8][qrbn]?$")


def default_engine():
    for cand in (os.path.join(REPO, "gm.exe"), os.path.join(REPO, "gm"),
                 os.path.join(REPO, "tests", "bin", "gm.exe"),
                 os.path.join(REPO, "tests", "bin", "gm")):
        if os.path.isfile(cand):
            return cand
    return os.path.join(REPO, "gm.exe")


class Engine:
    def __init__(self, path):
        self.p = subprocess.Popen([path], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, bufsize=1,
                                  cwd=REPO)
        self.q = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.p.stdout:
            self.q.put((time.monotonic(), line.rstrip("\n")))

    def send(self, s):
        self.p.stdin.write(s + "\n")
        self.p.stdin.flush()

    def until(self, pred, timeout):
        """Collect (ts, line) until pred(line) or timeout; returns (lines, ts|None)."""
        lines, t0 = [], time.monotonic()
        while time.monotonic() - t0 < timeout:
            try:
                ts, line = self.q.get(timeout=0.1)
            except queue.Empty:
                continue
            lines.append((ts, line))
            if pred(line):
                return lines, ts
        return lines, None

    def handshake(self):
        self.send("uci")
        self.until(lambda l: l == "uciok", 10)
        self.send("isready")
        self.until(lambda l: l == "readyok", 10)

    def extra_bestmoves(self, dur=0.6):
        out, t0 = [], time.monotonic()
        while time.monotonic() - t0 < dur:
            try:
                _, line = self.q.get(timeout=0.1)
            except queue.Empty:
                continue
            if line.startswith("bestmove"):
                out.append(line)
        return out

    def close(self):
        try:
            self.send("quit")
            self.p.wait(timeout=3)
        except Exception:
            self.p.kill()


def check(cond, msg, failures):
    print(("  ok: " if cond else "  FAIL: ") + msg)
    if not cond:
        failures.append(msg)
    return cond


def simple_stop_case(name, path, go_cmd, delay_s, stop_cmd="stop", after=None):
    """go, sleep, stop/ponderhit; expect one prompt bestmove and a live engine."""
    failures = []
    print(f"[{name}] go={go_cmd!r} delay={delay_s}s then {stop_cmd!r}")
    e = Engine(path)
    try:
        e.handshake()
        if after:
            after(e)
        e.send(go_cmd)
        time.sleep(delay_s)
        t_stop = time.monotonic()
        e.send(stop_cmd)
        lines, ts = e.until(lambda l: l.startswith("bestmove"), 10)
        if not check(ts is not None, "bestmove received", failures):
            print(f"  lines seen: {[l for _, l in lines][-5:]}")
            return failures
        lat = (ts - t_stop) * 1000
        check(lat < 1500, f"bestmove {lat:.0f}ms after {stop_cmd} (<1500ms)", failures)
        bm = lines[-1][1].split()
        check(len(bm) >= 2 and MOVE_RE.match(bm[1]),
              f"legal-looking move in {lines[-1][1]!r}", failures)
        extra = e.extra_bestmoves()
        check(not extra, f"exactly one bestmove (extra={extra})", failures)
        e.send("isready")
        _, ts2 = e.until(lambda l: l == "readyok", 5)
        check(ts2 is not None, "engine still answers isready afterwards", failures)
    finally:
        e.close()
    return failures


def b1_case(path):
    failures = []
    print("[B1] mate-verification stop erasure (go movetime 5000 + immediate stop)")
    e = Engine(path)
    try:
        e.handshake()
        # Capture a winning-mate PV (dynamic, like the study script).
        e.send(f"position fen {B1_FEN}")
        e.send("go depth 14")
        lines, ts = e.until(lambda l: l.startswith("bestmove"), 30)
        pv, last = [], ""
        for _, l in lines:
            if l.startswith("info depth"):
                last = l
                parts = l.split()
                if "pv" in parts:
                    pv = parts[parts.index("pv") + 1:]
        if not check(ts is not None and "mate" in last and len(pv) >= 3,
                     f"precondition: mate PV captured (last={last[:90]!r} pv={pv[:3]}...)",
                     failures):
            return failures
        # Cold TT for the fallthrough think(); lastMate state survives Hash resize.
        e.send("setoption name Hash value 16")
        e.send(f"position fen {B1_FEN} moves {pv[0]} {pv[1]}")
        e.send("setoption name InstantVerifyNodes value 100000")
        t_send = time.monotonic()
        e.p.stdin.write("go movetime 5000\nstop\n")  # piped together: immediate stop
        e.p.stdin.flush()
        lines, ts = e.until(lambda l: l.startswith("bestmove"), 15)
        if not check(ts is not None, "bestmove received within 15s", failures):
            return failures
        lat = (ts - t_send) * 1000
        check(lat < 1500, f"bestmove {lat:.0f}ms after go+stop (<1500ms; buggy ~5030ms)", failures)
        check(not any(l.startswith("info depth 0") for _, l in lines),
              "precondition: stage-6 verification failed (no depth-0 instant line)", failures)
        bm = lines[-1][1].split()
        check(len(bm) >= 2 and MOVE_RE.match(bm[1]),
              f"legal-looking move in {lines[-1][1]!r}", failures)
        after_stop = [(t, l) for t, l in lines if t > t_send and l.startswith("info depth")]
        check(not after_stop,
              f"no info depth lines after stop (got {len(after_stop)}"
              + (f", first={after_stop[0][1][:80]!r}" if after_stop else "") + ")", failures)
        extra = e.extra_bestmoves()
        check(not extra, f"exactly one bestmove (extra={extra})", failures)
    finally:
        e.close()
    return failures


def stop_before_go_case(path):
    failures = []
    print("[stop-before-go] stop with no search, then go movetime 500")
    e = Engine(path)
    try:
        e.handshake()
        e.send("stop")  # no search running: must be harmless
        e.send("go movetime 500")
        t0 = time.monotonic()
        lines, ts = e.until(lambda l: l.startswith("bestmove"), 10)
        if not check(ts is not None, "bestmove received", failures):
            return failures
        lat = (ts - t0) * 1000
        check(lat < 1500, f"bestmove {lat:.0f}ms after go (<1500ms)", failures)
        extra = e.extra_bestmoves()
        check(not extra, f"exactly one bestmove (extra={extra})", failures)
    finally:
        e.close()
    return failures


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else default_engine()
    if not os.path.isfile(path):
        print(f"engine not found: {path}")
        return 2
    print(f"engine: {path}")
    all_fail = []
    all_fail += b1_case(path)
    all_fail += simple_stop_case(
        "normal go+stop", path, "go movetime 5000", 0.3,
        after=lambda e: e.send("position startpos"))
    all_fail += simple_stop_case(
        "go ponder+ponderhit", path, "go ponder", 0.3, stop_cmd="ponderhit",
        after=lambda e: e.send("position startpos"))
    all_fail += simple_stop_case(
        "go infinite+stop", path, "go infinite", 0.3,
        after=lambda e: e.send("position startpos"))
    all_fail += stop_before_go_case(path)
    if all_fail:
        print(f"\nRESULT: FAIL ({len(all_fail)} check(s))")
        for f in all_fail:
            print(f"  - {f}")
        return 1
    print("\nRESULT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
