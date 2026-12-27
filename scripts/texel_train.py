#!/usr/bin/env python3
"""
texel_train.py -- Phase-4 Texel trainer (logistic / cross-entropy).

Model (link function, stated explicitly):
    P(White score) = sigmoid((cp_white + tempo_sign * tempo) / scale)
                     scale default 400 (or --calibrate-k to fit K on train)
    cp_white = eg_factor * (phase*mg_total + (24-phase)*eg_total)/24
               (0 if dead_material; eg_factor is the dumped bishop/KPK
                multiplier 1.0/0.6/0.3/0.0, applied, never fitted)
    mg_total = AGG_mg + extra_mg + sum_f w_mg[f]*count[f]   (likewise eg_total)
where AGG_* are the dumped aggregate sums (mat_* material value and
pstpos_* PSQT sums; locked at weight 1.0 unless --tune-aggregate, or
replaced by per-square ±1 counts * PSQT weights in --pst-mode sparse).
tempo_sign = +1 if side == 'w' else -1 (0 for dead_material).

Target y = (result_wdl+1)/2 in {1.0, 0.5, 0.0} (White perspective).
Loss = mean binary cross-entropy with fractional y (logloss),
minimised by minibatch Adam (--epochs/--lr/--batch-size).

Backends (--backend auto|numpy|torch|stdlib):
  - numpy: vectorized CPU minibatch Adam (default when numpy is installed)
  - torch: PyTorch CPU minibatch Adam (optional when torch is installed)
  - stdlib: pure-Python reference loop (zero external dependencies)

Best-val checkpointing restores the weights from the epoch with the lowest
validation logloss (when validation split is non-empty).

Split BY GAME (mandatory): game_ids are shuffled with --seed and whole
games assigned train/val (--val-fraction).

Usage:
  python scripts/texel_train.py --dump tuning/texel/dump.jsonl \
      --out tuning/texel/weights.json --epochs 50 --lr 1.0 --calibrate-k
"""
import argparse
import copy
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

