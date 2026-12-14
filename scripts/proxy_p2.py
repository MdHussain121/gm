#!/usr/bin/env python3
"""P2 strength-proxy runner.

For each labelled position: run the candidate engine at a fixed
`go movetime <ms>` (default 50 ms), then score its move with Stockfish.

Deviation from a depth-18-every-move spec (documented, deliberate):
the engine move's quality is evaluated by SF at --sf-depth (default 14)
from the *resulting* position, not at depth 18. Depth 18 is used only for
the stored labels (given). This keeps a full-suite run affordable while
the label side remains depth 18.

Loss definition (all values side-to-move relative to the position before
the move, UCI convention):
  label_cp   = label eval converted to cp (mate -> +/-CAP)
  engine_value = -(SF child eval, STM-relative to the child) converted to cp
                 (checkmate by the engine move -> +CAP; stalemate/draw -> 0)
  loss = max(0, label_cp - engine_value)
CAP (--cap, default 1500) bounds mate scores so a handful of mates cannot
dominate the mean; agreement/blunder rates are unaffected by the cap choice
except that a mate-value loss saturates at CAP (>150, so still a blunder).

CLI: --engine --labels --out [--sf --movetime-ms --sf-depth --limit --workers --opt NAME=VALUE]
Writes a JSON summary (incl. per-position records) to --out.
"""
import argparse
import json
import os
import queue
import shutil
import statistics
import subprocess
import threading

import chess

SF_DEFAULT = os.environ.get("STOCKFISH") or shutil.which("stockfish") or "stockfish"


class UCI:
    def __init__(self, path, threads=1, hash_mb=64, options=None):
        self.p = subprocess.Popen([path], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, bufsize=1)
        self.options = set()
        self.version = None
        self.send("uci")
        while True:
            raw = self.p.stdout.readline()
            if raw == "":
                raise RuntimeError(f"EOF during uci handshake: {path}")
            line = raw.strip()
            if not line:  # engines may print a blank line in the banner
                continue
            if line.startswith("id name"):
                self.version = line[len("id name"):].strip()
            if line.startswith("option name "):
                opt_name = line[len("option name "):].split(" type ", 1)[0].strip()
                if opt_name:
                    self.options.add(opt_name)
            if line == "uciok":
                break
        if "Threads" in self.options:
            self.send(f"setoption name Threads value {threads}")
        if "Hash" in self.options:
            self.send(f"setoption name Hash value {hash_mb}")
        for name, val in (options or []):
            if name not in self.options:
                raise ValueError(f"Unknown UCI option {name!r} for {path}")
            self.send(f"setoption name {name} value {val}")
        self.send("isready")
        self.wait_for("readyok")

    def send(self, cmd):
        self.p.stdin.write(cmd + "\n")
        self.p.stdin.flush()

    def wait_for(self, token):
        while True:
            raw = self.p.stdout.readline()
            if raw == "":
                raise RuntimeError("EOF waiting for " + token)
            line = raw.strip()
            if line.startswith(token):
                return line

    def bestmove(self, fen, go_cmd):
        self.send(f"position fen {fen}")
        self.send(go_cmd)
        while True:
            raw = self.p.stdout.readline()
            if raw == "":
                raise RuntimeError("EOF during go")
            line = raw.strip()
            if not line:
                continue
            if line.startswith("bestmove"):
                parts = line.split()
                return parts[1] if len(parts) > 1 else "(none)"

    def analyse(self, fen, depth):
        self.send(f"position fen {fen}")
        self.send(f"go depth {depth}")
        score = None
        while True:
            raw = self.p.stdout.readline()
            if raw == "":
                raise RuntimeError("EOF during go depth")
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
            if line.startswith("bestmove"):
                return score

    def close(self):
        try:
            self.send("quit")
            self.p.wait(timeout=10)
        except Exception:
            self.p.kill()


def to_cp(score, cap):
    """STM-relative UCI score dict -> capped cp (mate saturates at +/-cap)."""
    if score is None:
        return 0
    if score.get("mate") is not None:
        m = score["mate"]
        if m == 0:
            return -cap
        return cap if m > 0 else -cap
    return max(-cap, min(cap, score.get("cp") or 0))


