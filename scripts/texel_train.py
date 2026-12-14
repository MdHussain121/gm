#!/usr/bin/env python3
"""
texel_train.py -- Phase-4 Texel trainer (logistic / cross-entropy).

Model (link function, stated explicitly):
    P(White score) = sigmoid(cp_white / scale),  scale default 400
                     (--scale; README_MATCHES.md suggests lambda~150-250
                      for the MSE form -- validate on the val split)
    cp_white = eg_factor * (phase*mg_total + (24-phase)*eg_total)/24
               (0 if dead_material; eg_factor is the dumped bishop/KPK
                multiplier 1.0/0.6/0.3/0.0, applied, never fitted)
    mg_total = AGG_mg + sum_f w_mg[f]*count[f]   (likewise eg_total)
where AGG_* are the dumped aggregate sums (mat_* material value and
pstpos_* PSQT sums; locked at weight 1.0 unless --tune-aggregate, or
replaced by per-square pst_sparse_* weights in --pst-mode sparse).

Target y = (result_wdl+1)/2 in {1.0, 0.5, 0.0} (White perspective).
Loss = mean binary cross-entropy with fractional y (logloss),
minimised by minibatch Adam (--epochs/--lr/--batch-size). This is the
logistic analogue of README_MATCHES.md's sum (sigma(score/lambda)-
outcome)^2 Texel objective; report BOTH the logloss and cp MAE
(|cp_pred - eval_white| from the dump) train/val, before and after.

Init weights mirror src/eval.h evaluate() (mg/eg pairs; threat scaled by
the dump's threat_scale/100). Unknown dump features init 0/0 (warned).

Split BY GAME (mandatory): game_ids are shuffled with --seed and whole
games assigned train/val (--val-fraction). Positions of one game never
cross the boundary -- enforced + asserted. A dataset whose dump input
used texel_dump's 2-column fallback (singleton game per position) makes
this split meaningless; use scripts/texel_gen.py's 3-column output.

Tunable subset (default): every named positional feature in
tests/texel_dump.cpp output, mg and eg weights separately. Locked:
aggregate material/PSQT sums (weight 1.0), taper (phase), mobBase
offsets (inside counts), bishop/KPK/dead-material factors, Tempo.
--pst-mode sparse makes each pst_sparse_* key a feature (init 1.0 =
current PSQT value as scale); --tune-aggregate unlocks mat/pstpos scales.
Never ship weights on Texel loss alone: confirm with a movetime SPRT
through scripts/run_match.ps1 (README_MATCHES.md).

Usage:
  python scripts/texel_train.py --dump tuning/texel/dump.jsonl \
      --out tuning/texel/weights.json --epochs 50 --lr 1.0
Pure stdlib (no numpy): friendly for smoke sets; a 300k-1M position
campaign dataset will want this loop vectorised/compiled before use.
"""
import argparse
import ctypes
import json
import math
import random
import sys
from pathlib import Path

# (mg, eg) init weights copied from src/eval.h evaluate() locals.
INIT = {
    "mobility_N_excess": (4, 4), "mobility_B_excess": (5, 5),
    "mobility_R_excess": (2, 4), "mobility_Q_excess": (1, 2),
    "threat_N": (-14, -12), "threat_B": (-14, -12),
    "threat_R": (-22, -18), "threat_Q": (-35, -28),
    "outpost_r3": (12, 6), "outpost_r4": (22, 11),
    "outpost_r5": (32, 16), "outpost_r6": (42, 21), "outpost_r7": (0, 0),
    "rook_open": (25, 10), "rook_semi": (10, 5),
    "rook7_base": (20, 12), "rook7_enemy_pawns": (8, 6),
    "doubled": (-6, -12), "isolated": (-10, -14),
    "king_shelter": (8, 0), "bishop_pair": (28, 50),
}
for _r, _v in enumerate([(0, 0), (2, 8), (5, 16), (12, 32), (30, 64), (60, 110), (100, 170), (0, 0)]):
    INIT[f"passed_r{_r}"] = _v
for _r, _v in enumerate([(0, 0), (0, 0), (2, 2), (4, 5), (7, 9), (11, 13), (15, 17), (0, 0)]):
    INIT[f"connected_r{_r}"] = _v


def set_affinity(mask=65280):
    if not mask or sys.platform != "win32":
        return
    try:
        k = ctypes.windll.kernel32
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        k.SetProcessAffinityMask.restype = ctypes.c_int
        print(f"[texel_train] ProcessorAffinity mask={mask} ok={bool(k.SetProcessAffinityMask(k.GetCurrentProcess(), int(mask)))}", flush=True)
    except Exception as e:
        print(f"[texel_train] WARNING affinity not set: {e}", flush=True)