# PeSTO piece-square tables from src/eval.h (a8 = index 0, White view) for
# initialising --pst-mode sparse weights applied to exact ±1 square counts.
_PT_NAMES = ["P", "N", "B", "R", "Q", "K"]
MGP_INIT = {
    "P": [0,0,0,0,0,0,0,0, 98,134,61,95,68,126,34,-11, -6,7,26,31,65,56,25,-20, -14,13,6,21,23,12,17,-23,
          -27,-2,-5,12,17,6,10,-25, -26,-4,-4,-10,3,3,33,-12, -35,-1,-20,-23,-15,24,38,-22, 0,0,0,0,0,0,0,0],
    "N": [-167,-89,-34,-49,61,-97,-15,-107, -73,-41,72,36,23,62,7,-17, -47,60,37,65,84,129,73,44, -9,17,19,53,37,69,18,22,
          -13,4,16,13,28,19,21,-8, -23,-9,12,10,19,17,25,-16, -29,-53,-12,-3,-1,18,-14,-19, -105,-21,-58,-33,-17,-28,-19,-23],
    "B": [-29,4,-82,-37,-25,-42,7,-8, -26,16,-18,-13,30,59,18,-47, -16,37,43,40,35,50,37,-2, -4,5,19,50,37,37,7,-2,
          -6,13,13,26,34,12,10,4, 0,15,15,15,14,27,18,10, 4,15,16,0,7,21,33,1, -33,-3,-14,-21,-13,-12,-39,-21],
    "R": [32,42,32,51,63,9,31,43, 27,32,58,62,80,67,26,44, -5,19,26,36,17,45,61,16, -24,-11,7,26,24,35,-8,-20,
          -36,-26,-12,-1,9,-7,6,-23, -45,-25,-16,-17,3,0,-5,-33, -44,-16,-20,-9,-1,11,-6,-71, -19,-13,1,17,16,7,-37,-26],
    "Q": [-28,0,29,12,59,44,43,45, -24,-39,-5,1,-16,57,28,54, -13,-17,7,8,29,56,47,57, -27,-27,-16,-16,-1,17,-2,1,
          -9,-26,-9,-10,-2,-4,3,-3, -14,2,-11,-2,-5,2,14,5, -35,-8,11,2,8,15,-3,1, -1,-18,-9,10,-15,-25,-31,-50],
    "K": [-65,23,16,-15,-56,-34,2,13, 29,-1,-20,-7,-8,-4,-38,-29, -9,24,2,-16,-20,6,22,-22, -17,-20,-12,-27,-30,-25,-14,-36,
          -49,-1,-27,-39,-46,-44,-33,-51, -14,-14,-22,-46,-44,-30,-15,-27, 1,7,-8,-64,-43,-16,9,8, -15,36,12,-54,8,-28,24,14],
}
EGP_INIT = {
    "P": [0,0,0,0,0,0,0,0, 178,173,158,134,147,132,165,187, 94,100,85,67,56,53,82,84, 32,24,13,5,-2,4,17,17,
          13,9,-3,-7,-7,-8,3,-1, 4,7,-6,1,0,-5,-1,-8, 13,8,8,10,13,0,2,-7, 0,0,0,0,0,0,0,0],
    "N": [-58,-38,-13,-28,-31,-27,-63,-99, -25,-8,-25,-2,-9,-25,-24,-52, -24,-20,10,9,-1,-9,-19,-41, -17,3,22,22,22,11,8,-18,
          -18,-6,16,25,16,17,4,-18, -23,-3,-1,15,10,-3,-20,-22, -42,-20,-10,-5,-2,-20,-23,-44, -29,-51,-23,-15,-22,-18,-50,-64],
    "B": [-14,-21,-11,-8,-7,-9,-17,-24, -8,-4,7,-12,-3,-13,-4,-14, 2,-8,0,-1,-2,6,0,4, -3,9,12,9,14,10,3,2,
          -6,3,13,19,7,10,-3,-9, -12,-3,8,10,13,3,-7,-15, -14,-18,-7,-1,4,-9,-15,-27, -23,-9,-23,-5,-9,-16,-5,-17],
    "R": [13,10,18,15,12,12,8,5, 11,13,13,11,-3,3,8,3, 7,7,7,5,4,-3,-5,-3, 4,3,13,1,2,1,-1,2,
          3,5,8,4,-5,-6,-8,-11, -4,0,-5,-1,-7,-12,-8,-16, -6,-6,0,2,-9,-9,-11,-3, -9,2,3,-1,-5,-13,4,-20],
    "Q": [-9,22,22,27,27,19,10,20, -17,20,32,41,58,25,30,0, -20,6,9,49,47,35,19,9, 3,22,24,45,57,40,57,36,
          -18,28,19,47,31,34,39,23, -16,-27,15,6,9,17,10,5, -22,-23,-30,-16,-16,-23,-36,-32, -33,-28,-22,-43,-5,-32,-20,-41],
    "K": [-74,-35,-18,-18,-11,15,4,-17, -12,17,14,17,17,38,23,11, 10,17,23,15,20,45,44,13, -8,22,24,27,26,33,26,3,
          -18,-4,21,24,27,23,9,-11, -19,-3,11,21,23,16,7,-9, -27,-11,4,13,14,4,-5,-17, -53,-34,-21,-11,-28,-14,-24,-43],
}


def pst_init_value(key, phase_kind):
    pt, sq_s = key.split("_", 1)
    sq = int(sq_s)
    tbl = MGP_INIT if phase_kind == "mg" else EGP_INIT
    return float(tbl[pt][sq]) if pt in tbl and 0 <= sq < 64 else 0.0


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


def row_pst_counts(r):
    """Return exact ±1 piece-square count map from a texel_dump row."""
    if "pst_sparse" in r:
        return r["pst_sparse"]
    return r.get("pst_sparse_mg", {})


def tempo_sign(r):
    if r.get("dead_material") or r.get("eg_factor", 1.0) == 0.0:
        return 0.0
    return 1.0 if r.get("side", "w") == "w" else -1.0