def label_to_cp(rec, cap):
    if rec.get("mate_in") is not None:
        m = int(rec["mate_in"])
        if m == 0:
            return -cap
        return cap if m > 0 else -cap
    if rec.get("eval_cp") is not None:
        return max(-cap, min(cap, int(rec["eval_cp"])))
    return 0


def process_one(engine, sf, rec, args):
    board = chess.Board(rec["fen"])
    label_cp = label_to_cp(rec, args.cap)
    legal_uci = {m.uci() for m in board.legal_moves}
    em = engine.bestmove(rec["fen"], f"go movetime {args.movetime_ms}")
    agree = (em == rec.get("best_move"))
    result = {
        "fen": rec["fen"], "src": rec.get("src"),
        "sf_best_move": rec.get("best_move"), "engine_move": em,
        "agree": bool(agree), "label_cp_capped": label_cp,
    }
    if em not in legal_uci:
        result.update(engine_move_cp=None, cp_loss=args.cap, blunder=True,
                      error=f"illegal/none move {em!r}")
        return result
    board.push_uci(em)
    if board.is_checkmate():
        engine_value = args.cap
    elif board.is_stalemate() or board.is_insufficient_material():
        engine_value = 0
    else:
        child = sf.analyse(board.fen(), args.sf_depth)  # STM = opponent
        engine_value = -to_cp(child, args.cap)
    loss = max(0, label_cp - engine_value)
    result.update(engine_move_cp=engine_value, cp_loss=loss,
                  blunder=bool(loss > 150))
    return result


def parse_opts(raw_opts):
    opts = []
    for item in raw_opts or []:
        if "=" not in item:
            raise SystemExit(f"Invalid --opt {item!r}: expected NAME=VALUE")
        name, val = item.split("=", 1)
        name = name.strip()
        if not name:
            raise SystemExit(f"Invalid --opt {item!r}: empty option name")
        opts.append((name, val))
    return opts


def summarise(results, args, versions, opts):
    losses = [r["cp_loss"] for r in results]
    n = len(results)
    return {
        "engine": args.engine, "labels": args.labels, "sf": args.sf,
        "engine_options": dict(opts),
        "sf_versions": sorted(v for v in versions if v),
        "movetime_ms": args.movetime_ms, "sf_child_depth": args.sf_depth,
        "label_depth_note": "labels carry their own depth field (18 for P2); "
                            "engine-move eval is SF depth --sf-depth from the "
                            "resulting position (documented deviation)",
        "cap_cp": args.cap, "blunder_threshold_cp": 150,
        "n": n,
        "mean_cp_loss": round(statistics.fmean(losses), 2) if n else None,
        "median_cp_loss": statistics.median(losses) if n else None,
        "best_move_agreement_pct": round(100.0 * sum(r["agree"] for r in results) / n, 2) if n else None,
        "blunders": sum(1 for r in results if r["blunder"]),
        "blunder_rate_pct": round(100.0 * sum(r["blunder"] for r in results) / n, 2) if n else None,
        "results": results,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", required=True)
    ap.add_argument("--labels", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--sf", default=SF_DEFAULT)
    ap.add_argument("--movetime-ms", type=int, default=50)
    ap.add_argument("--sf-depth", type=int, default=14)
    ap.add_argument("--cap", type=int, default=1500)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--opt", action="append", default=[], metavar="NAME=VALUE",
                    help="Repeatable UCI setoption for candidate engine")
    args = ap.parse_args()
    opts = parse_opts(args.opt)

    labels = []
    with open(args.labels) as fh:
        for line in fh:
            line = line.strip()
            if line:
                labels.append(json.loads(line))
    if args.limit is not None:
        labels = labels[:args.limit]
    if not labels:
        raise SystemExit("no labels")

    results_by_idx = {}
    versions = set()
    lock = threading.Lock()
    work = queue.Queue()
    for i, rec in enumerate(labels):
        work.put((i, rec))

    def worker():
        eng = UCI(args.engine, options=opts)
        sf = UCI(args.sf)
        with lock:
            versions.add(sf.version)
        while True:
            try:
                i, rec = work.get_nowait()
            except queue.Empty:
                break
            r = process_one(eng, sf, rec, args)
            with lock:
                results_by_idx[i] = r
        eng.close()
        sf.close()

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(args.workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    results = [results_by_idx[i] for i in range(len(labels))]
    summary = summarise(results, args, versions, opts)
    with open(args.out, "w") as fh:
        json.dump(summary, fh, indent=2)
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
