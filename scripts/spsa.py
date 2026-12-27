#!/usr/bin/env python3
"""
SPSA driver for GM runtime search constants (Phase-4 tuning harness).

Per iteration k:
  1. Draw Bernoulli perturbations Delta_i in {-1,+1} for every parameter.
  2. Play ONE short match candidate(+) vs candidate(-) through the match
     QUEUE wrapper scripts/run_match.ps1 (never tests/match.py directly),
     at the configured movetime (default 40 ms). Plus/minus option strings
     are built from tuning/params.json (name=startval,...), clamped to
     [min,max] and rounded to int (all tuned options are UCI spins/ints).
  3. Loss L = -mean_score(plus). Gradient estimate in step-normalised
     units u_i = theta_i / step_i:
         g_i = (L(theta+c_k*Delta) - L(theta-c_k*Delta)) / (2*c_k*Delta_i)
     with c_k = c0 * (k+1)^(-gamma) (gamma default 0.101, c0 default 1.0,
     i.e. the first perturbation is +-step_i before rounding). If rounding
     makes a plus/minus value identical for some i, that component's
     effective perturbation is 0 and its gradient component is 0.
  4. Update (default Adam-style, --update adam):
         m_i <- b1*m_i + (1-b1)*g_i ; v_i <- b2*v_i + (1-b2)*g_i^2
         u_i <- u_i - lr_k * mhat_i / (sqrt(vhat_i)+eps),
         lr_k = lr0 * (k+1)^(-alpha_decay)   (defaults lr0=0.30,
         alpha_decay=0.101) -- in normalised units, so a consistent
         gradient moves a parameter by up to ~lr0*step_i per iteration.
     Classic SPSA (--update classic):
         a_k = a0 / (A+k+1)^alpha_spsa (defaults a0=10, A=10,
         alpha_spsa=0.602); u_i <- u_i - a_k * g_i.
  5. Clamp theta to [min,max] (float state kept unrounded for the update;
     only the match values are rounded ints), then log one CSV row.

CSV log (--log): one row per iteration with iter, seed, theta (pre-update),
plus/minus values, Delta, score_plus, grad_*, theta_next_*, adam moments,
wall seconds, games, movetime, mode. Re-running with the same --log resumes:
theta_next_*/adam_* from the last row, iteration numbering and the k-decays
continue from there (pass the same --log path; --resume is implicit when the
file exists and is non-empty).

Affinity: on Windows the driver tries to pin itself (and therefore children
spawned from it) to E-cores with ProcessorAffinity mask 65280 (0xFF00;
--affinity-mask 0 disables). Best-effort only: a failure is a warning.

Fixed-node screening: --fixed-nodes N is accepted for documentation /
screening intent only. The match path (tests/match.py via
scripts/run_match.ps1) is movetime-only -- the engine ignores `go nodes`
(see tests/README_MATCHES.md / match.py docstring) -- so this driver REFUSES
to run a real match in fixed-nodes mode rather than pretending nodes were
honoured. Final verdicts are therefore always time-based: after any SPSA
screening, confirm the endpoint vs baseline with a movetime SPRT through
run_match.ps1 (options unchanged, UCI spin options at match time). In
--dry-run the flag prints a loud warning and the (movetime) commands that
WOULD be the screening template, labelled accordingly.

Usage:
  python scripts/spsa.py --engine tests/bin/gm.exe --iterations 60 \
      --games 200 --movetime 40 --seed 123 --out tuning/run1
  python scripts/spsa.py --engine tests/bin/gm.exe --iterations 3 --dry-run
"""
import argparse
import csv
import ctypes
import json
import math
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PARAMS = ROOT / "tuning" / "params.json"
DEFAULT_ENGINE = ROOT / "tests" / "bin" / "gm.exe"


def set_affinity(mask):
    if not mask or sys.platform != "win32":
        return
    try:
        k = ctypes.windll.kernel32
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        k.SetProcessAffinityMask.restype = ctypes.c_int
        h = k.GetCurrentProcess()
        ok = k.SetProcessAffinityMask(h, int(mask))
        print(f"[spsa] ProcessorAffinity mask={int(mask)} ok={bool(ok)}", flush=True)
    except Exception as e:  # best-effort
        print(f"[spsa] WARNING affinity not set: {e}", flush=True)