class Model:
    def __init__(self, rows, pst_mode, tune_aggregate, threat_scale, tune_tempo=False):
        ts = threat_scale / 100.0
        self.pst_mode = pst_mode
        self.tune_aggregate = tune_aggregate
        self.tune_tempo = tune_tempo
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
        self.agg = {"mat_mg": 1.0, "mat_eg": 1.0, "pstpos_mg": 1.0, "pstpos_eg": 1.0}
        self.agg_init = dict(self.agg)
        self.tempo_init = float(rows[0].get("tempo", 10.0))
        self.tempo = self.tempo_init
        self.pst_mg_w, self.pst_eg_w = {}, {}
        self.pst_mg_init, self.pst_eg_init = {}, {}
        if pst_mode == "sparse":
            keys = set()
            for r in rows:
                keys.update(row_pst_counts(r).keys())
            for kk in sorted(keys):
                self.pst_mg_w[kk] = self.pst_mg_init[kk] = pst_init_value(kk, "mg")
                self.pst_eg_w[kk] = self.pst_eg_init[kk] = pst_init_value(kk, "eg")

    def snapshot(self):
        return (dict(self.w_mg), dict(self.w_eg), dict(self.pst_mg_w),
                dict(self.pst_eg_w), dict(self.agg), float(self.tempo))

    def restore(self, snap):
        w_mg, w_eg, pm, pe, agg, tempo = snap
        self.w_mg, self.w_eg = dict(w_mg), dict(w_eg)
        self.pst_mg_w, self.pst_eg_w = dict(pm), dict(pe)
        self.agg = dict(agg)
        self.tempo = float(tempo)

    def cp(self, r, use_init=False, include_tempo=False):
        if r.get("dead_material"):
            return 0.0
        wm = self.init_mg if use_init else self.w_mg
        we = self.init_eg if use_init else self.w_eg
        agg = self.agg_init if use_init else self.agg
        mg = float(r.get("extra_mg", 0.0))
        eg = float(r.get("extra_eg", 0.0))
        if self.pst_mode == "sparse":
            pm = self.pst_mg_init if use_init else self.pst_mg_w
            pe = self.pst_eg_init if use_init else self.pst_eg_w
            for kk, cnt in row_pst_counts(r).items():
                mg += pm.get(kk, 0.0) * cnt
                eg += pe.get(kk, 0.0) * cnt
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
        val = raw * r.get("eg_factor", 1.0)
        if include_tempo:
            val += tempo_sign(r) * (self.tempo_init if use_init else self.tempo)
        return val


def metrics(model, rows, scale, use_init=False):
    if not rows:
        return {"n": 0, "logloss": None, "cp_mae": None}
    ll = 0.0
    mae = 0.0
    for r in rows:
        y = (r["result_wdl"] + 1) / 2.0
        cp_no_t = model.cp(r, use_init=use_init, include_tempo=False)
        cp_t = cp_no_t + tempo_sign(r) * (model.tempo_init if use_init else model.tempo)
        p = min(max(sigmoid(cp_t / scale), 1e-12), 1 - 1e-12)
        ll += -(y * math.log(p) + (1 - y) * math.log(1 - p))
        mae += abs(cp_no_t - r.get("eval_white", 0))
    return {"n": len(rows), "logloss": ll / len(rows), "cp_mae": mae / len(rows)}


def calibrate_k(model, rows, lo=50.0, hi=800.0, iters=32):
    """Golden-section search for optimal logistic scale K minimizing logloss."""
    if not rows:
        return 400.0
    cps = [model.cp(r, use_init=True, include_tempo=True) for r in rows]
    ys = [(r["result_wdl"] + 1) / 2.0 for r in rows]

    def loss(k):
        tot = 0.0
        for cp, y in zip(cps, ys):
            p = min(max(sigmoid(cp / k), 1e-12), 1 - 1e-12)
            tot += -(y * math.log(p) + (1 - y) * math.log(1 - p))
        return tot / len(rows)

    phi = (math.sqrt(5.0) - 1.0) / 2.0
    a, b = lo, hi
    c = b - phi * (b - a)
    d = a + phi * (b - a)
    fc, fd = loss(c), loss(d)
    for _ in range(iters):
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - phi * (b - a)
            fc = loss(c)
        else:
            a, c, fc = c, d, fd
            d = a + phi * (b - a)
            fd = loss(d)
    return 0.5 * (a + b)


