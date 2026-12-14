#!/usr/bin/env python3
"""Merge Cerebellum Light 3Merge Polyglot book with our verified ECO/elite books.

Ownership/coordination: NEW file; does NOT touch tools/build_book.py or
tools/book-data/sf_cache.jsonl (read-only snapshot copy only). All own data
under tools/book-data/book3*.

Plan (orchestrator correction, superseding original brief where conflicting):
- Cerebellum entries are pre-verified by the author (deep SF analysis). A seeded
  600-entry depth-18 sample is a file-integrity AUDIT only: proceed unless gross
  corruption (>20% of sampled moves >100cp below SF19 best, or parse/replay
  failures). Marginal version differences are expected and reported.
- book3.bin = ALL Cerebellum entries as-is (weights preserved) PLUS our
  depth-16-verified ECO (book.bin) and, if present, elite-games (book2.bin)
  moves for (key,move) pairs Cerebellum lacks.
- Depth-22 re-verification applies ONLY to those non-Cerebellum additions:
  tier (a) all White-to-move additions at ply<=12, tier (b) seeded random
  sample of 1000 other addition entries. Drop rules: delta>40cp vs best or
  move eval (mover POV) <-100cp. Dropped White repertoire move -> next-best
  verified candidate at same key (incl. White candidates suppressed by the
  single-move rule at ply<=12 keys) else no White entry for that key.
- White single-move rule applies only to OUR additions: at White-to-move keys
  we keep at most ONE of our moves (corroboration across sources first, then
  source weight). Black additions: all kept (subject to verification).
- Addition weights: source weight reused (v1 ECO frequency weights; book2
  weights if present), floored at 1, capped at 254 when Cerebellum covers the
  key so Cerebellum's 255 stays the BookMode=best choice there. Learn=0.

SF: Stockfish 19, Threads=1/instance, Hash=64MB, MultiPV=3, 4 workers each
pinned to a distinct E-core (masks 1<<8 .. 1<<11, subset of briefed 65280).
Cache: tools/book-data/book3_sf_cache.jsonl (own file, resume-safe).
Mate scores mapped with builder convention mate_to_cp (1500-10*|mate|).
Move eval for moves outside MultiPV top-3: analyse child, negate its best cp.

USER DECISION (final, supersedes all merge scope): DO NOT MERGE ECO/PGN at
all. book3.bin = byte-identical copy of downloaded Cerebellum. The merge/deep
subcommands below are retained only as discarded analysis trail (merge was
never executed; deep was started then killed). Deliverable commands used:
parse, audit, coverage, validate.
"""
import argparse
import collections
import ctypes
import hashlib
import json
import os
import random
import struct
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import chess
import chess.polyglot

ROOT = Path(__file__).resolve().parent.parent
# Audit-mode overrides (Track I): point the unchanged subcommands at an
# external book/data dir (e.g. the main checkout's book.bin) via env vars
# instead of recreating the private tools/book-data tree. Defaults are
# byte-identical to the historical hard-coded paths when unset.
DATA = Path(os.environ.get("GM_BOOK_DATA") or (ROOT / "tools" / "book-data"))
_GM_BOOK = os.environ.get("GM_BOOK_BIN")
CER_7Z = DATA / "book3_src" / "Cerebellum_Light_3Merge_200916.7z"
CER_BIN = Path(_GM_BOOK) if _GM_BOOK else DATA / "book3_src" / "cerebellum" / "Cerebellum_Light_3Merge_200916" / "Cerebellum3Merge.bin"
V1_BIN = Path(os.environ.get("GM_V1_BOOK_BIN") or (DATA / "book.bin"))
V2_BIN = DATA / "book2.bin"
_GM_BOOK3 = os.environ.get("GM_BOOK3_BIN") or _GM_BOOK
BOOK3 = Path(_GM_BOOK3) if _GM_BOOK3 else DATA / "book3.bin"
CACHE = DATA / "book3_sf_cache.jsonl"
SEED = 20261210
SF_EXE = os.environ.get("SF_EXE") or os.environ.get("STOCKFISH") or "stockfish"
DROP_DELTA = 40
DROP_EVAL = -100
BFS_MAX_PLY = 48
ENTRY = struct.Struct(">QHHI")  # key, move, weight, learn


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def mate_to_cp(mate: int) -> int:
    v = 1500 - 10 * clamp(abs(mate), 0, 30)
    return v if mate >= 0 else -v


def encode_move(move: chess.Move) -> int:
    promo = 0
    if move.promotion:
        promo = {chess.KNIGHT: 1, chess.BISHOP: 2, chess.ROOK: 3, chess.QUEEN: 4}[move.promotion]
    return (move.from_square << 6) | move.to_square | (promo << 12)


