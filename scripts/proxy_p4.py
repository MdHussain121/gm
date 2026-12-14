#!/usr/bin/env python3
"""P4 bench nodes-to-depth & move-stability proxy runner.

Runs the 33-position GM bench suite at multiple depths (default: 6,8,10,11,12,13,14),
computes total/mean nodes-to-depth and bestmove stability between depth N and
depth N+4 (e.g. 6->10, 8->12, 10->14).

Supports `engine bench <d>` (when no --opt is given) or UCI `go depth <d>`
(automatically selected when --opt NAME=VALUE is passed, or via --mode uci).

CLI: --engine --out [--depths 6,8,10,11,12,13,14] [--opt NAME=VALUE ...]
     [--mode auto|bench|uci] [--workers 1] [--limit N]
"""
import argparse
import json
import os
import queue
import re
import subprocess
import threading

BENCH_FENS = [
    "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
    "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
    "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1",
    "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1",
    "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8",
    "r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10",
    "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1",
    "rnbqkb1r/1p2pppp/p2p1n2/8/3NP3/2N5/PPP2PPP/R1BQKB1R w KQkq - 0 6",
    "r1bqk2r/2p1bppp/p1np1n2/1p2p3/4P3/1B3N2/PPPP1PPP/RNBQR1K1 w kq - 0 8",
    "r1bqk2r/pppp1ppp/2n2n2/8/1bBPP3/5N2/PP3PPP/RNBQK2R w KQkq - 1 7",
    "rnbqkb1r/pp1n1ppp/4p3/2ppP3/3P1P2/2N5/PPP3PP/R1BQKBNR w KQkq - 0 6",
    "rn1qkbnr/pp2pppp/2p5/5b2/3PN3/8/PPP2PPP/R1BQKBNR w KQkq - 1 5",
    "rnbq1rk1/ppp1bppp/4pn2/3p2B1/2PP4/2N1P3/PP3PPP/R2QKBNR w KQ - 1 6",
    "rnbq1rk1/ppp2pbp/3p1np1/4p3/2PPP3/2N2N2/PP2BPPP/R1BQK2R w KQ - 0 7",
    "rnbqkb1r/ppp2ppp/8/3np3/8/2N3P1/PP1PPP1P/R1BQKBNR w KQkq - 0 5",
    "r1bq1rk1/pp2bppp/2n1pn2/2Pp4/2P5/2NBPN2/PP3PPP/R1BQK2R w KQ - 1 8",
    "r1bq1rk1/pp2ppbp/2np1np1/1B6/3PP3/2N2N2/PP3PPP/R1BQ1RK1 w - - 2 9",
    "rnbq1rk1/ppp2pbp/3p1np1/4p3/2PP4/2N1P1P1/PP3PBP/R1BQK1NR w KQ - 0 7",
    "8/3k4/8/3P4/8/8/5P2/4K3 w - - 0 1",
    "r7/8/4k3/8/8/8/8/R3K3 w - - 0 1",
    "6k1/8/6K1/8/8/8/8/7Q w - - 0 1",
    "8/8/8/2k5/2P5/8/8/4K3 w - - 0 1",
    "2b4k/8/8/3p4/3P4/8/8/2B1K3 w - - 0 1",
    "3b3k/8/8/3p4/3P4/8/8/2B1K3 w - - 0 1",
    "8/5k2/3p4/1p1Pp2p/pP2Pp1P/P4PP1/8/4K2R w K - 0 1",
    "8/5k2/3p4/1p1Pp2p/pP2Pp1P/P4PP1/8/4K3 w - - 0 1",
    "4q1k1/5ppp/8/8/8/8/5PPP/4Q1K1 w - - 0 1",
    "8/8/1p3k2/1Pp5/P1P5/8/6K1/8 w - - 0 1",
    "8/5k2/3p1p2/3n1P2/3N1P2/8/5K2/8 w - - 0 1",
    "rnb2rk1/pp1bppbp/2n2np1/8/3PP3/2N2N2/PP3PPP/R1BQ1RK1 w - - 0 1",
    "8/2k3b1/8/3p4/3P4/8/2B1K3/8 w - - 0 1",
    "2rr1k1r/pp1bppbp/2n2np1/q7/3PP3/2N2N2/PP3PPP/R1BQ1RK1 w - - 0 1",
    "6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1",
]


class UCI:
    def __init__(self, path, threads=1, hash_mb=128, options=None):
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

    def go_depth(self, fen, depth):
        self.send("ucinewgame")
        self.send("isready")
        self.wait_for("readyok")
        self.send(f"position fen {fen}")
        self.send(f"go depth {depth}")
        nodes = 0
        time_ms = 0
        score = None
        while True:
            raw = self.p.stdout.readline()
            if raw == "":
                raise RuntimeError(f"EOF during go depth {depth}")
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
                    elif tok == "cp" and i + 1 < len(parts):
                        try:
                            score = int(parts[i + 1])
                        except ValueError:
                            pass
            elif line.startswith("bestmove"):
                parts = line.split()
                bm = parts[1] if len(parts) > 1 else "(none)"
                return {"bestmove": bm, "nodes": nodes, "score": score, "ms": time_ms}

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


_RE_BENCH_POS = re.compile(
    r"^bench\s+(\d+)\s+nodes\s+(\d+)\s+bestmove\s+(\S+)\s+score\s+(-?\d+)\s+ms\s+(\d+)"
)
_RE_BENCH_SIG = re.compile(
    r"^bench-signature\s+([0-9a-fA-F]+)\s+total-nodes\s+(\d+)\s+total-ms\s+(\d+)\s+nps\s+(\d+)\s+positions\s+(\d+)\s+depth\s+(\d+)"
)