def _pack_vectors(model, rows):
    """Pack dataset into dense float64 matrices for vectorized numpy/torch training."""
    import numpy as np

    feats = sorted(model.w_mg.keys())
    f_idx = {f: i for i, f in enumerate(feats)}
    pst_keys = sorted(model.pst_mg_w.keys()) if model.pst_mode == "sparse" else []
    p_idx = {k: i for i, k in enumerate(pst_keys)}

    n = len(rows)
    nf = len(feats)
    npst = len(pst_keys)

    # Parameter layout: [w_mg(nf), w_eg(nf), pst_mg(npst), pst_eg(npst), agg(4), tempo(1)]
    off_wmg = 0
    off_weg = off_wmg + nf
    off_pmg = off_weg + nf
    off_peg = off_pmg + npst
    off_agg = off_peg + npst
    off_tempo = off_agg + 4
    n_params = off_tempo + 1

    theta = np.zeros(n_params, dtype=np.float64)
    theta0 = np.zeros(n_params, dtype=np.float64)
    mask = np.ones(n_params, dtype=np.float64)

    for i, f in enumerate(feats):
        theta[off_wmg + i] = theta0[off_wmg + i] = model.init_mg[f]
        theta[off_weg + i] = theta0[off_weg + i] = model.init_eg[f]
    for i, k in enumerate(pst_keys):
        theta[off_pmg + i] = theta0[off_pmg + i] = model.pst_mg_init[k]
        theta[off_peg + i] = theta0[off_peg + i] = model.pst_eg_init[k]
    for i, name in enumerate(("mat_mg", "mat_eg", "pstpos_mg", "pstpos_eg")):
        theta[off_agg + i] = theta0[off_agg + i] = model.agg_init[name]
    theta[off_tempo] = theta0[off_tempo] = model.tempo_init

    if model.pst_mode == "sparse":
        # mat_mg/mat_eg tunable only with --tune-aggregate; pstpos unused in sparse mode
        mask[off_agg + 0] = 1.0 if model.tune_aggregate else 0.0
        mask[off_agg + 1] = 1.0 if model.tune_aggregate else 0.0
        mask[off_agg + 2] = 0.0
        mask[off_agg + 3] = 0.0
    else:
        if not model.tune_aggregate:
            mask[off_agg:off_agg + 4] = 0.0
    if not model.tune_tempo:
        mask[off_tempo] = 0.0

    X_mg = np.zeros((n, n_params), dtype=np.float64)
    X_eg = np.zeros((n, n_params), dtype=np.float64)
    base_mg = np.zeros(n, dtype=np.float64)
    base_eg = np.zeros(n, dtype=np.float64)
    y = np.zeros(n, dtype=np.float64)
    ph = np.zeros(n, dtype=np.float64)
    eg_fac = np.zeros(n, dtype=np.float64)
    t_sgn = np.zeros(n, dtype=np.float64)

    for i, r in enumerate(rows):
        y[i] = (r["result_wdl"] + 1) / 2.0
        if r.get("dead_material"):
            continue
        ph[i] = r.get("phase", 0.0)
        eg_fac[i] = r.get("eg_factor", 1.0)
        t_sgn[i] = tempo_sign(r)
        base_mg[i] = r.get("extra_mg", 0.0)
        base_eg[i] = r.get("extra_eg", 0.0)
        X_mg[i, off_agg + 0] = r.get("mat_mg", 0.0)
        X_eg[i, off_agg + 1] = r.get("mat_eg", 0.0)
        if model.pst_mode == "sparse":
            for k, cnt in row_pst_counts(r).items():
                j = p_idx.get(k)
                if j is not None:
                    X_mg[i, off_pmg + j] = cnt
                    X_eg[i, off_peg + j] = cnt
        else:
            X_mg[i, off_agg + 2] = r.get("pstpos_mg", 0.0)
            X_eg[i, off_agg + 3] = r.get("pstpos_eg", 0.0)
        for f, cnt in r.get("features", {}).items():
            j = f_idx.get(f)
            if j is not None:
                X_mg[i, off_wmg + j] = cnt
                X_eg[i, off_weg + j] = cnt

    w_mg_scale = (ph / 24.0) * eg_fac
    w_eg_scale = ((24.0 - ph) / 24.0) * eg_fac
    X = X_mg * w_mg_scale[:, None] + X_eg * w_eg_scale[:, None]
    X[:, off_tempo] = t_sgn
    base = base_mg * w_mg_scale + base_eg * w_eg_scale

    layout = (feats, pst_keys, off_wmg, off_weg, off_pmg, off_peg, off_agg, off_tempo)
    return X, base, y, theta, theta0, mask, layout