def pin_affinity(pid: int, mask: int) -> bool:
    if sys.platform != "win32":
        return False
    try:
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x0200, False, pid)
        ok = bool(k32.SetProcessAffinityMask(h, mask))
        k32.CloseHandle(h)
        return ok
    except Exception as e:
        print(f"[warn] pin failed pid={pid}: {e}", file=sys.stderr)
        return False


class SF:
    def __init__(self, core_bit: int):
        self.proc = subprocess.Popen([SF_EXE], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, text=True, bufsize=1)
        self.pinned = pin_affinity(self.proc.pid, 1 << core_bit)
        self._send("uci"); self._wait("uciok")
        self._send("setoption name Threads value 1")
        self._send("setoption name Hash value 64")
        self._send("setoption name MultiPV value 3")
        self._send("isready"); self._wait("readyok")

    def _send(self, s):
        self.proc.stdin.write(s + "\n"); self.proc.stdin.flush()

    def _wait(self, tok):
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("SF EOF waiting " + tok)
            if line.strip().endswith(tok):
                return

    def analyse(self, fen: str, depth: int):
        t0 = time.time()
        self._send(f"position fen {fen}")
        self._send(f"go depth {depth}")
        final, fallback, fb_depth = {}, {}, -1
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("SF EOF in search")
            line = line.strip()
            if line.startswith("bestmove"):
                break
            if not line.startswith("info"):
                continue
            toks = line.split()
            if "depth" not in toks or "pv" not in toks or "score" not in toks:
                continue
            try:
                d = int(toks[toks.index("depth") + 1])
            except Exception:
                continue
            si = toks.index("score")
            if si + 2 >= len(toks):
                continue
            kind, val = toks[si + 1], toks[si + 2]
            if si + 3 < len(toks) and toks[si + 3] in ("lowerbound", "upperbound"):
                continue
            pv = toks[toks.index("pv") + 1:]
            if not pv:
                continue
            mpv = int(toks[toks.index("multipv") + 1]) if "multipv" in toks else 1
            cp = mate_to_cp(int(val)) if kind == "mate" else int(val)
            ent = {"move": pv[0], "cp": cp}
            if d == depth:
                final[mpv] = ent
            if d >= fb_depth:
                fb_depth = d; fallback[mpv] = ent
        pvs = [ (final or fallback)[k] for k in sorted(final or fallback) ]
        return {"fen": fen, "depth": depth, "pvs": pvs, "elapsed_s": round(time.time() - t0, 4)}

    def close(self):
        try:
            self._send("quit"); self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()


class Cache:
    def __init__(self):
        self.map = {}
        if CACHE.exists():
            for line in CACHE.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    r = json.loads(line)
                    self.map[(r["fen"], r["depth"])] = r["pvs"]
        self.lock = threading.Lock()

    def get(self, fen, depth):
        return self.map.get((fen, depth))

    def put_many(self, rows):
        with self.lock:
            with open(CACHE, "a", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r) + "\n")
                    self.map[(r["fen"], r["depth"])] = r["pvs"]


_cache = None


def analyse_many(fens, depth, workers=4):
    """Return dict fen->pvs. Uses cache; missing analysed by pinned pool."""
    global _cache
    if _cache is None:
        _cache = Cache()
    out, missing = {}, []
    for fen in fens:
        pvs = _cache.get(fen, depth)
        if pvs is None:
            missing.append(fen)
        else:
            out[fen] = pvs
    if not missing:
        return out
    missing = sorted(set(missing))
    chunks = [missing[i::workers] for i in range(workers)]
    results = {}

    def run(idx, chunk):
        sf = SF(8 + idx)
        try:
            for fen in chunk:
                r = sf.analyse(fen, depth)
                results[fen] = r
        finally:
            sf.close()

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(run, i, c) for i, c in enumerate(chunks) if c]
        for fu in futs:
            fu.result()
    rows = list(results.values())
    _cache.put_many(rows)
    out.update({fen: r["pvs"] for fen, r in results.items()})
    print(f"[sf] depth={depth} analysed {len(missing)} new pos in {time.time()-t0:.1f}s "
          f"({len(missing)/max(time.time()-t0,0.01):.2f} pos/s wall)", flush=True)
    return out


def move_eval(board: chess.Board, uci: str, analyses: dict, depth: int):
    """(best_cp, move_cp, source) mover-POV. analyses must contain fen and,
    if needed, child fen (caller pre-analyses children)."""
    pvs = analyses[board.fen()]
    if not pvs:
        return None, None, "nopv"
    best = pvs[0]["cp"]
    for pv in pvs:
        if pv["move"] == uci:
            return best, pv["cp"], "multipv3"
    nb = board.copy(); nb.push_uci(uci)
    child = analyses.get(nb.fen())
    if not child:
        return best, None, "missing_child"
    return best, -child[0]["cp"], "result_negated_best"


