#!/usr/bin/env python3
"""Clock simulator for GM under UCI clocks with injected per-move latency.

TASK L1 (Track L). Plays GM (single process per game, Hash 128) against an
INSTANT scripted opponent (python-chess uniform random legal move, ~0 ms --
its clock is never charged, so GM clock behaviour is measured cleanly).
Opponent resigns if GM's last reported score is >1200 cp (from GM's side)
for 3 consecutive GM moves; games are capped at 240 plies.

GM moves: before sending position+go we sleep a sampled latency
(base * Uniform(0.8, 1.2), i.e. fixed +/-20% jitter). The latency elapses
against GM's clock, so the clock sent to the engine is
remaining_after_latency; the charge against the ledger is
latency_actual + measured go->bestmove wall time (the engine's reported
`time` is logged per move and is normally within a few ms of the wall time;
the wall charge is the physically correct, conservative choice).
Flag: cumulative charge drives remaining <= 0 (checked before adding the
increment, i.e. a move arriving after its flag time is a flag loss).

UCI: `go wtime btime winc binc` (movestogo unset), NO ponder token
(ponder not simulated -- stated limitation). Options set per game:
MoveOverhead, TimeMgmt (the two spins under test), TimeShare 0 (disables
the R26 time-share path so TimeMgmt {0,1} is actually exercised), Hash 128
(default, set explicitly), OwnBook 0 (isolates time management; book.bin
is not in this worktree by default), InstantMoves 1 (default ON, set
explicitly).

Matrix (default):
  latency 200ms: TCs {1+0,3+0,3+2,10+0,15+10} x MoveOverhead {10,150}
                 x TimeMgmt {0,1}
  latency 300ms spot-check: {1+0,3+2} x {10,150} x {0,1}
  latency 0 sanity: 3+0 x {10,150} x {0,1}  (flags must be 0)
  2 replicates per cell, GM colour alternates (rep0=White, rep1=Black).

Parallelism: multiprocessing pool, max 3 workers by default; workers are
pinned to distinct logical cores via psutil cpu_affinity (ctypes fallback)
when workers > 1. Jobs are queued longest-first (LPT heuristic by TC size).
With --workers 1 the run is sequential.

Output: per-game JSONL (flushed as games complete) + summary JSON.
"""
import argparse
import ctypes
import json
import os
import random
import re
import subprocess
import sys
import time
import zlib
from multiprocessing import Pool

import chess

MATE_CP = 100000
RESIGN_CP = 1200
RESIGN_STREAK = 3
PLY_CAP = 240
PIECE_VAL = {chess.PAWN: 100, chess.KNIGHT: 320, chess.BISHOP: 330,
             chess.ROOK: 500, chess.QUEEN: 900, chess.KING: 0}

# Lichess notation: initial time in MINUTES, increment in seconds.
TCS = {"1+0": (60, 0), "3+0": (180, 0), "3+2": (180, 2), "10+0": (600, 0),
       "15+10": (900, 10)}


def set_affinity(core):
    """Best-effort pinning of this process (children inherit on Windows)."""
    try:
        import psutil
        psutil.Process().cpu_affinity([core])
        return f"psutil:{core}"
    except Exception:
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.GetCurrentProcess()
            if kernel32.SetProcessAffinityMask(handle, 1 << core):
                return f"ctypes:{core}"
            return "ctypes-failed"
        except Exception:
            return "unavailable"


PH_INC = {chess.PAWN: 0, chess.KNIGHT: 1, chess.BISHOP: 1,
          chess.ROOK: 2, chess.QUEEN: 4, chess.KING: 0}


def board_phase(board):
    """Tapered game phase [0..24], matching src/position.h phIncTab."""
    ph = 0
    for pt, inc in PH_INC.items():
        if inc:
            ph += inc * (len(board.pieces(pt, chess.WHITE)) + len(board.pieces(pt, chess.BLACK)))
    return min(24, ph)


