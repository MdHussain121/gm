#!/usr/bin/env python3
"""Label P2 positions with Stockfish at fixed depth.

Each output JSONL record stores the side-to-move-relative evaluation:
  eval_cp   : STM-relative centipawns (null when the score is mate)
  mate_in   : mate-in-N for the side to move (negative = STM gets mated; null if cp)
Nodes/time are the final-info values of the depth-limited search.
Resumable: FENs already present in --out are skipped.
Timebox: after --probe positions have been labelled this run, the wall-clock
rate is projected; if finishing everything would exceed --timebox-seconds,
labelling stops at the largest count projected to fit (never silently
lowering depth). A margin factor (--safety, default 0.95) is applied.
"""
import argparse
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time

SF_DEFAULT = os.environ.get("STOCKFISH") or shutil.which("stockfish") or "stockfish"


class Engine:
    def __init__(self, path, hash_mb=128):
        self.p = subprocess.Popen([path], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, bufsize=1)
        self.version = None
        self.uci()
        self.send(f"setoption name Threads value 1")
        self.send(f"setoption name Hash value {hash_mb}")
        self.send("isready")
        self.wait_for("readyok")

    def send(self, cmd):
        self.p.stdin.write(cmd + "\n")
        self.p.stdin.flush()

    def uci(self):
        self.send("uci")
        while True:
            raw = self.p.stdout.readline()
            if raw == "":
                raise RuntimeError("SF EOF during uci")
            line = raw.strip()
            if not line:  # SF prints a blank line in its banner
                continue
            if line.startswith("id name"):
                self.version = line[len("id name"):].strip()
            if line == "uciok":
                break

    def wait_for(self, token):
        while True:
            raw = self.p.stdout.readline()
            if raw == "":
                raise RuntimeError("SF EOF waiting for " + token)
            line = raw.strip()
            if line.startswith(token):
                return line

    def analyse(self, fen, depth):
        self.send(f"position fen {fen}")
        self.send(f"go depth {depth}")
        score = None
        nodes = None
        while True:
            raw = self.p.stdout.readline()
            if raw == "":
                raise RuntimeError("SF EOF during go")
            line = raw.strip()
            if not line:
                continue
            if line.startswith("info ") and " score " in line:
                parts = line.split()
                score = {"cp": None, "mate": None}
                for i, tok in enumerate(parts):
                    if tok == "cp" and i + 1 < len(parts):
                        score["cp"] = int(parts[i + 1])
                    if tok == "mate" and i + 1 < len(parts):
                        score["mate"] = int(parts[i + 1])
                    if tok == "nodes" and i + 1 < len(parts):
                        nodes = int(parts[i + 1])
            if line.startswith("bestmove"):
                mv = line.split()[1] if len(line.split()) > 1 else "(none)"
                return mv, score, nodes

    def close(self):
        try:
            self.send("quit")
            self.p.wait(timeout=10)
        except Exception:
            self.p.kill()


def load_positions(path):
    out, src = [], None
    for raw in open(path):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            if "src=" in line:
                src = line[1:].strip()
            continue
        out.append({"fen": line, "src": src})
        src = None
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--positions", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--sf", default=SF_DEFAULT)
    ap.add_argument("--depth", type=int, default=18)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--hash", type=int, default=128)
    ap.add_argument("--probe", type=int, default=100,
                    help="labelled-this-run count at which the timebox projection is made")
    ap.add_argument("--timebox-seconds", type=float, default=3000.0)
    ap.add_argument("--safety", type=float, default=0.95)
    ap.add_argument("--limit", type=int, default=None,
                    help="hard cap on positions labelled this run (overrides projection)")
    args = ap.parse_args()

    positions = load_positions(args.positions)
    done = set()
    if os.path.exists(args.out):
        for raw in open(args.out):
            try:
                done.add(json.loads(raw)["fen"])
            except Exception:
                pass
    todo = [p for p in positions if p["fen"] not in done]
    print(f"positions={len(positions)} already_done={len(done)} todo={len(todo)} "
          f"depth={args.depth} workers={args.workers}", flush=True)
    if not todo:
        return 0

    start = time.time()
    lock = threading.Lock()
    fh = open(args.out, "a", buffering=1)
    state = {"labelled": 0, "stop": False, "cap": args.limit, "versions": set()}
    work = queue.Queue()
    for i, p in enumerate(todo):
        work.put((i, p))

    def worker(wid):
        eng = Engine(args.sf, args.hash)
        with lock:
            state["versions"].add(eng.version)
        errors = 0
        while True:
            with lock:
                if state["stop"]:
                    break
                if state["cap"] is not None and state["labelled"] >= state["cap"]:
                    break
            try:
                i, p = work.get_nowait()
            except queue.Empty:
                break
            # queue items taken before a cap decision are still finished;
            # the cap is enforced via the state check at loop top between items.
            try:
                t0 = time.time()
                bm, score, nodes = eng.analyse(p["fen"], args.depth)
                ms = int((time.time() - t0) * 1000)
            except Exception as e:  # restart engine once on failure
                errors += 1
                print(f"[w{wid}] error {e!r} (restart {errors})", flush=True)
                try:
                    eng.close()
                except Exception:
                    pass
                eng = Engine(args.sf, args.hash)
                bm, score, nodes = eng.analyse(p["fen"], args.depth)
                ms = 0
            rec = {
                "fen": p["fen"], "src": p["src"], "depth": args.depth,
                "best_move": bm,
                "eval_cp": score["cp"] if score else None,
                "mate_in": score["mate"] if score else None,
                "eval_kind": ("mate" if score and score["mate"] is not None
                              else "cp" if score else "none"),
                "nodes": nodes, "time_ms": ms,
                "comment": "eval_cp/mate_in are side-to-move relative (UCI convention)",
            }
            with lock:
                fh.write(json.dumps(rec) + "\n")
                state["labelled"] += 1
                n = state["labelled"]
                # Timebox projection once, after the probe batch completes this run.
                if (args.limit is None and n == args.probe and not state["stop"]):
                    elapsed = time.time() - start
                    rate = n / elapsed if elapsed > 0 else 0
                    projected_total = len(todo) / rate if rate else float("inf")
                    print(f"[probe] {n} labelled in {elapsed:.1f}s "
                          f"rate={rate:.3f} pos/s projected_all={projected_total/60:.1f}min", flush=True)
                    if projected_total > args.timebox_seconds:
                        cap = int(rate * args.timebox_seconds * args.safety)
                        state["cap"] = max(cap, n)
                        print(f"[probe] over timebox -> cap this run at {state['cap']} "
                              f"(of {len(todo)} todo); depth unchanged", flush=True)
                if n % 50 == 0:
                    elapsed = time.time() - start
                    print(f"[{n}/{len(todo)}] elapsed={elapsed:.0f}s "
                          f"rate={n/elapsed:.3f} pos/s eta={(len(todo)-n)/(n/elapsed)/60:.1f}min cap={state['cap']}",
                          flush=True)
        eng.close()

    threads = [threading.Thread(target=worker, args=(w,), daemon=True)
               for w in range(args.workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    fh.close()
    elapsed = time.time() - start
    total_done = len(done) + state["labelled"]
    print(json.dumps({
        "labelled_this_run": state["labelled"], "elapsed_s": round(elapsed, 1),
        "rate_pos_per_s": round(state["labelled"] / elapsed, 4) if elapsed else None,
        "total_done_including_prior": total_done,
        "todo_total": len(todo), "cap_this_run": state["cap"],
        "depth": args.depth, "sf_versions": sorted(v for v in state["versions"] if v),
    }, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
