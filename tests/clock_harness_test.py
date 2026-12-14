#!/usr/bin/env python3
"""Deterministic tests for tests/match.py CLOCK-HARNESS clock mode.

Drives the real match.Engine/play_game/main machinery against a stub UCI
engine (tests/clock_stub_engine.py: controllable per-move delay, sorted-first
legal move, logs every `go` line it receives). No real engine games are run.

Windows note: match.Engine launches [exe] with no argv, which cannot exec a
.py file, so StubEngine subclasses Engine and launches
[sys.executable, stub] instead (same send/wait_for/move code paths).

Usage: python tests/clock_harness_test.py   (exit 0 iff every case passes)
Also collectable by pytest (test_* functions, no fixtures needed).
"""
import importlib.util
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STUB = ROOT / "tests" / "clock_stub_engine.py"

_spec = importlib.util.spec_from_file_location("gm_match", ROOT / "tests" / "match.py")
match = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(match)

import chess  # noqa: E402  (match.py already requires it)

START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
KP_VS_K_WHITE_TO_MOVE = "8/8/4k3/8/8/3KP3/8/8 w - - 0 1"   # white KP vs black K
KP_VS_K_BLACK_TO_MOVE = "8/8/4k3/8/8/3KP3/8/8 b - - 0 1"


class StubEngine(match.Engine):
    """Real match.Engine paths, but argv = [sys.executable, clock_stub_engine.py]."""
    def __init__(self, opts, label, log_path):
        self.exe, self.opts, self.label = str(STUB), opts, label
        self.crashes = 0
        self.p = None
        self.q = None
        self._log_path = str(log_path)
        self.start()

    def start(self):  # mirrors Engine.start, different argv (see module docstring)
        env = dict(os.environ)
        env["GM_CLOCK_STUB_LOG"] = self._log_path
        env["GM_CLOCK_STUB_ID"] = self.label
        self.p = subprocess.Popen([sys.executable, str(STUB)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, bufsize=1, env=env)
        self.q = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()
        ok, lines = self.handshake()
        if not ok:
            raise RuntimeError(f"{self.label}: handshake failed {lines}")
        self.id_lines = lines
        for ln in lines:
            if ln.startswith("id name"):
                self.label_id = ln
        for name, val in self.opts.items():
            self.send(f"setoption name {name} value {val}")
        self.send("isready")
        lines, ok = self.wait_for(lambda l: l == "readyok", 10)
        if not ok:
            raise RuntimeError(f"{self.label}: readyok after setoption failed")


def read_lines(path):
    p = Path(path)
    return p.read_text(encoding="utf-8").splitlines() if p.exists() else []


def run_play(tmp, fen, a_opts, b_opts, clock_spec, movetime_ms=30, max_plies=300):
    """One play_game(stubA, stubB) on `fen`; returns (score_for_A, rec, goA, goB)."""
    log_a, log_b = Path(tmp) / "go-A.log", Path(tmp) / "go-B.log"
    eng_a = StubEngine(a_opts, "A", log_a)
    try:
        eng_b = StubEngine(b_opts, "B", log_b)
    except Exception:
        eng_a.kill_engine()
        raise
    try:
        rec = dict(pair=0, game=0, opening="clock-test", opening_moves=[],
                   white_engine=eng_a, black_engine=eng_b,
                   white_name="A", black_name="B", a_is_white=True)
        score = match.play_game(eng_a, eng_b, chess.Board(fen), movetime_ms,
                                max_plies, False, rec, clock_spec=clock_spec)
    finally:
        eng_a.kill_engine()
        eng_b.kill_engine()
    return score, rec, read_lines(log_a), read_lines(log_b)


def go_times(go_line):
    m = re.search(r"\bwtime (\d+) btime (\d+) winc (\d+) binc (\d+)", go_line)
    assert m, f"not a clock go line: {go_line!r}"
    return tuple(int(x) for x in m.groups())


# ---------------------------------------------------------------- unit cases

def test_parse_clock_shorthand():
    assert match.parse_clock_shorthand("60+1") == (60000, 1000)
    assert match.parse_clock_shorthand("300+3") == (300000, 3000)
    assert match.parse_clock_shorthand("60+0") == (60000, 0)
    assert match.parse_clock_shorthand("1.5+0.25") == (1500, 250)
    for bad in ("60", "x+1", "60+", "-1+0", ""):
        try:
            match.parse_clock_shorthand(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{bad!r} should raise ValueError")


def test_ledger_unit():
    led = match.ClockLedger(base_ms=60000, inc_ms=1000)
    assert led.go_command(chess.WHITE) == "go wtime 60000 btime 60000 winc 1000 binc 1000"
    assert led.settle(chess.WHITE, 2000.0) is False
    assert led.remaining[chess.WHITE] == 59000.0  # 60000 - 2000 + 1000 increment
    assert led.go_command(chess.BLACK) == "go wtime 59000 btime 60000 winc 1000 binc 1000"
    assert led.settle(chess.BLACK, 61000.0) is True  # flagged: no increment credit
    assert led.clamped(chess.BLACK) == 0
    # go values clamp >= 0 even once flagged; movestogo only when > 0
    assert "wtime 59000 btime 0 " in led.go_command(chess.WHITE) + " "
    led2 = match.ClockLedger(base_ms=5000, inc_ms=0, movestogo=20)
    assert led2.go_command(chess.BLACK).endswith("movestogo 20")
    try:
        match.ClockLedger(base_ms=-1, inc_ms=0)
    except ValueError:
        pass
    else:
        raise AssertionError("negative base should raise ValueError")


def test_opponent_cannot_mate_helper():
    b = chess.Board(KP_VS_K_WHITE_TO_MOVE)  # white has a pawn, black bare king
    assert match.opponent_cannot_mate(b, chess.WHITE) is True   # black cannot mate
    assert match.opponent_cannot_mate(b, chess.BLACK) is False  # white can mate (pawn)
    assert match.opponent_cannot_mate(chess.Board(START_FEN), chess.WHITE) is False
    bare = chess.Board("8/8/4k3/8/8/3K4/8/8 w - - 0 1")
    assert match.opponent_cannot_mate(bare, chess.WHITE) is True


def test_flag_stats_unit():
    recs = [dict(reason="flag:A"), dict(reason="flag_insufficient_material_draw:B"),
            dict(reason="illegal_bestmove:A:e2e5"), dict(reason="crash_timeout:B"),
            dict(reason="checkmate")]
    s = match.clock_flag_stats(recs)
    assert s == dict(flag_losses=1, flag_draws_insufficient_material=1, flag_games=2,
                     flag_rate=2 / 5, illegal_bestmove_games=1, no_bestmove_games=1,
                     no_legal_move_games=2), s
    assert match.clock_flag_stats([])["flag_rate"] == 0.0


# ------------------------------------------------------- stub-engine game cases

def test_flag_loss():
    with tempfile.TemporaryDirectory() as tmp:
        score, rec, go_a, _ = run_play(
            tmp, START_FEN, {"StubDelayMs": "400"}, {"StubDelayMs": "0"},
            dict(base_ms=150, inc_ms=0, movestogo=0))
    assert score == 0.0 and rec["result"] == "0-1", rec["reason"]
    assert rec["reason"] == "flag:A" and rec["flagged"] == "A"
    hist = rec["clock_history"]
    assert len(hist) == 1 and hist[0]["elapsed_ms"] >= 300  # stub slept 400 ms
    assert go_a == [hist[0]["go"]] and go_times(go_a[0]) == (150, 150, 0, 0)
    assert rec["clock_final_ms"]["white"] == 0


def test_flag_insufficient_material_exception():
    # White (KP) flags vs bare black king: opponent cannot mate -> draw, not loss.
    with tempfile.TemporaryDirectory() as tmp:
        score, rec, _, _ = run_play(
            tmp, KP_VS_K_WHITE_TO_MOVE, {"StubDelayMs": "400"}, {"StubDelayMs": "0"},
            dict(base_ms=150, inc_ms=0, movestogo=0))
    assert score == 0.5 and rec["result"] == "1/2-1/2", rec["reason"]
    assert rec["reason"] == "flag_insufficient_material_draw:A"
    # Mirror: black flags, white (pawn) CAN mate -> black loses.
    with tempfile.TemporaryDirectory() as tmp:
        score, rec, _, _ = run_play(
            tmp, KP_VS_K_BLACK_TO_MOVE, {"StubDelayMs": "0"}, {"StubDelayMs": "400"},
            dict(base_ms=150, inc_ms=0, movestogo=0))
    assert score == 1.0 and rec["result"] == "1-0" and rec["reason"] == "flag:B", rec["reason"]


def test_ledger_charged_by_wall_and_increment_credited():
    # Decreasing ledger: inc=0, 250 ms stub delay -> each own-move wtime drops ~250.
    with tempfile.TemporaryDirectory() as tmp:
        _, rec, go_a, go_b = run_play(
            tmp, START_FEN, {"StubDelayMs": "250"}, {"StubDelayMs": "250"},
            dict(base_ms=5000, inc_ms=0, movestogo=0), max_plies=6)
    hist = rec["clock_history"]
    assert [h["go"] for h in hist if h["side"] == "white"] == go_a  # stub saw exactly the ledger commands
    assert [h["go"] for h in hist if h["side"] == "black"] == go_b
    whites = [go_times(h["go"])[0] for h in hist if h["side"] == "white"]
    assert len(whites) >= 3 and whites[0] == 5000
    for prev, cur in zip(whites, whites[1:]):
        assert 200 <= prev - cur <= 5000, (whites, "ledger must be charged by measured wall, not nominal")
    for h in hist:
        assert h["elapsed_ms"] >= 200  # 250 ms stub sleep, driver-measured
    # Increment: inc=1000, delay 250 -> white's 2nd turn wtime = 2000 - elapsed0 + 1000.
    with tempfile.TemporaryDirectory() as tmp:
        _, rec2, _, _ = run_play(
            tmp, START_FEN, {"StubDelayMs": "250"}, {"StubDelayMs": "250"},
            dict(base_ms=2000, inc_ms=1000, movestogo=0), max_plies=6)
    hist2 = rec2["clock_history"]
    w_hist = [h for h in hist2 if h["side"] == "white"]
    assert len(w_hist) >= 2
    expect = 2000 - w_hist[0]["elapsed_ms"] + 1000
    got = go_times(w_hist[1]["go"])[0]
    assert abs(got - int(expect)) <= 1 and got > 2000, (got, expect)
    assert rec2["clock_final_ms"]["white"] > 2000  # increment outweighed spend


def test_movetime_mode_regression():
    with tempfile.TemporaryDirectory() as tmp:
        score, rec, go_a, go_b = run_play(
            tmp, START_FEN, {"StubDelayMs": "20"}, {"StubDelayMs": "20"},
            None, movetime_ms=30, max_plies=6)
    assert rec["reason"] == "ply_cap" and len(rec["moves"]) == 6 and score == 0.5
    assert go_a and all(g == "go movetime 30" for g in go_a + go_b), (go_a, go_b)
    assert "clock_history" not in rec and "clock_final_ms" not in rec  # no ledger in movetime mode


def test_illegal_bestmove_counted():
    with tempfile.TemporaryDirectory() as tmp:
        score, rec, _, _ = run_play(
            tmp, START_FEN, {"StubMode": "illegal"}, {"StubDelayMs": "0"},
            None, max_plies=10)
    assert score == 0.0 and rec["reason"].startswith("illegal_bestmove:A")
    s = match.clock_flag_stats([rec])
    assert s["illegal_bestmove_games"] == 1 and s["no_legal_move_games"] == 1 and s["flag_games"] == 0


def test_main_clock_mode_summary():
    """End-to-end match.main() in clock mode (Engine monkeypatched to stubs)."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        log_dir = tmp / "logs"
        log_dir.mkdir()

        class MainStubEngine(StubEngine):
            def __init__(self, exe, opts, label):
                super().__init__(opts, label, log_dir / f"go-{label}.log")

        out = tmp / "out"
        argv = ["match.py", "--a", str(STUB), "--b", str(STUB),
                "--a-name", "StubA", "--b-name", "StubB",
                "--a-opt", "StubDelayMs=150", "--b-opt", "StubDelayMs=150",
                "--games", "2", "--movetime", "30", "--clock", "5+0.1",
                "--seed", "3", "--sprt", "off", "--max-plies", "24",
                "--out", str(out)]
        old_engine, old_argv = match.Engine, sys.argv
        match.Engine, sys.argv = MainStubEngine, argv
        try:
            assert match.main() == 0
        finally:
            match.Engine, sys.argv = old_engine, old_argv
        summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
        games = [json.loads(l) for l in (out / "games.jsonl").read_text(encoding="utf-8").splitlines()]
        go_a = read_lines(log_dir / "go-StubA.log")
        go_b = read_lines(log_dir / "go-StubB.log")
    assert summary["clock_mode"] == "clock"
    assert summary["clock"] == dict(base_ms=5000, inc_ms=100, movestogo=0)
    assert summary["n_games"] == 2 and summary["flag_games"] == 0 and summary["flag_rate"] == 0.0
    assert summary["illegal_bestmove_games"] == 0 and summary["no_legal_move_games"] == 0
    assert all("clock_history" in g and g["clock_spec"]["base_ms"] == 5000 for g in games)
    assert len(go_a) + len(go_b) >= 8
    for line in go_a + go_b:  # every go is a clock go with the configured increment
        assert go_times(line)[2:] == (100, 100) and "movetime" not in line
    whites = [go_times(g)[0] for g in go_a[:3]]  # game 1: StubA is White, net -~50+/move
    assert whites[0] == 5000 and whites[0] - whites[1] >= 20 and whites[1] - whites[2] >= 20, whites


def test_cli_clock_validation():
    for extra in (["--clock", "60+1", "--clock-base-ms", "60000"], ["--clock", "banana"],
                  ["--clock-inc-ms", "100"]):
        argv = ["match.py", "--a", str(STUB), "--b", str(STUB), "--out", "nowhere",
                "--games", "2", "--sprt", "off"] + extra
        old_argv = sys.argv
        sys.argv = argv
        try:
            match.main()
        except SystemExit as e:
            assert e.code == 2, (extra, e.code)
        else:
            raise AssertionError(f"{extra} should exit via ap.error")
        finally:
            sys.argv = old_argv


def test_save_results_movetime_shape_unchanged():
    """Movetime summary: pre-existing keys/values intact, clock keys additive zeros."""
    from types import SimpleNamespace
    args = SimpleNamespace(a="engA.exe", b="engB.exe", a_name="A", b_name="B", a_opt="", b_opt="",
                           movetime=30, seed=1, max_plies=300, no_resign=False, sprt="off",
                           clock_base_ms=None, clock_inc_ms=0, clock_movestogo=0)
    eng = SimpleNamespace(label_id="id name X", crashes=0)
    rec = dict(white_name="A", black_name="B", opening="test", result="1-0",
               reason="checkmate", opening_moves=[], moves=[])
    with tempfile.TemporaryDirectory() as tmp:
        match.save_results(Path(tmp), args, [rec], [1.0], None, eng, eng, 1.0, "undecided (cap reached)")
        s = json.loads((Path(tmp) / "summary.json").read_text(encoding="utf-8"))
    assert s["movetime_ms"] == 30 and s["n_games"] == 1 and s["wdl_a"] == [1, 0, 0] and s["sprt"] is None
    assert s["clock_mode"] == "movetime" and s["clock"] is None
    assert s["flag_games"] == 0 and s["flag_rate"] == 0.0 and s["no_legal_move_games"] == 0


TESTS = [test_parse_clock_shorthand, test_ledger_unit, test_opponent_cannot_mate_helper,
         test_flag_stats_unit, test_flag_loss, test_flag_insufficient_material_exception,
         test_ledger_charged_by_wall_and_increment_credited, test_movetime_mode_regression,
         test_illegal_bestmove_counted, test_main_clock_mode_summary, test_cli_clock_validation,
         test_save_results_movetime_shape_unchanged]


def main():
    failures = 0
    for fn in TESTS:
        t0 = time.time()
        try:
            fn()
        except Exception:
            failures += 1
            print(f"FAIL {fn.__name__} ({time.time() - t0:.1f}s)", flush=True)
            traceback.print_exc()
        else:
            print(f"PASS {fn.__name__} ({time.time() - t0:.1f}s)", flush=True)
    print(f"{len(TESTS) - failures}/{len(TESTS)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