def sigmoid(z):
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    e = math.exp(z)
    return e / (1.0 + e)


class Model:
    def __init__(self, rows, pst_mode, tune_aggregate, threat_scale):
        ts = threat_scale / 100.0
        self.pst_mode = pst_mode
        self.tune_aggregate = tune_aggregate
        self.w_mg, self.w_eg, self.init_mg, self.init_eg = {}, {}, {}, {}
        feats = set()
        for r in rows:
            feats.update(r.get("features", {}).keys())
        for f in sorted(feats):
            mg0, eg0 = INIT.get(f, (0.0, 0.0))
            if f.startswith("threat_"):
                mg0, eg0 = mg0 * ts, eg0 * ts
            if f not in INIT:
                print(f"[texel_train] WARNING unknown feature {f!r}: init 0/0, tunable", flush=True)
            self.w_mg[f] = self.init_mg[f] = float(mg0)
            self.w_eg[f] = self.init_eg[f] = float(eg0)
        # aggregate components: mat_mg/mat_eg/pstpos_mg/pstpos_eg as 4 scalars (weight 1.0)
        self.agg = {"mat_mg": 1.0, "mat_eg": 1.0, "pstpos_mg": 1.0, "pstpos_eg": 1.0}
        self.agg_init = dict(self.agg)
        self.pst_mg_w, self.pst_eg_w = {}, {}
        self.pst_mg_init, self.pst_eg_init = {}, {}
        if pst_mode == "sparse":
            keys = set()
            for r in rows:
                keys.update(r.get("pst_sparse_mg", {}).keys())
                keys.update(r.get("pst_sparse_eg", {}).keys())
            for kk in sorted(keys):
                self.pst_mg_w[kk] = self.pst_mg_init[kk] = 1.0
                self.pst_eg_w[kk] = self.pst_eg_init[kk] = 1.0

    def cp(self, r, use_init=False):
        if r.get("dead_material"):
            return 0.0
        wm = self.init_mg if use_init else self.w_mg
        we = self.init_eg if use_init else self.w_eg
        agg = self.agg_init if use_init else self.agg
        mg = 0.0; eg = 0.0
        if self.pst_mode == "sparse":
            pm = self.pst_mg_init if use_init else self.pst_mg_w
            pe = self.pst_eg_init if use_init else self.pst_eg_w
            for kk, v in r.get("pst_sparse_mg", {}).items():
                mg += pm.get(kk, 1.0) * v
            for kk, v in r.get("pst_sparse_eg", {}).items():
                eg += pe.get(kk, 1.0) * v
            mg += agg["mat_mg"] * r.get("mat_mg", 0)
            eg += agg["mat_eg"] * r.get("mat_eg", 0)
        else:
            mg += agg["mat_mg"] * r.get("mat_mg", 0) + agg["pstpos_mg"] * r.get("pstpos_mg", 0)
            eg += agg["mat_eg"] * r.get("mat_eg", 0) + agg["pstpos_eg"] * r.get("pstpos_eg", 0)
        for f, cnt in r.get("features", {}).items():
            mg += wm.get(f, 0.0) * cnt
            eg += we.get(f, 0.0) * cnt
        ph = r.get("phase", 0)
        raw = (mg * ph + eg * (24 - ph)) / 24.0
        return raw * r.get("eg_factor", 1.0)


