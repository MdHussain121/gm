#!/usr/bin/env python3
"""Assemble tactics.fen from depth-18 labels: keep 1 <= mate_in <= 5 only
(side to move forces mate). Inputs: main-suite labels + mined-candidate
labels (both JSONL from p2_label.py). Dedupes by FEN, main first."""
import argparse
import json


def load(path):
    return [json.loads(l) for l in open(path) if l.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--main-labels", required=True)
    ap.add_argument("--mined-labels", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    rows, seen = [], set()
    counts = {}
    for path, tag in [(args.main_labels, "main"), (args.mined_labels, "mined")]:
        kept = [r for r in load(path)
                if r.get("mate_in") is not None and 1 <= int(r["mate_in"]) <= 5]
        counts[tag] = len(kept)
        for r in kept:
            if r["fen"] in seen:
                continue
            seen.add(r["fen"])
            rows.append((r, tag))
    with open(args.out, "w") as fh:
        fh.write("# P2 tactics-lite: SF depth18 mate_in 1..5 (side to move forces mate)\n")
        for r, tag in rows:
            fh.write(f"# source={tag} mate_in={r['mate_in']} sf_best={r['best_move']} "
                     f"depth={r.get('depth')} {r.get('src') or ''}\n")
            fh.write(r["fen"] + "\n")
    print(json.dumps({"counts_by_source": counts, "total_unique": len(rows)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