def load_params(path):
    data = json.loads(Path(path).read_text())
    params = data["params"]
    names = [p["name"] for p in params]
    if len(names) != len(set(names)):
        raise ValueError("duplicate parameter names in params file")
    for p in params:
        for k in ("name", "start", "min", "max", "step"):
            if k not in p:
                raise ValueError(f"param missing {k}: {p!r}")
        if not (p["min"] <= p["start"] <= p["max"]):
            raise ValueError(f"start outside [min,max]: {p!r}")
        if p["step"] <= 0:
            raise ValueError(f"step must be > 0: {p!r}")
    return params


def clamp_round(theta_float_state, params, pert):
    """theta +/- pert, clamped to [min,max], rounded to int (spin options)."""
    out = {}
    for p in params:
        n = p["name"]
        v = theta_float_state[n] + pert[n]
        v = min(max(v, float(p["min"])), float(p["max"]))
        out[n] = int(round(v))
    return out


def opt_string(values, params):
    return ",".join(f"{p['name']}={values[p['name']]}" for p in params)


def build_match_command(engine, plus, minus, params, games, movetime, seed, outdir, root=ROOT):
    ps = shutil.which("powershell") or shutil.which("pwsh")
    if ps is None:
        raise RuntimeError("powershell/pwsh not found: run_match.ps1 queue wrapper is required")
    script = str(root / "scripts" / "run_match.ps1")
    cmd = [ps, "-ExecutionPolicy", "Bypass", "-File", script,
           "-A", str(engine), "-B", str(engine),
           "-AName", "SPSAplus", "-BName", "SPSAminus",
           "-AOpt", opt_string(plus, params), "-BOpt", opt_string(minus, params),
           "-Games", str(games), "-Movetime", str(movetime),
           "-Seed", str(seed), "-Sprt", "off", "-FixedN",
           "-Out", str(outdir)]
    return cmd


def shell_join(cmd):
    # Readable, copy-pasteable rendering for --dry-run (PowerShell quoting).
    parts = []
    for tok in cmd:
        if any(c in tok for c in ' ,"\''):
            parts.append('"' + tok.replace('"', '\\"') + '"')
        else:
            parts.append(tok)
    return " ".join(parts)


def read_score(outdir):
    summ = Path(outdir) / "summary.json"
    data = json.loads(summ.read_text())
    return float(data["p"]), data


def fieldnames(params):
    names = [p["name"] for p in params]
    cols = ["iter", "seed", "games", "movetime", "mode", "update",
            "score_plus", "loss_diff", "wall_s", "match_out"]
    for n in names:
        cols += [f"theta_{n}", f"plus_{n}", f"minus_{n}", f"delta_{n}",
                 f"grad_{n}", f"theta_next_{n}", f"adam_m_{n}", f"adam_v_{n}"]
    return cols