def child_fens(pairs, analyses, depth):
    """pairs: list[(board,uci)] -> fens of children not determinable from PVs."""
    need = []
    for board, uci in pairs:
        pvs = analyses.get(board.fen(), [])
        if any(pv["move"] == uci for pv in pvs):
            continue
        nb = board.copy(); nb.push_uci(uci)
        need.append(nb.fen())
    return need


def eval_pairs(pairs, depth, workers=4):
    """Two-phase: analyse positions, then any needed children. Returns list of
    dicts {fen,move,best_cp,move_cp,delta,src} aligned with pairs."""
    fens = [b.fen() for b, _ in pairs]
    analyses = analyse_many(fens, depth, workers)
    analyses.update(analyse_many(child_fens(pairs, analyses, depth), depth, workers))
    rows = []
    for board, uci in pairs:
        best, mv, src = move_eval(board, uci, analyses, depth)
        rows.append({"fen": board.fen(), "move": uci, "best_cp": best, "move_cp": mv,
                     "delta": (best - mv) if (best is not None and mv is not None) else None,
                     "src": src, "turn_white": board.turn == chess.WHITE})
    return rows


def open_readers():
    cer = chess.polyglot.open_reader(str(CER_BIN))
    v1 = chess.polyglot.open_reader(str(V1_BIN)) if V1_BIN.exists() else None
    v2 = chess.polyglot.open_reader(str(V2_BIN)) if V2_BIN.exists() else None
    return cer, v1, v2


def reader_moves(reader, board):
    try:
        return [(e.move.uci(), e.weight, e.raw_move) for e in reader.find_all(board, minimum_weight=0)]
    except Exception:
        return []


def bfs_union(max_ply=BFS_MAX_PLY):
    """BFS from startpos following Cerebellum+v1(+v2 if present) moves.
    Returns (pos_by_key {key:(fen,ply)}, cer_edges [(fen,uci,weight)],
             edge_keys)."""
    cer, v1, v2 = open_readers()
    readers = [r for r in (cer, v1, v2) if r is not None]
    start = chess.Board()
    pos = {chess.polyglot.zobrist_hash(start): (start.fen(), 0)}
    frontier = [start]
    cer_edges = []
    for ply in range(max_ply):
        nxt = []
        for bd in frontier:
            cm = reader_moves(cer, bd)
            for uci, w, _ in cm:
                cer_edges.append((bd.fen(), uci, w))
            allu = set(u for u, _, _ in cm)
            for r in readers[1:]:
                allu.update(u for u, _, _ in reader_moves(r, bd))
            for u in allu:
                nb = bd.copy()
                if not nb.push_uci(u):
                    continue
                k = chess.polyglot.zobrist_hash(nb)
                if k not in pos:
                    pos[k] = (nb.fen(), ply + 1)
                    nxt.append(nb)
        frontier = nxt
        if not frontier:
            break
    for r in readers:
        r.close()
    return pos, cer_edges


def deviation_pool(walks=400, max_ply=80):
    """Seeded random-deviation walks: at each ply play Cerebellum max-weight
    move, except with p=0.18 play a uniformly random legal move (deviation).
    Records every Cerebellum (fen,move) visited. This is the reachable-in-play
    sampling frame (book entries have no stored FEN; uniform-over-file sampling
    is impossible without positions)."""
    cer, v1, v2 = open_readers()
    rng = random.Random(SEED)
    pool = set()
    max_book_ply = 0
    for _ in range(walks):
        bd = chess.Board()
        for ply in range(max_ply):
            if bd.is_game_over():
                break
            cm = reader_moves(cer, bd)
            for uci, w, _ in cm:
                pool.add((bd.fen(), uci))
            legal = [m.uci() for m in bd.legal_moves]
            if not legal:
                break
            if cm:
                max_book_ply = max(max_book_ply, ply)
            if cm and rng.random() >= 0.18:
                wmax = max(w for _, w, _ in cm)
                choice = rng.choice([u for u, w, _ in cm if w == wmax])
            else:
                choice = rng.choice(legal)
            bd.push_uci(choice)
    for r in (cer, v1, v2):
        if r is not None:
            r.close()
    return sorted(pool), max_book_ply