def _unpack_theta(model, theta, layout):
    feats, pst_keys, off_wmg, off_weg, off_pmg, off_peg, off_agg, off_tempo = layout
    for i, f in enumerate(feats):
        model.w_mg[f] = float(theta[off_wmg + i])
        model.w_eg[f] = float(theta[off_weg + i])
    for i, k in enumerate(pst_keys):
        model.pst_mg_w[k] = float(theta[off_pmg + i])
        model.pst_eg_w[k] = float(theta[off_peg + i])
    for i, name in enumerate(("mat_mg", "mat_eg", "pstpos_mg", "pstpos_eg")):
        model.agg[name] = float(theta[off_agg + i])
    model.tempo = float(theta[off_tempo])


def train_numpy(model, train, val, args):
    import numpy as np

    X_tr, b_tr, y_tr, theta, theta0, mask, layout = _pack_vectors(model, train)
    has_val = len(val) > 0
    if has_val:
        X_va, b_va, y_va, _, _, _, _ = _pack_vectors(model, val)

    def np_sigmoid(z):
        z = np.clip(z, -50.0, 50.0)
        return 1.0 / (1.0 + np.exp(-z))

    def np_ll(X, b, y, th):
        p = np.clip(np_sigmoid((X @ th + b) / args.scale), 1e-12, 1.0 - 1e-12)
        return float(-np.mean(y * np.log(p) + (1.0 - y) * np.log(1.0 - p)))

    m = np.zeros_like(theta)
    v = np.zeros_like(theta)
    t = 0
    rng = np.random.default_rng(args.seed)
    best_ll = np_ll(X_va, b_va, y_va, theta) if has_val else float("inf")
    best_theta = theta.copy()
    best_epoch = 0

    for epoch in range(args.epochs):
        perm = rng.permutation(len(y_tr))
        for start in range(0, len(perm), args.batch_size):
            bi = perm[start:start + args.batch_size]
            Xb, bb, yb = X_tr[bi], b_tr[bi], y_tr[bi]
            pred = np_sigmoid((Xb @ theta + bb) / args.scale)
            err = (pred - yb) / (args.scale * len(bi))
            g = Xb.T @ err
            if args.l2_init:
                g = g + args.l2_init * (theta - theta0)
            g = g * mask
            t += 1
            m = 0.9 * m + 0.1 * g
            v = 0.999 * v + 0.001 * (g * g)
            mhat = m / (1.0 - 0.9 ** t)
            vhat = v / (1.0 - 0.999 ** t)
            theta = theta - args.lr * mhat / (np.sqrt(vhat) + 1e-8)

        if has_val:
            vll = np_ll(X_va, b_va, y_va, theta)
            if vll < best_ll:
                best_ll = vll
                best_theta = theta.copy()
                best_epoch = epoch + 1
        if (epoch + 1) % 10 == 0 or epoch == 0:
            tll = np_ll(X_tr, b_tr, y_tr, theta)
            vdisp = round(np_ll(X_va, b_va, y_va, theta), 4) if has_val else None
            print(f"[texel_train/numpy] epoch {epoch+1}/{args.epochs} trainLL={tll:.4f} valLL={vdisp}", flush=True)

    _unpack_theta(model, best_theta if has_val else theta, layout)
    return best_epoch, (best_ll if has_val else None)


