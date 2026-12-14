#!/usr/bin/env python3
"""P3 tactics-solve-rate proxy runner.

Reads a tactics suite (.fen with `# ... sf_best=...` metadata comments, or
.jsonl with `fen` and `best_move` fields), runs the candidate engine on each
position at fixed movetime (default 100 ms) and/or fixed depth (default 10),
and reports solve count & percentage matching `sf_best_move`.

CLI: --engine --out [--input PATH] [--movetime-ms 100] [--depth 10]
     [--workers 1] [--limit N] [--opt NAME=VALUE ...]
"""
import argparse
import json
import os
import queue
import re
import subprocess
import threading


class UCI:
    def __init__(self, path, threads=1, hash_mb=64, options=None):
        self.p = subprocess.Popen(
            [path], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, bufsize=1,
        )
        self.options = set()
        self.version = None
        self.send("uci")
        while True:
            raw = self.p.stdout.readline()
            if raw == "":
                raise RuntimeError(f"EOF during uci handshake: {path}")
            line = raw.strip()
            if not line:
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

    def search(self, fen, go_cmd):
        self.send("ucinewgame")
        self.send("isready")
        self.wait_for("readyok")
        self.send(f"position fen {fen}")
        self.send(go_cmd)
        nodes = None
        time_ms = None
        while True:
            raw = self.p.stdout.readline()
            if raw == "":
                raise RuntimeError(f"EOF during {go_cmd}")
            line = raw.strip()
            if not line:
                continue
            if line.startswith("info "):
                parts = line.split()
                for i, tok in enumerate(parts):
                    if tok == "nodes" and i + 1 < len(parts):
                        try:
                            nodes = int(parts[i + 1])
                        except ValueError:
                            pass
                    elif tok == "time" and i + 1 < len(parts):
                        try:
                            time_ms = int(parts[i + 1])
                        except ValueError:
                            pass
            elif line.startswith("bestmove"):
                parts = line.split()
                bm = parts[1] if len(parts) > 1 else "(none)"
                return bm, nodes, time_ms

    def close(self):
        try:
            self.send("quit")
            self.p.wait(timeout=10)
        except Exception:
            self.p.kill()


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


def load_positions(path):
    positions = []
    if path.endswith(".jsonl"):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                bm = rec.get("best_move") or rec.get("sf_best_move")
                if not bm:
                    continue
                positions.append({
                    "fen": rec["fen"],
                    "sf_best_move": bm,
                    "mate_in": rec.get("mate_in"),
                    "src": rec.get("src"),
                })
        return positions

    last_comment = ""
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            if line.startswith("#"):
                last_comment = line
                continue
            m_best = re.search(r"\bsf_best=(\S+)", last_comment)
            if not m_best:
                last_comment = ""
                continue
            m_mate = re.search(r"\bmate_in=(-?\d+)", last_comment)
            m_src = re.search(r"\bsrc=(\S+)", last_comment)
            positions.append({
                "fen": line,
                "sf_best_move": m_best.group(1),
                "mate_in": int(m_mate.group(1)) if m_mate else None,
                "src": m_src.group(1) if m_src else None,
            })
            last_comment = ""
    return positions


def process_one(eng, rec, args):
    out = {
        "fen": rec["fen"],
        "sf_best_move": rec["sf_best_move"],
        "mate_in": rec.get("mate_in"),
        "src": rec.get("src"),
    }
    if args.movetime_ms > 0:
        bm, nodes, tms = eng.search(rec["fen"], f"go movetime {args.movetime_ms}")
        out["movetime_move"] = bm
        out["movetime_solved"] = bool(bm == rec["sf_best_move"])
        out["movetime_nodes"] = nodes
        out["movetime_time_ms"] = tms
    if args.depth > 0:
        bm, nodes, tms = eng.search(rec["fen"], f"go depth {args.depth}")
        out["depth_move"] = bm
        out["depth_solved"] = bool(bm == rec["sf_best_move"])
        out["depth_nodes"] = nodes
        out["depth_time_ms"] = tms
    return out