def run_bench_cli(engine, depth, limit):
    cmd = [engine, "bench", str(depth)]
    if limit is not None:
        cmd.append(str(limit))
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    pos_rows = {}
    sig_info = None
    for raw in proc.stdout.splitlines():
        line = raw.strip()
        m = _RE_BENCH_POS.match(line)
        if m:
            idx = int(m.group(1))
            pos_rows[idx] = {
                "bestmove": m.group(3),
                "nodes": int(m.group(2)),
                "score": int(m.group(4)),
                "ms": int(m.group(5)),
            }
            continue
        m_sig = _RE_BENCH_SIG.match(line)
        if m_sig:
            sig_info = {
                "signature": m_sig.group(1),
                "total_nodes": int(m_sig.group(2)),
                "total_ms": int(m_sig.group(3)),
                "nps": int(m_sig.group(4)),
            }
    return pos_rows, sig_info


def run_uci_depth(engine, fens, depth, workers, threads, hash_mb, opts):
    results_by_idx = {}
    versions = set()
    lock = threading.Lock()
    work = queue.Queue()
    for i, fen in enumerate(fens):
        work.put((i, fen))

    def worker():
        eng = UCI(engine, threads=threads, hash_mb=hash_mb, options=opts)
        with lock:
            versions.add(eng.version)
        try:
            while True:
                try:
                    i, fen = work.get_nowait()
                except queue.Empty:
                    break
                res = eng.go_depth(fen, depth)
                with lock:
                    results_by_idx[i] = res
        finally:
            eng.close()

    ts = [threading.Thread(target=worker, daemon=True) for _ in range(workers)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()

    tot_nodes = sum(r["nodes"] for r in results_by_idx.values())
    tot_ms = sum(r["ms"] for r in results_by_idx.values())
    nps = int(tot_nodes * 1000 / tot_ms) if tot_ms > 0 else 0
    sig_info = {
        "signature": None,
        "total_nodes": tot_nodes,
        "total_ms": tot_ms,
        "nps": nps,
    }
    return results_by_idx, sig_info, sorted(v for v in versions if v)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--depths", default="6,8,10,11,12,13,14",
                    help="Comma-separated depths to run")
    ap.add_argument("--stability-pairs", default=None,
                    help="Comma-separated N:M pairs (default: all d:d+4 in --depths)")
    ap.add_argument("--mode", choices=["auto", "bench", "uci"], default="auto")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--threads", type=int, default=1)
    ap.add_argument("--hash-mb", type=int, default=128)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--opt", action="append", default=[], metavar="NAME=VALUE",
                    help="Repeatable UCI setoption (forces uci mode)")
    args = ap.parse_args()

    opts = parse_opts(args.opt)
    depths = sorted({int(x.strip()) for x in args.depths.split(",") if x.strip()})
    if not depths:
        raise SystemExit("No depths specified")

    if args.stability_pairs:
        pairs = []
        for item in args.stability_pairs.split(","):
            a, b = item.strip().split(":")
            pairs.append((int(a), int(b)))
    else:
        dset = set(depths)
        pairs = [(d, d + 4) for d in depths if (d + 4) in dset]

    mode = args.mode
    if mode == "auto":
        mode = "uci" if (opts or args.hash_mb != 128 or args.threads != 1) else "bench"
    if mode == "bench" and opts:
        raise SystemExit("--mode bench cannot be used with --opt (use --mode uci or auto)")

    fens = BENCH_FENS[:args.limit] if args.limit is not None else list(BENCH_FENS)
    n_pos = len(fens)

    per_pos = [{"idx": i, "fen": fen, "by_depth": {}} for i, fen in enumerate(fens)]
    nodes_by_depth = {}
    versions = []

    for d in depths:
        if mode == "bench":
            pos_rows, sig_info = run_bench_cli(args.engine, d, args.limit)
        else:
            pos_rows, sig_info, vers = run_uci_depth(
                args.engine, fens, d, args.workers, args.threads, args.hash_mb, opts
            )
            if vers:
                versions = vers
        for i in range(n_pos):
            per_pos[i]["by_depth"][str(d)] = pos_rows[i]
        tot_n = sig_info["total_nodes"]
        nodes_by_depth[str(d)] = {
            "total_nodes": tot_n,
            "mean_nodes": round(tot_n / n_pos, 2) if n_pos else None,
            "total_ms": sig_info["total_ms"],
            "nps": sig_info["nps"],
            "signature": sig_info["signature"],
        }

    stability = {}
    for d_low, d_high in pairs:
        matches = 0
        for p in per_pos:
            bm_low = p["by_depth"][str(d_low)]["bestmove"]
            bm_high = p["by_depth"][str(d_high)]["bestmove"]
            if bm_low == bm_high:
                matches += 1
        stability[f"{d_low}->{d_high}"] = {
            "d_low": d_low,
            "d_high": d_high,
            "matches": matches,
            "total": n_pos,
            "stability_pct": round(100.0 * matches / n_pos, 2) if n_pos else None,
        }

    summary = {
        "engine": args.engine,
        "engine_versions": versions,
        "engine_options": dict(opts),
        "mode": mode,
        "n_positions": n_pos,
        "depths": depths,
        "nodes_by_depth": nodes_by_depth,
        "stability": stability,
        "per_position": per_pos,
    }
    out_dir = os.path.dirname(os.path.abspath(args.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    print(json.dumps({k: v for k, v in summary.items() if k != "per_position"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