def train_torch(model, train, val, args):
    import torch

    X_tr_np, b_tr_np, y_tr_np, th_np, th0_np, mask_np, layout = _pack_vectors(model, train)
    X_tr = torch.tensor(X_tr_np, dtype=torch.float64)
    b_tr = torch.tensor(b_tr_np, dtype=torch.float64)
    y_tr = torch.tensor(y_tr_np, dtype=torch.float64)
    theta = torch.tensor(th_np, dtype=torch.float64, requires_grad=True)
    theta0 = torch.tensor(th0_np, dtype=torch.float64)
    mask = torch.tensor(mask_np, dtype=torch.float64)
    has_val = len(val) > 0
    if has_val:
        X_va_np, b_va_np, y_va_np, _, _, _, _ = _pack_vectors(model, val)
        X_va = torch.tensor(X_va_np, dtype=torch.float64)
        b_va = torch.tensor(b_va_np, dtype=torch.float64)
        y_va = torch.tensor(y_va_np, dtype=torch.float64)

    torch.manual_seed(args.seed)
    opt = torch.optim.Adam([theta], lr=args.lr)

    def t_ll(X, b, y):
        with torch.no_grad():
            logits = (X @ theta + b) / args.scale
            p = torch.clamp(torch.sigmoid(logits), 1e-12, 1.0 - 1e-12)
            return float(-(y * torch.log(p) + (1.0 - y) * torch.log(1.0 - p)).mean())

    best_ll = t_ll(X_va, b_va, y_va) if has_val else float("inf")
    best_theta = theta.detach().clone()
    best_epoch = 0

    for epoch in range(args.epochs):
        perm = torch.randperm(len(y_tr))
        for start in range(0, len(perm), args.batch_size):
            bi = perm[start:start + args.batch_size]
            opt.zero_grad()
            logits = (X_tr[bi] @ theta + b_tr[bi]) / args.scale
            p = torch.clamp(torch.sigmoid(logits), 1e-12, 1.0 - 1e-12)
            loss = -(y_tr[bi] * torch.log(p) + (1.0 - y_tr[bi]) * torch.log(1.0 - p)).mean()
            if args.l2_init:
                loss = loss + 0.5 * args.l2_init * ((theta - theta0) ** 2 * mask).sum()
            loss.backward()
            theta.grad.mul_(mask)
            opt.step()

        if has_val:
            vll = t_ll(X_va, b_va, y_va)
            if vll < best_ll:
                best_ll = vll
                best_theta = theta.detach().clone()
                best_epoch = epoch + 1
        if (epoch + 1) % 10 == 0 or epoch == 0:
            tll = t_ll(X_tr, b_tr, y_tr)
            vdisp = round(t_ll(X_va, b_va, y_va), 4) if has_val else None
            print(f"[texel_train/torch] epoch {epoch+1}/{args.epochs} trainLL={tll:.4f} valLL={vdisp}", flush=True)

    _unpack_theta(model, (best_theta if has_val else theta.detach()).numpy(), layout)
    return best_epoch, (best_ll if has_val else None)