def cmd_parse(_args):
    cer, v1, v2 = open_readers()
    info = {"cerebellum_bin": str(CER_BIN), "cerebellum_bin_bytes": CER_BIN.stat().st_size,
            "cerebellum_bin_sha256": sha256_file(CER_BIN),
            "cerebellum_7z_bytes": CER_7Z.stat().st_size if CER_7Z.exists() else None,
            "cerebellum_7z_sha256": sha256_file(CER_7Z) if CER_7Z.exists() else None,
            "v1_bytes": V1_BIN.stat().st_size if V1_BIN.exists() else None,
            "v1_sha256": sha256_file(V1_BIN) if V1_BIN.exists() else None,
            "book2_present": V2_BIN.exists()}
    if V2_BIN.exists():
        info["book2_bytes"] = V2_BIN.stat().st_size
        info["book2_sha256"] = sha256_file(V2_BIN)
    keys, wdist, learn0, n = set(), collections.Counter(), 0, 0
    for e in cer:
        keys.add(e.key); wdist[e.weight] += 1; n += 1
        if e.learn == 0:
            learn0 += 1
    info.update({"cerebellum_entries": n, "cerebellum_unique_keys": len(keys),
                 "cerebellum_weight_dist_top": wdist.most_common(8), "cerebellum_learn0": learn0})
    bd = chess.Board()
    info["startpos_moves"] = [(e.move.uci(), e.weight) for e in cer.find_all(bd, minimum_weight=0)]
    # main line (max weight both sides)
    line = []
    bd = chess.Board()
    for _ in range(500):
        ms = reader_moves(cer, bd)
        if not ms:
            break
        ms.sort(key=lambda x: -x[1])
        line.append(ms[0][0]); bd.push_uci(ms[0][0])
    info["mainline_plies"] = len(line)
    info["mainline_moves"] = line
    vk = set(e.key for e in v1) if v1 is not None else set()
    info["v1_entries"] = len(v1) if v1 is not None else 0; info["v1_unique_keys"] = len(vk)
    if v2 is not None:
        info["book2_entries"] = len(v2)
    for r in (cer, v1, v2):
        if r is not None:
            r.close()
    out = DATA / "book3_parse.json"
    out.write_text(json.dumps(info, indent=1), encoding="utf-8")
    print(json.dumps(info, indent=1))