def summarise(results, args, opts, versions):
    n = len(results)
    summary = {
        "engine": args.engine,
        "engine_versions": sorted(v for v in versions if v),
        "engine_options": dict(opts),
        "input": args.input,
        "n": n,
        "movetime_ms": args.movetime_ms,
        "depth": args.depth,
    }
    if args.movetime_ms > 0:
        solved = sum(1 for r in results if r["movetime_solved"])
        summary["movetime_solved"] = solved
        summary["movetime_solve_pct"] = round(100.0 * solved / n, 2) if n else None
        summary["movetime_total_nodes"] = sum(r["movetime_nodes"] or 0 for r in results)
        summary["movetime_total_ms"] = sum(r["movetime_time_ms"] or 0 for r in results)
    if args.depth > 0:
        solved = sum(1 for r in results if r["depth_solved"])
        summary["depth_solved"] = solved
        summary["depth_solve_pct"] = round(100.0 * solved / n, 2) if n else None
        summary["depth_total_nodes"] = sum(r["depth_nodes"] or 0 for r in results)
        summary["depth_total_ms"] = sum(r["depth_time_ms"] or 0 for r in results)

    mate_keys = sorted({r["mate_in"] for r in results if r.get("mate_in") is not None})
    if mate_keys:
        by_mate = {}
        for mk in mate_keys:
            sub = [r for r in results if r.get("mate_in") == mk]
            entry = {"n": len(sub)}
            if args.movetime_ms > 0:
                ms_s = sum(1 for r in sub if r["movetime_solved"])
                entry["movetime_solved"] = ms_s
                entry["movetime_solve_pct"] = round(100.0 * ms_s / len(sub), 2)
            if args.depth > 0:
                dp_s = sum(1 for r in sub if r["depth_solved"])
                entry["depth_solved"] = dp_s
                entry["depth_solve_pct"] = round(100.0 * dp_s / len(sub), 2)
            by_mate[str(mk)] = entry
        summary["by_mate_in"] = by_mate

    summary["results"] = results
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", required=True)
    ap.add_argument("--input", "--tactics", "--labels", dest="input",
                    default=os.path.join("reports", "opt1", "p2", "tactics.fen"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--movetime-ms", type=int, default=100,
                    help="Fixed movetime in ms (0 to skip)")
    ap.add_argument("--depth", type=int, default=10,
                    help="Fixed depth (0 to skip)")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--threads", type=int, default=1)
    ap.add_argument("--hash-mb", type=int, default=64)
    ap.add_argument("--opt", action="append", default=[], metavar="NAME=VALUE",
                    help="Repeatable UCI setoption for candidate engine")
    args = ap.parse_args()
    opts = parse_opts(args.opt)

    if args.movetime_ms <= 0 and args.depth <= 0:
        raise SystemExit("At least one of --movetime-ms or --depth must be > 0")

    positions = load_positions(args.input)
    if args.limit is not None:
        positions = positions[:args.limit]
    if not positions:
        raise SystemExit(f"No labelled positions found in {args.input}")

    results_by_idx = {}
    versions = set()
    lock = threading.Lock()
    work = queue.Queue()
    for i, rec in enumerate(positions):
        work.put((i, rec))

    def worker():
        eng = UCI(args.engine, threads=args.threads, hash_mb=args.hash_mb, options=opts)
        with lock:
            versions.add(eng.version)
        try:
            while True:
                try:
                    i, rec = work.get_nowait()
                except queue.Empty:
                    break
                r = process_one(eng, rec, args)
                with lock:
                    results_by_idx[i] = r
        finally:
            eng.close()

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(args.workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    results = [results_by_idx[i] for i in range(len(positions))]
    summary = summarise(results, args, opts, versions)
    out_dir = os.path.dirname(os.path.abspath(args.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