def train_stdlib(model, train, val, args):
    rng = random.Random(args.seed)
    adam = {}
    has_val = len(val) > 0
    best_ll = metrics(model, val, args.scale)["logloss"] if has_val else float("inf")
    best_snap = model.snapshot()
    best_epoch = 0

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
                cp = model.cp(r, include_tempo=True)
                dcp = (sigmoid(cp / args.scale) - y) / args.scale / len(batch)
                dcp_w = dcp * r.get("eg_factor", 1.0)
                ph = r.get("phase", 0)
                cmg = dcp_w * ph / 24.0
                ceg = dcp_w * (24 - ph) / 24.0
                for f, cnt in r.get("features", {}).items():
                    grads[("mg", f)] = grads.get(("mg", f), 0.0) + cmg * cnt
                    grads[("eg", f)] = grads.get(("eg", f), 0.0) + ceg * cnt
                if model.pst_mode == "sparse":
                    for kk, cnt in row_pst_counts(r).items():
                        grads[("pst_mg", kk)] = grads.get(("pst_mg", kk), 0.0) + cmg * cnt
                        grads[("pst_eg", kk)] = grads.get(("pst_eg", kk), 0.0) + ceg * cnt
                    if args.tune_aggregate:
                        grads[("agg", "mat_mg")] = grads.get(("agg", "mat_mg"), 0.0) + cmg * r.get("mat_mg", 0)
                        grads[("agg", "mat_eg")] = grads.get(("agg", "mat_eg"), 0.0) + ceg * r.get("mat_eg", 0)
                elif args.tune_aggregate:
                    grads[("agg", "mat_mg")] = grads.get(("agg", "mat_mg"), 0.0) + cmg * r.get("mat_mg", 0)
                    grads[("agg", "pstpos_mg")] = grads.get(("agg", "pstpos_mg"), 0.0) + cmg * r.get("pstpos_mg", 0)
                    grads[("agg", "mat_eg")] = grads.get(("agg", "mat_eg"), 0.0) + ceg * r.get("mat_eg", 0)
                    grads[("agg", "pstpos_eg")] = grads.get(("agg", "pstpos_eg"), 0.0) + ceg * r.get("pstpos_eg", 0)
                if args.tune_tempo:
                    grads[("tempo", "tempo")] = grads.get(("tempo", "tempo"), 0.0) + dcp * tempo_sign(r)
            for (kind, key), g in grads.items():
                if kind == "tempo":
                    if args.l2_init:
                        g += args.l2_init * (model.tempo - model.tempo_init)
                    st = adam_state((kind, key)); st[2] += 1
                    st[0] = 0.9 * st[0] + 0.1 * g
                    st[1] = 0.999 * st[1] + 0.001 * g * g
                    mhat = st[0] / (1 - 0.9 ** st[2]); vhat = st[1] / (1 - 0.999 ** st[2])
                    model.tempo -= args.lr * mhat / (math.sqrt(vhat) + 1e-8)
                    continue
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
        if has_val:
            mv = metrics(model, val, args.scale)
            if mv["logloss"] < best_ll:
                best_ll = mv["logloss"]
                best_snap = model.snapshot()
                best_epoch = epoch + 1
        if (epoch + 1) % 10 == 0 or epoch == 0:
            mm = metrics(model, train, args.scale)
            mv_ll = metrics(model, val, args.scale)["logloss"] if has_val else None
            print(f"[texel_train/stdlib] epoch {epoch+1}/{args.epochs} trainLL={mm['logloss']:.4f} "
                  f"valLL={None if mv_ll is None else round(mv_ll,4)}", flush=True)

    if has_val:
        model.restore(best_snap)
    return best_epoch, (best_ll if has_val else None)