def cmd_audit(args):
    pos, cer_edges = bfs_union()
    pool_set = set(cer_edges_as_pairs(cer_edges)) if False else set((f, u) for f, u, _ in cer_edges)
    dev_pool, max_dev_ply = deviation_pool(walks=args.walks)
    pool_set.update(dev_pool)
    pool = sorted(pool_set)
    print(f"[audit] pool={len(pool)} (bfs cer edges={len(cer_edges)}, dev walks ply<={max_dev_ply})")
    rng = random.Random(SEED)
    sample = rng.sample(pool, min(args.n, len(pool)))
    pairs = [(chess.Board(fen), uci) for fen, uci in sample]
    rows = eval_pairs(pairs, depth=18)
    ok = [r for r in rows if r["delta"] is not None]
    def pct(thr):
        return round(100.0 * sum(1 for r in ok if r["delta"] <= thr) / len(ok), 2) if ok else None
    worst = sorted(ok, key=lambda r: -r["delta"])[:15]
    stats = {"n_sampled": len(sample), "n_evaluated": len(ok), "depth": 18, "seed": SEED,
             "pool_size": len(pool), "pool_frame": "BFS union (Cer+V1[+V2]) ply<=48 edges + 400 seeded deviation walks",
             "max_book_ply_deviation_walks": max_dev_ply,
             "pct_le_10cp": pct(10), "pct_le_25cp": pct(25), "pct_le_40cp": pct(40),
             "pct_gt_100cp": round(100.0 * sum(1 for r in ok if r["delta"] > 100) / len(ok), 2) if ok else None,
             "worst15": worst, "rows": ok}
    stats["verdict"] = ("GROSS_CORRUPTION" if (stats["pct_gt_100cp"] or 0) > 20
                        else "OK_INTEGRITY_AUDIT_ONLY")
    (DATA / "book3_audit.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k not in ("rows", "worst15")}, indent=1))
    print("worst:", [(r["move"], r["delta"]) for r in worst])


def cer_edges_as_pairs(edges):  # unused helper kept for clarity
    return [(f, u) for f, u, _ in edges]


def eco_positions():
    """key -> (fen, ply) replaying committed ECO TSV lines (read-only).
    Covers off-repertoire Black replies that BFS through book moves cannot
    reach (White deviated from repertoire along the ECO line)."""
    pos = {}
    for letter in "abcde":
        p = DATA / f"{letter}.tsv"
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8").splitlines()[1:]:
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            bd = chess.Board()
            ply = 0
            for tok in parts[2].replace("...", " ").split():
                if tok[0].isdigit() and "." in tok:
                    continue
                if "." in tok:
                    continue
                try:
                    bd.push_san(tok)
                except Exception:
                    break
                ply += 1
                k = chess.polyglot.zobrist_hash(bd)
                if k not in pos or ply < pos[k][1]:
                    pos[k] = (bd.fen(), ply)
    return pos


def compute_additions():
    """Our (v1[+book2]) moves whose (key,raw_move) Cerebellum lacks.
    Returns dict with additions list, suppressed list, pos map."""
    cer, v1, v2 = open_readers()
    pos, _ = bfs_union()
    for k, (fen, ply) in eco_positions().items():
        if k not in pos or ply < pos[k][1]:
            pos[k] = (fen, ply)
    sources = ([("eco_v1", v1)] if v1 is not None else []) + ([("games_v2", v2)] if v2 is not None else [])
    cand = {}  # (key,raw) -> {uci,weight,sources:set,fen,ply,turn_white}
    total_by_source = {}
    for name, reader in sources:
        total_by_source[name] = len(reader)
        for e in reader:
            k = (e.key, e.raw_move)
            ent = cand.setdefault(k, {"key": e.key, "raw_move": e.raw_move, "uci": e.move.uci(),
                                      "weight": e.weight, "sources": set(), "fen": None,
                                      "ply": None, "turn_white": None})
            ent["sources"].add(name)
            ent["weight"] = max(ent["weight"], e.weight)
    additions, cer_covered_keys = [], set()
    missing_pos = 0
    for ent in cand.values():
        try:
            cer_at_key = list(cer.find_all(ent["key"], minimum_weight=0))
        except Exception:
            cer_at_key = []
        cer_raws = {e.raw_move for e in cer_at_key}
        if cer_at_key:
            cer_covered_keys.add(ent["key"])
        if ent["raw_move"] in cer_raws:
            continue  # Cerebellum already has this exact move
        fenply = pos.get(ent["key"])
        if fenply is None:
            # key not reached by BFS union (possible for book2-only keys):
            missing_pos += 1
            continue
        ent["fen"], ent["ply"] = fenply
        bd = chess.Board(ent["fen"])
        ent["turn_white"] = bd.turn == chess.WHITE
        ent["cer_covered"] = ent["key"] in cer_covered_keys
        additions.append(ent)
    # White single-move rule for OUR moves: one per White key.
    by_key = collections.defaultdict(list)
    for a in additions:
        if a["turn_white"]:
            by_key[a["key"]].append(a)
    kept, suppressed = [], []
    for a in additions:
        if not a["turn_white"]:
            kept.append(a)
    for key, lst in by_key.items():
        lst.sort(key=lambda x: (-len(x["sources"]), -x["weight"], x["uci"]))
        kept.append(lst[0]); suppressed.extend(lst[1:])
    for a in (kept + suppressed):
        a["sources"] = sorted(a["sources"])
    for r in (cer, v1, v2):
        if r is not None:
            r.close()
    return {"additions": kept, "suppressed": suppressed, "pos_size": len(pos),
            "total_by_source": total_by_source, "candidates_unique": len(cand),
            "candidates_missing_pos": missing_pos}


def cmd_additions(_args):
    data = compute_additions()
    adds = data["additions"]
    summary = {"kept": len(adds), "suppressed_white": len(data["suppressed"]),
               "pos_size": data["pos_size"], "total_by_source": data["total_by_source"],
               "unique_candidates": data["candidates_unique"],
               "by_source": collections.Counter(s for a in adds for s in a["sources"]),
               "white": sum(1 for a in adds if a["turn_white"]),
               "black": sum(1 for a in adds if not a["turn_white"]),
               "white_ply_le12": sum(1 for a in adds if a["turn_white"] and a["ply"] <= 12),
               "cer_covered_keys": sum(1 for a in adds if a["cer_covered"])}
    slim = {k: v for k, v in data.items()}
    (DATA / "book3_additions.json").write_text(json.dumps(slim, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1, default=str))


def load_additions():
    p = DATA / "book3_additions.json"
    return json.loads(p.read_text(encoding="utf-8"))


def cmd_deep(args):
    data = load_additions()
    adds = data["additions"]; supp = data["suppressed"]
    # Tier (a): White additions ply<=12 (kept + suppressed, for replacement).
    tier_a_add, tier_a_supp = [], []
    for a in adds:
        if a["turn_white"] and a["ply"] <= 12:
            tier_a_add.append(a)
    for a in supp:
        if a["turn_white"] and a["ply"] <= 12:
            tier_a_supp.append(a)
    # Tier (b): seeded sample of 1000 other kept additions (entries), keys grouped.
    rest = [a for a in adds if a not in tier_a_add]
    rng = random.Random(SEED)
    tier_b = rng.sample(rest, min(args.sample, len(rest)))
    selected = {}
    for a in tier_a_add + tier_a_supp:
        selected[(a["key"], a["raw_move"])] = ("a", a)
    for a in tier_b:
        selected.setdefault((a["key"], a["raw_move"]), ("b", a))
    # Group by key: analyse each key once, evaluate all selected moves there (+
    # all kept additions at sampled keys, which are the ones that can enter).
    by_key = collections.defaultdict(list)
    for tier, a in selected.values():
        by_key[a["key"]].append((tier, a))
    for a in adds:
        if a["key"] in by_key and (a["key"], a["raw_move"]) not in selected:
            by_key[a["key"]].append(("b_sibling", a))
    ordered_keys = sorted(by_key, key=lambda k: by_key[k][0][1]["fen"])
    # Priority: tier-a keys first, then tier-b keys (seeded order preserved by fen sort fallback)
    def key_rank(k):
        tiers = {t for t, _ in by_key[k]}
        return (0 if "a" in tiers else 1, k)
    ordered_keys.sort(key=key_rank)
    drops, analysed_keys, t0 = [], 0, time.time()
    done_keys = []
    BATCH = 60
    idx = 0
    while idx < len(ordered_keys):
        if time.time() - t0 > args.seconds:
            print(f"[deep] time slice {args.seconds}s reached; stopping. "
                  f"analysed {analysed_keys}/{len(ordered_keys)} keys")
            break
        batch_keys = ordered_keys[idx:idx + BATCH]; idx += BATCH
        pairs, meta = [], []
        for k in batch_keys:
            for tier, a in by_key[k]:
                pairs.append((chess.Board(a["fen"]), a["uci"]))
                meta.append((tier, a))
        rows = eval_pairs(pairs, depth=22)
        for (tier, a), r in zip(meta, rows):
            if r["delta"] is not None and (r["delta"] > DROP_DELTA or r["move_cp"] < DROP_EVAL):
                drops.append({**r, "tier": tier, "ply": a["ply"], "sources": a["sources"],
                              "key": a["key"], "raw_move": a["raw_move"], "kept": a in adds})
        analysed_keys += len(batch_keys); done_keys.extend(batch_keys)
        print(f"[deep] {analysed_keys}/{len(ordered_keys)} keys, drops={len(drops)}, "
              f"elapsed={time.time()-t0:.0f}s", flush=True)
    out = {"tier_a_white_kept": len(tier_a_add), "tier_a_white_suppressed": len(tier_a_supp),
           "tier_b_sample_entries": len(tier_b), "selected_unique_moves": len(selected),
           "keys_total_selected": len(ordered_keys), "keys_analysed": analysed_keys,
           "analysed_key_list": done_keys, "drops": drops,
           "drops_by_tier": collections.Counter(d["tier"] for d in drops),
           "drops_by_source": dict(collections.Counter(s for d in drops for s in d["sources"])),
           "seconds": round(time.time() - t0, 1), "depth": 22, "seed": SEED}
    (DATA / "book3_deep.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k not in ("drops", "analysed_key_list")}, indent=1, default=str))
    for d in drops:
        print("DROP", d["tier"], d["ply"], d["move"], d["delta"], d["sources"], d["fen"])


def final_additions():
    """Kept additions minus deep drops; White replacements from suppressed
    tier-a candidates that passed depth22 (promoted, counted)."""
    data = load_additions()
    kept = list(data["additions"]); supp = list(data["suppressed"])
    deep_path = DATA / "book3_deep.json"
    drops, replacements = [], []
    dropped_ids = set()
    no_white_entry_keys = set()
    if deep_path.exists():
        deep = json.loads(deep_path.read_text(encoding="utf-8"))
        drops = deep["drops"]
        dropped_ids = {(d["key"], d["raw_move"]) for d in drops}
        kept_ids = {(a["key"], a["raw_move"]) for a in kept}
        # White kept dropped -> try suppressed candidate at same key not dropped.
        supp_by_key = collections.defaultdict(list)
        for a in supp:
            if (a["key"], a["raw_move"]) not in dropped_ids:
                supp_by_key[a["key"]].append(a)
        for a in list(kept):
            if a["turn_white"] and (a["key"], a["raw_move"]) in dropped_ids \
                    and supp_by_key.get(a["key"]):
                cand = sorted(supp_by_key[a["key"]], key=lambda x: (-len(x["sources"]), -x["weight"]))[0]
                # Only promote if that candidate was actually depth-22 analysed
                # (tier-a suppressed were in deep selection if key analysed).
                analysed = set(deep.get("analysed_key_list", []))
                if cand["key"] in analysed:
                    kept.append(cand); replacements.append(cand)
    final = [a for a in kept if (a["key"], a["raw_move"]) not in dropped_ids]
    # Keys where sole White kept addition dropped and no replacement -> no entry.
    white_final_keys = {a["key"] for a in final if a["turn_white"]}
    for a in kept:
        if a["turn_white"] and (a["key"], a["raw_move"]) in dropped_ids and a["key"] not in white_final_keys:
            no_white_entry_keys.add(a["key"])
    return final, {"drops": drops, "replacements": replacements,
                   "white_keys_with_no_entry_after_drop": len(no_white_entry_keys),
                   "suppressed": supp}


def cmd_merge(_args):
    audit_p = DATA / "book3_audit.json"
    if audit_p.exists():
        audit = json.loads(audit_p.read_text(encoding="utf-8"))
        if audit.get("verdict") == "GROSS_CORRUPTION":
            print("AUDIT GROSS_CORRUPTION - refusing merge"); sys.exit(3)
    final, meta = final_additions()
    cer, _v1, _v2 = open_readers()
    cer_keys = set()
    adds = []
    for a in final:
        # cer coverage (for weight cap) via reader (few thousand lookups)
        try:
            covered = len(list(cer.find_all(a["key"], minimum_weight=0))) > 0
        except Exception:
            covered = False
        w = max(1, a["weight"])
        if covered:
            w = min(w, 254); cer_keys.add(a["key"])
        adds.append((a["key"], a["raw_move"], w, 0, a))
    adds.sort(key=lambda x: (x[0], x[1]))
    # Stream-merge: cerebellum (sorted by key) + additions inserted after the
    # cerebellum block of the same key.
    n_cer = n_add = 0
    ai = 0
    with open(CER_BIN, "rb") as fin, open(BOOK3, "wb") as fout:
        pending = fin.read(16)
        def read_entry():
            nonlocal pending
            if not pending:
                return None
            cur = pending
            pending = fin.read(16)
            return cur
        cur = read_entry()
        while cur is not None or ai < len(adds):
            while ai < len(adds) and (cur is None or adds[ai][0] < struct.unpack(">Q", cur[:8])[0]):
                k, rm, w, ln, _a = adds[ai]
                fout.write(ENTRY.pack(k, rm, w, ln)); n_add += 1; ai += 1
            if cur is None:
                break
            ck = struct.unpack(">Q", cur[:8])[0]
            fout.write(cur); n_cer += 1
            cur = read_entry()
            # after finishing a cer key block, flush same-key additions
            if cur is None or struct.unpack(">Q", cur[:8])[0] != ck:
                while ai < len(adds) and adds[ai][0] == ck:
                    k, rm, w, ln, _a = adds[ai]
                    fout.write(ENTRY.pack(k, rm, w, ln)); n_add += 1; ai += 1
    cer.close()
    info = {"cerebellum_entries": n_cer, "additions_written": n_add,
            "total_entries": n_cer + n_add, "book3_bytes": BOOK3.stat().st_size,
            "book3_sha256": sha256_file(BOOK3),
            "additions_by_source": dict(collections.Counter(s for a in final for s in a["sources"])),
            "additions_white": sum(1 for a in final if a["turn_white"]),
            "additions_black": sum(1 for a in final if not a["turn_white"]),
            "deep_drops_applied": len(meta["drops"]),
            "deep_drops_by_source": dict(collections.Counter(s for d in meta["drops"] for s in d["sources"])),
            "white_replacements_promoted": len(meta["replacements"]),
            "white_keys_no_entry_after_deep_drop": meta["white_keys_with_no_entry_after_deep_drop"],
            "suppressed_white_not_added": len(meta["suppressed"]) - len(meta["replacements"])}
    (DATA / "book3_merge.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    print(json.dumps(info, indent=1))


SPOT_LINES = {
    "Sicilian Najdorf": "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 a6 Bg5 e6 f4 Qb6",
    "Ruy Lopez main": "e4 e5 Nf3 Nc6 Bb5 a6 Ba4 Nf6 O-O Nxe4 d4 b5 Bb3 d5",
    "QGD": "d4 d5 c4 e6 Nc3 Nf6 Bg5 Be7 e3 O-O Nf3 h6 Bh4 b6",
    "King's Indian": "d4 Nf6 c4 g6 Nc3 Bg7 e4 d6 Nf3 O-O Be2 c5 O-O Nc6",
    "French Winawer/Steinitz": "e4 e6 d4 d5 Nc3 Nf6 e5 Nfd7 f4 c5 Nf3 Nc6",
    "Caro-Kann Classical": "e4 c6 d4 d5 Nc3 dxe4 Nxe4 Bf5 Ng3 Bg6 h4 h6 Nf3 Nd7",
    "English Four Knights": "c4 e5 Nc3 Nf6 Nf3 Nc6 g3 d5 cxd5 Nxd5 Bg2 Nb6",
}


def cmd_validate(_args):
    r = chess.polyglot.open_reader(str(BOOK3))
    n = len(r)
    # sortedness + size scan
    prev, cnt, sorted_ok = -1, 0, True
    with open(BOOK3, "rb") as f:
        while True:
            b = f.read(16)
            if not b:
                break
            k, rm, w, ln = ENTRY.unpack(b)
            if k < prev:
                sorted_ok = False; break
            prev = k; cnt += 1
    # BFS pool presence + legality
    pos, cer_edges = bfs_union()
    present = legal = checked = 0
    seen_pairs = set()
    for fen, uci, _w in cer_edges:
        if (fen, uci) in seen_pairs:
            continue
        seen_pairs.add((fen, uci)); checked += 1
        bd = chess.Board(fen)
        ms = [e.move.uci() for e in r.find_all(bd, minimum_weight=0)]
        if uci in ms:
            present += 1
            if chess.Move.from_uci(uci) in bd.legal_moves:
                legal += 1
    # transpositions (builder's pairs)
    transp = []
    for a_san, b_san in [("Nf3 d5 d4 Nf6", "d4 Nf6 Nf3 d5"),
                         ("e4 e5 Nf3 Nc6", "Nf3 Nc6 e4 e5"),
                         ("e4 c5 Nf3 d6 d4 cxd4", "e4 c5 d4 cxd4 Nf3 d6")]:
        def play(s):
            bd = chess.Board()
            for tok in s.split():
                bd.push_san(tok)
            return bd
        ba, bb = play(a_san), play(b_san)
        ea = [(e.move.uci(), e.weight) for e in r.find_all(ba, minimum_weight=0)]
        eb = [(e.move.uci(), e.weight) for e in r.find_all(bb, minimum_weight=0)]
        transp.append({"a": a_san, "b": b_san, "key_equal": ba._transposition_key() == bb._transposition_key(),
                       "entries_equal": ea == eb, "n": len(ea)})
    # spot lines: ply reached = last ply whose line move is a book move
    spots = {}
    for name, line in SPOT_LINES.items():
        bd = chess.Board(); reached, exit_ply, exit_moves = 0, None, []
        for ply, tok in enumerate(line.split()):
            ms = {e.move.uci() for e in r.find_all(bd, minimum_weight=0)}
            mv = bd.parse_san(tok)
            if mv.uci() in ms:
                reached = ply + 1; bd.push(mv)
            else:
                exit_ply = ply + 1; exit_moves = sorted(ms); break
        spots[name] = {"line_plies": len(line.split()), "book_plies_followed": reached,
                      "exit_at_ply": exit_ply, "book_moves_at_exit": exit_moves}
    r.close()
    out = {"reader_len": n, "scan_count": cnt, "sorted_by_key": sorted_ok,
           "bfs_cer_checked": checked, "bfs_cer_present": present, "bfs_replay_legal": legal,
           "transpositions": transp, "spot_lines": spots,
           "book3_bytes": BOOK3.stat().st_size, "book3_sha256": sha256_file(BOOK3)}
    (DATA / "book3_validate.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out, indent=1))


def cmd_coverage(_args):
    """Informational only (user decision: gaps reported, NOT filled):
    (a) all 20 legal first moves - root entries per move; Black replies>=1?
    (b) popular lines followed in Cerebellum, ply reached + book moves at exit.
    Source book: CER_BIN (identical to book3.bin deliverable)."""
    cer = chess.polyglot.open_reader(str(CER_BIN))
    root_moves = {e.move.uci(): e.weight for e in cer.find_all(chess.Board(), minimum_weight=0)}
    first = []
    for mv in chess.Board().legal_moves:
        u = mv.uci()
        bd = chess.Board(); bd.push(mv)
        replies = [(e.move.uci(), e.weight) for e in cer.find_all(bd, minimum_weight=0)]
        first.append({"white_first_move": u, "at_root": u in root_moves,
                      "root_weight": root_moves.get(u), "black_replies": replies,
                      "black_reply_count": len(replies)})
    spots = {}
    for name, line in SPOT_LINES.items():
        bd = chess.Board(); reached, exit_ply, exit_moves = 0, None, []
        for ply, tok in enumerate(line.split()):
            ms = {e.move.uci() for e in cer.find_all(bd, minimum_weight=0)}
            mv = bd.parse_san(tok)
            if mv.uci() in ms:
                reached = ply + 1; bd.push(mv)
            else:
                exit_ply = ply + 1; exit_moves = sorted(ms); break
        spots[name] = {"line": line, "line_plies": len(line.split()),
                       "book_plies_followed": reached, "exit_at_ply": exit_ply,
                       "book_moves_at_exit": exit_moves}
    cer.close()
    out = {"root_moves": root_moves, "first_moves": first, "spot_lines": spots}
    (DATA / "book3_coverage.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("root:", root_moves)
    for f in first:
        print(f["white_first_move"], "root" if f["at_root"] else "---",
              "black_replies=", f["black_replies"])
    for name, s in spots.items():
        print(name, "reached", s["book_plies_followed"], "/", s["line_plies"],
              "exit", s["exit_at_ply"], "book_at_exit", s["book_moves_at_exit"])


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("parse")
    pa = sub.add_parser("audit"); pa.add_argument("--n", type=int, default=600); pa.add_argument("--walks", type=int, default=400)
    sub.add_parser("additions")
    pd = sub.add_parser("deep"); pd.add_argument("--sample", type=int, default=1000); pd.add_argument("--seconds", type=int, default=2100)
    sub.add_parser("merge")
    sub.add_parser("coverage")
    sub.add_parser("validate")
    args = ap.parse_args()
    DATA.mkdir(parents=True, exist_ok=True)
    {"parse": cmd_parse, "audit": cmd_audit, "additions": cmd_additions,
     "deep": cmd_deep, "merge": cmd_merge, "coverage": cmd_coverage,
     "validate": cmd_validate}[args.cmd](args)


if __name__ == "__main__":
    main()