def metrics(model, rows, scale):
    if not rows:
        return {"n": 0, "logloss": None, "cp_mae": None}
    ll = 0.0; mae = 0.0
    for r in rows:
        y = (r["result_wdl"] + 1) / 2.0
        p = min(max(sigmoid(model.cp(r) / scale), 1e-12), 1 - 1e-12)
        ll += -(y * math.log(p) + (1 - y) * math.log(1 - p))
        mae += abs(model.cp(r) - r.get("eval_white", 0))
    return {"n": len(rows), "logloss": ll / len(rows), "cp_mae": mae / len(rows)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump", required=True, help="texel_dump JSONL")
    ap.add_argument("--out", required=True, help="weights+metrics JSON output")
    ap.add_argument("--scale", type=float, default=400.0, help="link: P=sigmoid(cp/scale)")
    ap.add_argument("--epochs", type=int, default=50)
    ap.add_argument("--lr", type=float, default=1.0)
    ap.add_argument("--batch-size", type=int, default=1024)
    ap.add_argument("--val-fraction", type=float, default=0.2)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--l2-init", type=float, default=0.0, help="penalty on (w-w_init)^2")
    ap.add_argument("--pst-mode", choices=["aggregate", "sparse"], default="aggregate")
    ap.add_argument("--tune-aggregate", action="store_true", help="also fit mat/pstpos aggregate scales")
    ap.add_argument("--affinity-mask", type=int, default=65280)
    args = ap.parse_args(argv)
    set_affinity(args.affinity_mask)

    rows = []
    with open(args.dump) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('{"_meta"'):
                continue
            rows.append(json.loads(line))
    if not rows:
        print("[texel_train] ERROR empty dump", file=sys.stderr); return 2

    game_ids = sorted({r["game_id"] for r in rows})
    rng = random.Random(args.seed)
    rng.shuffle(game_ids)
    nval = int(round(len(game_ids) * args.val_fraction)) if args.val_fraction > 0 else 0
    if len(game_ids) >= 2 and args.val_fraction > 0:
        nval = max(1, min(nval if nval else 1, len(game_ids) - 1))
    val_games = set(game_ids[:nval])
    train = [r for r in rows if r["game_id"] not in val_games]
    val = [r for r in rows if r["game_id"] in val_games]
    assert not ({r["game_id"] for r in train} & {r["game_id"] for r in val}), "game split leak!"
    print(f"[texel_train] rows={len(rows)} games={len(game_ids)} train(pos={len(train)},games={len(game_ids)-nval}) "
          f"val(pos={len(val)},games={nval}) pst_mode={args.pst_mode} tune_aggregate={args.tune_aggregate}", flush=True)

    threat_scale = rows[0].get("threat_scale", 100)
    scales = {r.get("threat_scale", 100) for r in rows}
    if len(scales) > 1:
        print(f"[texel_train] WARNING multiple threat_scale values {sorted(scales)}: using first row's for init", flush=True)
    model = Model(rows, args.pst_mode, args.tune_aggregate, threat_scale)

    def all_metrics(tag):
        mtr_i = metrics_init(model, train, args.scale); mva_i = metrics_init(model, val, args.scale)
        mtr = metrics(model, train, args.scale); mva = metrics(model, val, args.scale)
        print(f"[texel_train] {tag} train logloss={mtr['logloss']:.4f} cpMAE={mtr['cp_mae']:.1f} | "
              f"val logloss={mva['logloss'] if mva['logloss'] is None else round(mva['logloss'],4)} "
              f"cpMAE={mva['cp_mae']}", flush=True)
        return {"train_init": mtr_i, "val_init": mva_i, "train": mtr, "val": mva}

    # init metrics: temporarily evaluate with init weights via use_init path
    def metrics_init(mdl, rs, scale):
        if not rs:
            return {"n": 0, "logloss": None, "cp_mae": None}
        ll = mae = 0.0
        for r in rs:
            y = (r["result_wdl"] + 1) / 2.0
            cp = mdl.cp(r, use_init=True)
            p = min(max(sigmoid(cp / scale), 1e-12), 1 - 1e-12)
            ll += -(y * math.log(p) + (1 - y) * math.log(1 - p))
            mae += abs(cp - r.get("eval_white", 0))
        return {"n": len(rs), "logloss": ll / len(rs), "cp_mae": mae / len(rs)}

    init_m = all_metrics("init")
    print(f"[texel_train] init cpMAE train={init_m['train_init']['cp_mae']:.2f} "
          f"(reconstruction of trainer init vs dump eval_white; ~0 expected)", flush=True)

    # --- minibatch Adam over tunable weights ---
    tun_mg = list(model.w_mg.keys()); tun_eg = list(model.w_eg.keys())
    adam = {}
    def adam_state(key):
        return adam.setdefault(key, [0.0, 0.0, 0])
    idx = list(range(len(train)))
    for epoch in range(args.epochs):
        rng.shuffle(idx)
        for bs in range(0, len(idx), args.batch_size):
            batch = [train[i] for i in idx[bs:bs + args.batch_size]]
            grads = {}
            for r in batch:
                if r.get("dead_material"):
                    continue
                y = (r["result_wdl"] + 1) / 2.0
                cp = model.cp(r)
                dcp = (sigmoid(cp / args.scale) - y) / args.scale * r.get("eg_factor", 1.0) / len(batch)
                ph = r.get("phase", 0)
                cmg = dcp * ph / 24.0; ceg = dcp * (24 - ph) / 24.0
                for f, cnt in r.get("features", {}).items():
                    grads[("mg", f)] = grads.get(("mg", f), 0.0) + cmg * cnt
                    grads[("eg", f)] = grads.get(("eg", f), 0.0) + ceg * cnt
                if model.pst_mode == "sparse":
                    for kk, v in r.get("pst_sparse_mg", {}).items():
                        grads[("pst_mg", kk)] = grads.get(("pst_mg", kk), 0.0) + cmg * v
                    for kk, v in r.get("pst_sparse_eg", {}).items():
                        grads[("pst_eg", kk)] = grads.get(("pst_eg", kk), 0.0) + ceg * v
                    grads[("agg", "mat_mg")] = grads.get(("agg", "mat_mg"), 0.0) + cmg * r.get("mat_mg", 0)
                    grads[("agg", "mat_eg")] = grads.get(("agg", "mat_eg"), 0.0) + ceg * r.get("mat_eg", 0)
                elif args.tune_aggregate:
                    grads[("agg", "mat_mg")] = grads.get(("agg", "mat_mg"), 0.0) + cmg * r.get("mat_mg", 0)
                    grads[("agg", "pstpos_mg")] = grads.get(("agg", "pstpos_mg"), 0.0) + cmg * r.get("pstpos_mg", 0)
                    grads[("agg", "mat_eg")] = grads.get(("agg", "mat_eg"), 0.0) + ceg * r.get("mat_eg", 0)
                    grads[("agg", "pstpos_eg")] = grads.get(("agg", "pstpos_eg"), 0.0) + ceg * r.get("pstpos_eg", 0)
            for (kind, key), g in grads.items():
                target = {"mg": model.w_mg, "eg": model.w_eg, "pst_mg": model.pst_mg_w,
                          "pst_eg": model.pst_eg_w, "agg": model.agg}[kind]
                initd = {"mg": model.init_mg, "eg": model.init_eg, "pst_mg": model.pst_mg_init,
                         "pst_eg": model.pst_eg_init, "agg": model.agg_init}[kind]
                if args.l2_init:
                    g += args.l2_init * (target[key] - initd[key])
                st = adam_state((kind, key)); st[2] += 1
                st[0] = 0.9 * st[0] + 0.1 * g
                st[1] = 0.999 * st[1] + 0.001 * g * g
                mhat = st[0] / (1 - 0.9 ** st[2]); vhat = st[1] / (1 - 0.999 ** st[2])
                target[key] -= args.lr * mhat / (math.sqrt(vhat) + 1e-8)
        if (epoch + 1) % 10 == 0 or epoch == 0:
            mm = metrics(model, train, args.scale); mv = metrics(model, val, args.scale)
            print(f"[texel_train] epoch {epoch+1}/{args.epochs} trainLL={mm['logloss']:.4f} "
                  f"valLL={mv['logloss'] if mv['logloss'] is None else round(mv['logloss'],4)}", flush=True)

    final_m = all_metrics("final")
    out = {
        "meta": {"link": "P(white score)=sigmoid(cp_white/scale)", "scale": args.scale,
                 "split": "by game_id (whole games)", "seed": args.seed,
                 "n_rows": len(rows), "n_games": len(game_ids),
                 "train": {"positions": len(train), "games": len(game_ids) - nval},
                 "val": {"positions": len(val), "games": nval},
                 "pst_mode": args.pst_mode, "tune_aggregate": args.tune_aggregate,
                 "threat_scale_used_for_init": threat_scale,
                 "epochs": args.epochs, "lr": args.lr, "batch_size": args.batch_size},
        "metrics": {"init": init_m, "final": final_m},
        "init_weights": {f: {"mg": model.init_mg[f], "eg": model.init_eg[f]} for f in tun_mg},
        "weights": {f: {"mg": model.w_mg[f], "eg": model.w_eg[f]} for f in tun_mg},
        "aggregate": model.agg,
        "aggregate_init": model.agg_init,
    }
    if args.pst_mode == "sparse":
        out["pst_sparse_weights"] = {kk: {"mg": model.pst_mg_w[kk], "eg": model.pst_eg_w[kk]}
                                     for kk in model.pst_mg_w}
    out_path = Path(args.out); out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2))
    print(f"[texel_train] wrote {out_path}")
    print(f"[texel_train] FINAL train logloss={final_m['train']['logloss']:.4f} cpMAE={final_m['train']['cp_mae']:.1f} | "
          f"val logloss={final_m['val']['logloss']} cpMAE={final_m['val']['cp_mae']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