def resume_state(log_path, params):
    """Return (theta_float, adam_m, adam_v, next_iter) or None if no log."""
    if not log_path or not Path(log_path).exists() or Path(log_path).stat().st_size == 0:
        return None
    with open(log_path, newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return None
    last = rows[-1]
    theta = {p["name"]: float(last[f"theta_next_{p['name']}"]) for p in params}
    m = {p["name"]: float(last.get(f"adam_m_{p['name']}", 0.0) or 0.0) for p in params}
    v = {p["name"]: float(last.get(f"adam_v_{p['name']}", 0.0) or 0.0) for p in params}
    return theta, m, v, int(last["iter"]) + 1, len(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1] if __doc__ else "")
    ap.add_argument("--engine", default=str(DEFAULT_ENGINE))
    ap.add_argument("--params", default=str(DEFAULT_PARAMS))
    ap.add_argument("--iterations", type=int, default=60)
    ap.add_argument("--games", type=int, default=200,
                    help="games in the single plus-vs-minus match per iteration (even)")
    ap.add_argument("--movetime", type=int, default=40)
    ap.add_argument("--seed", type=int, default=123)
    ap.add_argument("--out", default="tuning/run1", help="base dir; per-iter matches under <out>/iterKKK")
    ap.add_argument("--log", default=None, help="CSV log path (default <out>/spsa_log.csv); existing file => resume")
    ap.add_argument("--update", choices=["adam", "classic"], default="adam")
    ap.add_argument("--lr0", type=float, default=0.30, help="Adam lr in step-normalised units")
    ap.add_argument("--a0", type=float, default=10.0, help="classic SPSA a0 (normalised units)")
    ap.add_argument("--A", type=float, default=10.0)
    ap.add_argument("--alpha-spsa", type=float, default=0.602, help="classic SPSA decay exponent")
    ap.add_argument("--alpha-decay", type=float, default=0.101)
    ap.add_argument("--gamma", type=float, default=0.101)
    ap.add_argument("--c0", type=float, default=1.0, help="initial perturbation in step units")
    ap.add_argument("--beta1", type=float, default=0.9)
    ap.add_argument("--beta2", type=float, default=0.999)
    ap.add_argument("--allow-crashes", action="store_true", help="do not abort iteration on crashed/timeout/short match")
    ap.add_argument("--fixed-nodes", type=int, default=0,
                    help="screening intent only; see module docstring (real runs refuse)")
    ap.add_argument("--affinity-mask", type=int, default=65280)
    ap.add_argument("--dry-run", action="store_true",
                    help="print exact match commands; theta held fixed (no scores), nothing runs")
    args = ap.parse_args(argv)
    set_affinity(args.affinity_mask)

    if args.fixed_nodes and not args.dry_run:
        print(f"[spsa] ERROR: --fixed-nodes {args.fixed_nodes} requested, but the match path "
              f"(tests/match.py via scripts/run_match.ps1) is movetime-only and the engine "
              f"ignores `go nodes`. Refusing to pretend. Use time-based screening; final "
              f"verdicts are always movetime SPRTs. See module docstring.", file=sys.stderr)
        return 2

    params = load_params(args.params)
    out_base = Path(args.out) if Path(args.out).is_absolute() else ROOT / args.out
    log_path = Path(args.log) if args.log else out_base / "spsa_log.csv"
    if not log_path.is_absolute():
        log_path = ROOT / log_path if not str(log_path).startswith(str(ROOT)) else log_path

    theta = {p["name"]: float(p["start"]) for p in params}
    adam_m = {p["name"]: 0.0 for p in params}
    adam_v = {p["name"]: 0.0 for p in params}
    start_iter = 0
    resumed = resume_state(log_path, params)
    if resumed:
        theta, adam_m, adam_v, start_iter, nrows = resumed
        print(f"[spsa] resume: {log_path} ({nrows} rows) -> next iter {start_iter} theta={theta}", flush=True)

    rng = random.Random(args.seed)
    # Fast-forward RNG past already-logged iterations using the exact same
    # rng.choice([-1, 1]) draw used in the loop below so a resumed run stays
    # synchronized with the original perturbation sequence.
    for _ in range(start_iter * len(params)):
        rng.choice([-1, 1])

    mode = f"fixed-nodes-screening({args.fixed_nodes})UNSUPPORTED" if args.fixed_nodes else "time"
    log_f = None
    writer = None
    if not args.dry_run:
        out_base.mkdir(parents=True, exist_ok=True)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        exists = log_path.exists() and log_path.stat().st_size > 0
        log_f = open(log_path, "a", newline="")
        writer = csv.DictWriter(log_f, fieldnames=fieldnames(params))
        if not exists:
            writer.writeheader(); log_f.flush()

    try:
        for kk in range(args.iterations):
            k = start_iter + kk
            # --- perturbations (step-normalised) ---
            deltas = {p["name"]: rng.choice([-1, 1]) for p in params}
            c_k = args.c0 * (k + 1) ** (-args.gamma)
            pert_plus = {p["name"]: deltas[p["name"]] * c_k * float(p["step"]) for p in params}
            pert_minus = {p["name"]: -deltas[p["name"]] * c_k * float(p["step"]) for p in params}
            plus = clamp_round(theta, params, pert_plus)
            minus = clamp_round(theta, params, pert_minus)
            match_out = out_base / f"iter{k:04d}"
            seed_k = args.seed + k
            cmd = build_match_command(args.engine, plus, minus, params,
                                      args.games, args.movetime, seed_k, match_out)
            if args.dry_run:
                if args.fixed_nodes:
                    print(f"[spsa] WARNING fixed-nodes screening requested ({args.fixed_nodes}); "
                          f"match path is movetime-only -- commands below are the time-based template.")
                print(f"[spsa] dry-run iter {k} seed={seed_k} c_k={c_k:.4f} "
                      f"plus={plus} minus={minus}")
                print(shell_join(cmd))
                continue

            t0 = time.time()
            print(f"[spsa] iter {k} seed={seed_k} plus={plus} minus={minus}", flush=True)
            print(shell_join(cmd), flush=True)
            rc = subprocess.call(cmd, cwd=str(ROOT))
            wall = time.time() - t0
            if rc != 0:
                print(f"[spsa] ERROR match failed rc={rc} at iter {k}; logging aborted row", file=sys.stderr)
                # Log with score 0.9? No: log NaN-ish zeros and stop -- resume re-runs this iter
                # only if the operator truncates the row; simpler: do not log, exit nonzero.
                return 1
            score_plus, summ = read_score(match_out)
            n_games = int(summ.get("n_games", 0) or 0)
            crashes_total = (int((summ.get("engine_a") or {}).get("crashes", 0) or 0)
                             + int((summ.get("engine_b") or {}).get("crashes", 0) or 0))
            timeouts = int(summ.get("timeout_games", 0) or 0)
            expected_games = args.games - (args.games % 2)
            invalid = (summ.get("valid") is False) or (crashes_total > 0) or (timeouts > 0) or (n_games < expected_games)
            if invalid and not args.allow_crashes:
                print(f"[spsa] ERROR invalid match at iter {k}: n_games={n_games}/{expected_games} "
                      f"crashes={crashes_total} timeouts={timeouts} valid={summ.get('valid')}; aborting without logging",
                      file=sys.stderr)
                return 1
            loss_plus = -score_plus
            loss_minus = -(1.0 - score_plus)  # minus is B: its mean score = 1 - plus mean
            loss_diff = loss_plus - loss_minus  # = 1 - 2*score_plus

            # Gradient in normalised units; effective (rounded) half-perturbation.
            grad_u = {}
            for p in params:
                n = p["name"]
                eff = (plus[n] - minus[n]) / 2.0 / float(p["step"])  # normalised half-width
                if eff == 0.0:
                    grad_u[n] = 0.0
                else:
                    grad_u[n] = loss_diff / (2.0 * eff)
            theta_next = dict(theta)
            if args.update == "adam":
                lr_k = args.lr0 * (k + 1) ** (-args.alpha_decay)
                for p in params:
                    n = p["name"]
                    g = grad_u[n]
                    adam_m[n] = args.beta1 * adam_m[n] + (1 - args.beta1) * g
                    adam_v[n] = args.beta2 * adam_v[n] + (1 - args.beta2) * g * g
                    mhat = adam_m[n] / (1 - args.beta1 ** (k + 1))
                    vhat = adam_v[n] / (1 - args.beta2 ** (k + 1))
                    step_u = lr_k * mhat / (math.sqrt(vhat) + 1e-8)
                    theta_next[n] = theta[n] - step_u * float(p["step"])
            else:
                a_k = args.a0 / ((args.A + k + 1) ** args.alpha_spsa)
                for p in params:
                    n = p["name"]
                    theta_next[n] = theta[n] - a_k * grad_u[n] * float(p["step"])
            for p in params:
                n = p["name"]
                theta_next[n] = min(max(theta_next[n], float(p["min"])), float(p["max"]))

            row = {"iter": k, "seed": seed_k, "games": args.games, "movetime": args.movetime,
                   "mode": mode, "update": args.update, "score_plus": score_plus,
                   "loss_diff": loss_diff, "wall_s": round(wall, 3), "match_out": str(match_out)}
            for p in params:
                n = p["name"]
                row[f"theta_{n}"] = theta[n]; row[f"plus_{n}"] = plus[n]
                row[f"minus_{n}"] = minus[n]; row[f"delta_{n}"] = deltas[n]
                row[f"grad_{n}"] = grad_u[n]; row[f"theta_next_{n}"] = theta_next[n]
                row[f"adam_m_{n}"] = adam_m[n]; row[f"adam_v_{n}"] = adam_v[n]
            writer.writerow(row); log_f.flush()
            print(f"[spsa] iter {k} score_plus={score_plus:.4f} loss_diff={loss_diff:+.4f} "
                  f"wall={wall:.1f}s theta_next={ {n: round(v, 3) for n, v in theta_next.items()} }", flush=True)
            theta = theta_next
    finally:
        if log_f:
            log_f.close()
    if args.dry_run:
        print(f"[spsa] dry-run done (no matches run, theta held at start/resumed values)")
    else:
        print(f"[spsa] done. final theta={theta}\n[spsa] log={log_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