def expected_hard_ms(board, remaining_after_lat, move_overhead, inc_ms,
                     phase_time=True, time_div=30, time_div_sd=40):
    """Mirror src/uci.h computeClock() for the response-timeout guard."""
    t_eff = max(0.0, remaining_after_lat - move_overhead)
    if t_eff < 5:
        return max(1.0, min(5.0, t_eff))
    if phase_time:
        ph = board_phase(board)
        base_div = time_div_sd if inc_ms == 0 else time_div
        div = max(10, base_div * (26 + ph) // 50)
    else:
        div = time_div
    soft = min(t_eff / div + inc_ms * 0.75, t_eff / 3.0)
    if phase_time and inc_ms == 0:
        hard = min(soft * 3.0, t_eff / 5.0)
    else:
        hard = min(soft * 4.0, t_eff * 2.0 / 5.0)
    return max(hard, 5.0)


def material_cp(board, gm_color):
    s = 0
    for pt, v in PIECE_VAL.items():
        s += v * len(board.pieces(pt, gm_color))
        s -= v * len(board.pieces(pt, not gm_color))
    return s


def run_game(job):
    """Play one game; return per-game record dict (also carries move rows)."""
    tc_name, move_overhead, time_mgmt, latency_ms, rep, engine = job["key"]
    base_s, inc_s = TCS[tc_name]
    gm_color = chess.WHITE if rep % 2 == 0 else chess.BLACK
    # Paired seed: identical across MoveOverhead/TimeMgmt arms of a cell so
    # opponent randomness is matched (diverges only as GM moves diverge).
    seed = zlib.crc32(f"{tc_name}|{latency_ms}|{rep}".encode())
    rng_opp = random.Random(seed)
    rng_lat = random.Random(seed + 99991)
    affinity = job.get("affinity", "off")
    if affinity != "off":
        affinity = set_affinity(int(affinity))

    rec = {
        "tc": tc_name, "base_s": base_s, "inc_s": inc_s,
        "move_overhead": move_overhead, "time_mgmt": time_mgmt,
        "latency_ms": latency_ms, "rep": rep,
        "gm_color": "white" if gm_color else "black",
        "seed": seed, "affinity": affinity,
        "result": None, "flag": 0, "timeout": 0, "illegal": 0,
        "reached240": 0, "plies": 0, "gm_moves": 0, "moves": [],
        "error": None,
    }
    board = chess.Board()
    moves_uci = []
    gm_remaining = float(base_s * 1000)
    opp_moves = 0
    base_ms, inc_ms = base_s * 1000, inc_s * 1000
    resign_streak = 0

    proc = None
    try:
        proc = subprocess.Popen(
            [engine], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, bufsize=1)
        reader = proc.stdout

        def send(line):
            proc.stdin.write(line + "\n")
            proc.stdin.flush()

        def read_until(token, deadline):
            last_info = None
            while True:
                if time.time() > deadline:
                    return None, last_info
                line = reader.readline()
                if not line:
                    return None, last_info
                last_info = line if line.startswith("info depth") else last_info
                if line.strip().startswith(token):
                    return line.strip(), last_info

        send("uci")
        dl = time.time() + 15
        while time.time() < dl:
            line = reader.readline()
            if not line or line.strip() == "uciok":
                break
        for name, val in (("MoveOverhead", move_overhead), ("TimeMgmt", time_mgmt),
                          ("TimeShare", 0), ("Hash", 128), ("OwnBook", 0),
                          ("InstantMoves", 1)):
            send(f"setoption name {name} value {val}")
        send("isready")
        got, _ = read_until("readyok", time.time() + 30)
        if got is None:
            raise RuntimeError("engine did not answer isready")

        while board.ply() < PLY_CAP:
            if board.is_game_over():
                rec["result"] = "gameover:" + str(board.outcome())
                break
            if board.turn == gm_color:
                # --- injected latency (elapses against GM clock) ---
                lat_sample = latency_ms * rng_lat.uniform(0.8, 1.2) if latency_ms else 0.0
                t_lat0 = time.time()
                if lat_sample > 0:
                    time.sleep(lat_sample / 1000.0)
                lat_actual = (time.time() - t_lat0) * 1000.0
                remaining_after_lat = gm_remaining - lat_actual
                ply = board.ply()
                if remaining_after_lat <= 0:
                    rec["flag"] = 1
                    rec["result"] = "flag_before_move"
                    break
                opp_remaining = base_ms + inc_ms * opp_moves
                pos = "position startpos"
                if moves_uci:
                    pos += " moves " + " ".join(moves_uci)
                send(pos)
                if gm_color == chess.WHITE:
                    go = (f"go wtime {int(remaining_after_lat)} "
                          f"btime {int(opp_remaining)} winc {inc_ms} binc {inc_ms}")
                else:
                    go = (f"go wtime {int(opp_remaining)} "
                          f"btime {int(remaining_after_lat)} winc {inc_ms} binc {inc_ms}")
                # expected hard cap matching src/uci.h computeClock() -> generous response timeout
                hard = expected_hard_ms(board, remaining_after_lat, move_overhead, inc_ms)
                send(go)
                t_send = time.time()
                best, last_info = read_until(
                    "bestmove", t_send + (hard + 10000) / 1000.0)
                wall_ms = (time.time() - t_send) * 1000.0
                if best is None:
                    rec["timeout"] = 1
                    rec["result"] = "timeout_no_bestmove"
                    break
                parts = best.split()
                mv_uci = parts[1] if len(parts) > 1 else "0000"
                try:
                    mv = chess.Move.from_uci(mv_uci)
                except Exception:
                    mv = None
                if mv is None or mv not in board.legal_moves:
                    rec["illegal"] = 1
                    rec["result"] = f"illegal:{mv_uci}"
                    break
                reported_ms, score_cp = None, None
                if last_info:
                    m = re.search(r"score (cp|mate) (-?\d+).*? time (\d+)", last_info)
                    if m:
                        reported_ms = int(m.group(3))
                        if m.group(1) == "cp":
                            score_cp = int(m.group(2))
                        else:
                            mate_n = int(m.group(2))
                            score_cp = (MATE_CP - abs(mate_n)) * (1 if mate_n > 0 else -1)
                charge = lat_actual + wall_ms
                remaining_before = gm_remaining
                gm_remaining = gm_remaining - charge
                rec["moves"].append({
                    "ply": ply, "latency_ms": round(lat_actual, 1),
                    "wall_ms": round(wall_ms, 1),
                    "reported_ms": reported_ms, "charge_ms": round(charge, 1),
                    "score_cp": score_cp,
                    "remaining_before": round(remaining_before, 1),
                    "remaining_after": round(gm_remaining, 1),
                })
                rec["gm_moves"] += 1
                board.push(mv)
                moves_uci.append(mv_uci)
                if gm_remaining <= 0:
                    rec["flag"] = 1
                    rec["result"] = "flag_after_move"
                    break
                gm_remaining += inc_ms
                # opponent resign rule (engine score if any, else material)
                eff = score_cp if score_cp is not None else material_cp(board, gm_color)
                resign_streak = resign_streak + 1 if eff > RESIGN_CP else 0
                if resign_streak >= RESIGN_STREAK:
                    rec["result"] = "opp_resign"
                    break
                if board.is_game_over():
                    rec["result"] = "gameover:" + str(board.outcome())
                    break
            else:
                legal = list(board.legal_moves)
                if not legal:
                    rec["result"] = "gameover:" + str(board.outcome())
                    break
                mv = rng_opp.choice(legal)
                board.push(mv)
                moves_uci.append(mv.uci())
                opp_moves += 1
                if board.is_game_over():
                    rec["result"] = "gameover:" + str(board.outcome())
                    break
        else:
            rec["reached240"] = 1
            rec["result"] = "ply240_cap"
        if board.ply() >= PLY_CAP and rec["result"] == "ply240_cap":
            rec["reached240"] = 1
        rec["plies"] = board.ply()
        if rec["result"] is None:
            rec["result"] = "ply240_cap" if board.ply() >= PLY_CAP else "ended"
    except Exception as exc:  # per-game isolation: record and continue
        rec["error"] = f"{type(exc).__name__}: {exc}"
        rec["result"] = rec["result"] or "error"
    finally:
        if proc is not None:
            try:
                proc.stdin.write("quit\n"); proc.stdin.flush()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
    return rec


def build_jobs(engine, reps=2, workers=1, only_tc=None, only_latency=None):
    jobs = []
    def add(tc, lat):
        for mo in (10, 150):
            for tm in (0, 1):
                for rep in range(reps):
                    if only_tc and tc not in only_tc:
                        continue
                    if only_latency is not None and lat != only_latency:
                        continue
                    core = "off"
                    if workers > 1:
                        core = str([0, 2, 4][len(jobs) % workers])
                    jobs.append({"key": (tc, mo, tm, lat, rep, engine),
                                 "affinity": core})
    for tc in ("1+0", "3+0", "3+2", "10+0", "15+10"):
        add(tc, 200)
    for tc in ("1+0", "3+2"):
        add(tc, 300)
    add("3+0", 0)
    # LPT: longest TCs first so the pool tail is not a 15+10 straggler.
    def est(j):
        tc = j["key"][0]
        b, i = TCS[tc]
        return b * 1000 + i * 1000 * 40
    jobs.sort(key=est, reverse=True)
    return jobs


def phase_of(ply):
    return "early" if ply < 20 else ("mid" if ply <= 60 else "late")


def summarise(records):
    cells = {}
    for r in records:
        k = (r["tc"], r["move_overhead"], r["time_mgmt"], r["latency_ms"])
        c = cells.setdefault(k, {
            "tc": r["tc"], "move_overhead": r["move_overhead"],
            "time_mgmt": r["time_mgmt"], "latency_ms": r["latency_ms"],
            "games": 0, "flags": 0, "timeouts": 0, "illegal": 0,
            "reached240": 0, "resigns": 0, "plies_sum": 0, "gm_moves": 0,
            "final_remaining_sum": 0.0, "min_remaining_sum": 0.0,
            "phases": {p: {"n": 0, "charge_ms": 0.0, "wall_ms": 0.0}
                       for p in ("early", "mid", "late")},
        })
        c["games"] += 1
        c["flags"] += r["flag"]; c["timeouts"] += r["timeout"]
        c["illegal"] += r["illegal"]; c["reached240"] += r["reached240"]
        c["resigns"] += 1 if r["result"] == "opp_resign" else 0
        c["plies_sum"] += r["plies"]; c["gm_moves"] += r["gm_moves"]
        if r["moves"]:
            rems = [m["remaining_after"] for m in r["moves"]]
            c["final_remaining_sum"] += rems[-1]
            c["min_remaining_sum"] += min(rems)
        for m in r["moves"]:
            p = c["phases"][phase_of(m["ply"])]
            p["n"] += 1; p["charge_ms"] += m["charge_ms"]; p["wall_ms"] += m["wall_ms"]
    out = []
    for k in sorted(cells, key=lambda x: (x[3], x[0], x[1], x[2])):
        c = cells[k]
        ph = {}
        for p, d in c["phases"].items():
            ph[p] = {"n": d["n"],
                     "avg_charge_ms": round(d["charge_ms"] / d["n"], 1) if d["n"] else None,
                     "avg_wall_ms": round(d["wall_ms"] / d["n"], 1) if d["n"] else None}
        out.append({kk: c[kk] for kk in
                    ("tc", "move_overhead", "time_mgmt", "latency_ms", "games",
                     "flags", "timeouts", "illegal", "reached240", "resigns",
                     "gm_moves")} |
                   {"avg_plies": round(c["plies_sum"] / c["games"], 1) if c["games"] else None,
                    "avg_final_remaining_ms": round(c["final_remaining_sum"] / c["games"], 1) if c["games"] else None,
                    "avg_min_remaining_ms": round(c["min_remaining_sum"] / c["games"], 1) if c["games"] else None,
                    "phases": ph})
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--engine", default="gm_clock.exe" if os.name == "nt" else "./gm_clock")
    ap.add_argument("--out", default="clock_results.jsonl")
    ap.add_argument("--summary", default="clock_summary.json")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--only-tc", nargs="*", default=None)
    ap.add_argument("--only-latency", type=int, default=None)
    args = ap.parse_args()

    if args.workers < 1:
        ap.error("--workers must be >= 1")
    if args.reps < 1:
        ap.error("--reps must be >= 1")
    if args.only_latency is not None and args.only_latency < 0:
        ap.error("--only-latency must be >= 0")
    if args.only_tc:
        bad = [tc for tc in args.only_tc if tc not in TCS]
        if bad:
            ap.error(f"unknown --only-tc value(s): {bad} (valid: {sorted(TCS)})")
    if not os.path.isfile(args.engine):
        ap.error(f"engine binary not found: {args.engine}")

    jobs = build_jobs(args.engine, reps=args.reps, workers=args.workers,
                      only_tc=args.only_tc, only_latency=args.only_latency)
    print(f"jobs={len(jobs)} workers={args.workers} engine={args.engine}", flush=True)
    records = []
    t0 = time.time()
    with open(args.out, "a", encoding="utf-8") as fh:
        def handle(rec):
            records.append(rec)
            fh.write(json.dumps(rec) + "\n"); fh.flush()
            print(f"done tc={rec['tc']} MO={rec['move_overhead']} TM={rec['time_mgmt']} "
                  f"lat={rec['latency_ms']} rep={rec['rep']} color={rec['gm_color']} "
                  f"plies={rec['plies']} flag={rec['flag']} result={rec['result']} "
                  f"err={rec['error']} elapsed={time.time()-t0:.0f}s", flush=True)
        if args.workers > 1:
            with Pool(args.workers) as pool:
                for rec in pool.imap_unordered(run_game, jobs, chunksize=1):
                    handle(rec)
        else:
            for j in jobs:
                handle(run_game(j))
    summary = summarise(records)
    with open(args.summary, "w", encoding="utf-8") as fh:
        json.dump({"cells": summary, "runtime_s": round(time.time() - t0, 1),
                   "games": len(records)}, fh, indent=1)
    print(json.dumps(summary, indent=1))
    print(f"TOTAL games={len(records)} runtime_s={time.time()-t0:.0f}")


if __name__ == "__main__":
    main()