def pick_backend(requested):
    if requested != "auto":
        return requested
    try:
        import numpy  # noqa: F401
        return "numpy"
    except ImportError:
        return "stdlib"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump", required=True, help="texel_dump JSONL")
    ap.add_argument("--out", required=True, help="weights+metrics JSON output")
    ap.add_argument("--scale", type=float, default=400.0, help="link: P=sigmoid(cp/scale)")
    ap.add_argument("--calibrate-k", action="store_true", help="fit logistic scale K on train split before training")
    ap.add_argument("--epochs", type=int, default=50)
    ap.add_argument("--lr", type=float, default=1.0)
    ap.add_argument("--batch-size", type=int, default=1024)
    ap.add_argument("--val-fraction", type=float, default=0.2)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--l2-init", type=float, default=0.0, help="penalty on (w-w_init)^2")
    ap.add_argument("--pst-mode", choices=["aggregate", "sparse"], default="aggregate")
    ap.add_argument("--tune-aggregate", action="store_true", help="also fit mat/pstpos aggregate scales")
    ap.add_argument("--tune-tempo", action="store_true", help="also fit tempo offset (side-to-move)")
    ap.add_argument("--backend", choices=["auto", "numpy", "torch", "stdlib"], default="auto")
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

    backend = pick_backend(args.backend)
    print(f"[texel_train] rows={len(rows)} games={len(game_ids)} train(pos={len(train)},games={len(game_ids)-nval}) "
          f"val(pos={len(val)},games={nval}) pst_mode={args.pst_mode} tune_aggregate={args.tune_aggregate} "
          f"tune_tempo={args.tune_tempo} backend={backend}", flush=True)

    threat_scale = rows[0].get("threat_scale", 100)
    scales = {r.get("threat_scale", 100) for r in rows}
    if len(scales) > 1:
        print(f"[texel_train] WARNING multiple threat_scale values {sorted(scales)}: using first row's for init", flush=True)
    model = Model(rows, args.pst_mode, args.tune_aggregate, threat_scale, tune_tempo=args.tune_tempo)

    if args.calibrate_k:
        old_k = args.scale
        args.scale = calibrate_k(model, train)
        print(f"[texel_train] K calibrated on train: {old_k:.2f} -> {args.scale:.2f}", flush=True)

    def all_metrics(tag):
        mtr_i = metrics(model, train, args.scale, use_init=True)
        mva_i = metrics(model, val, args.scale, use_init=True)
        mtr = metrics(model, train, args.scale)
        mva = metrics(model, val, args.scale)
        print(f"[texel_train] {tag} train logloss={mtr['logloss']:.4f} cpMAE={mtr['cp_mae']:.2f} | "
              f"val logloss={mva['logloss'] if mva['logloss'] is None else round(mva['logloss'],4)} "
              f"cpMAE={mva['cp_mae']}", flush=True)
        return {"train_init": mtr_i, "val_init": mva_i, "train": mtr, "val": mva}

    init_m = all_metrics("init")
    if backend == "numpy":
        best_epoch, best_val_ll = train_numpy(model, train, val, args)
    elif backend == "torch":
        best_epoch, best_val_ll = train_torch(model, train, val, args)
    else:
        best_epoch, best_val_ll = train_stdlib(model, train, val, args)

    final_m = all_metrics("final")
    tun_mg = sorted(model.w_mg.keys())
    out = {
        "meta": {"link": "P(white score)=sigmoid((cp_white+tempo_sign*tempo)/scale)",
                 "scale": args.scale, "calibrated_k": bool(args.calibrate_k),
                 "split": "by game_id (whole games)", "seed": args.seed,
                 "n_rows": len(rows), "n_games": len(game_ids),
                 "train": {"positions": len(train), "games": len(game_ids) - nval},
                 "val": {"positions": len(val), "games": nval},
                 "pst_mode": args.pst_mode, "tune_aggregate": args.tune_aggregate,
                 "tune_tempo": args.tune_tempo, "backend": backend,
                 "best_val_epoch": best_epoch, "best_val_logloss": best_val_ll,
                 "threat_scale_used_for_init": threat_scale,
                 "epochs": args.epochs, "lr": args.lr, "batch_size": args.batch_size},
        "metrics": {"init": init_m, "final": final_m},
        "init_weights": {f: {"mg": model.init_mg[f], "eg": model.init_eg[f]} for f in tun_mg},
        "weights": {f: {"mg": model.w_mg[f], "eg": model.w_eg[f]} for f in tun_mg},
        "tempo_init": model.tempo_init, "tempo": model.tempo,
        "aggregate": model.agg,
        "aggregate_init": model.agg_init,
    }
    if args.pst_mode == "sparse":
        out["pst_sparse_weights"] = {kk: {"mg": model.pst_mg_w[kk], "eg": model.pst_eg_w[kk]}
                                     for kk in model.pst_mg_w}
        out["pst_sparse_init"] = {kk: {"mg": model.pst_mg_init[kk], "eg": model.pst_eg_init[kk]}
                                  for kk in model.pst_mg_init}
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2))
    print(f"[texel_train] wrote {out_path} (best_val_epoch={best_epoch})")
    print(f"[texel_train] FINAL train logloss={final_m['train']['logloss']:.4f} cpMAE={final_m['train']['cp_mae']:.2f} | "
          f"val logloss={final_m['val']['logloss']} cpMAE={final_m['val']['cp_mae']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
