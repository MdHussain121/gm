# TESTING — gates, proxies and match discipline (study round)

This file is the short contract every change in the engine-study round
must satisfy. Evidence levels used in all reports:

- **LEVEL A** — bit-identical behaviour (bench signature unchanged) and
  faster by paired measurement. Safe to default on.
- **LEVEL B** — proxies improved/neutral **and** the 100-game no-harm
  screen did not show harm (screen CI upper bound ≥ 0). *Not* proven Elo.
- **LEVEL C** — coded but unproven/inconclusive. Stays default OFF.

A result inside its confidence interval is “no measurable difference”.
Proxy gains are never reported as Elo, and Elo estimates from different
techniques are never added together.

## Bench-signature gate (run first, run after every merge)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\bench_check.ps1 -Engine <exe>
# release/opt1 reference: sig 5c672c75f20864e3, nodes 5741032 at bench 12
#   (StagedPick=0 equivalent: d14080e2358fd631 / 5302475)
```

With every new study option OFF, the signature must equal the release/opt1
default. Behaviour-preserving fixes keep it identical, period.

## Gates before a task branch merges into `study/integration`

1. Full test suite (`python tests/run_tests.py`), canonical perft,
   100k-game Zobrist probe, fuzz suite.
2. ASan+UBSan build run (`make asan` or `tests/run_sanitizers.ps1`).
3. No illegal bestmoves in bench/probe runs.
4. Bench gate above (options OFF identical; options ON recorded).

After each merge into integration: bench gate + P1 (speed) + P2 (proxy).

## Proxies (build/reuse; carry most of the evidence)

- **P1 speed** — `scripts/proxy_bench.ps1`: paired interleaved bench,
  pinned single P-core, ≥8 pairs, median + spread. Never during matches.
- **P2 strength proxy** — `scripts/proxy_p2.py`: centipawn-loss suite
  vs Stockfish-labelled positions (engine 50 ms/move). Rebuilt study-round
  suite: 2,000 positions, seed 20261210, SF17 depth-18 labels.
- **P3 tactics** — `scripts/proxy_p3.py`: ≥200 positions, solve count at
  fixed movetime/depth.
- **P4 search efficiency** — `scripts/proxy_p4.py`: nodes/time-to-depth
  10–14 + best-move stability.
- **P6 trigger counts** — throwaway instrumentation (never committed):
  firing rate per node and sampled wrong-prune rate for every
  pruning/reduction/extension candidate. Firing on >~35% of nodes is a
  retune signal before any screen (the study's failed features fired
  on 21–61%).

Baselines for release/opt1 are recorded before any change and re-measured
in the same quiet window as each candidate.

## Matches: budget, screens, parallelism

- Ledger: a local budget file (gitignored; pass it explicitly with
  `-BudgetFile`). Global cap **1,600** games; final
  confirmation reserve **400** (screens never touch it); subcaps enforced
  by the operator and the ledger log: screens 800 (≤8×100), control 200,
  verifier self-play 100, bisect 100. `scripts/run_match.ps1` refuses
  anything that would break cap/reserve — never loosen it.
- Screens: 100 games, 60 ms/move, same book + seed for both engines,
  both colours per opening, default Hash 128 MB (2 MB only for
  TT-replacement items, with a 128 MB check). Reject if the 95% CI upper
  bound is below 0. A screen can only reject harm; it cannot prove a gain.
- Parallel batches: `scripts/run_screen_batch.ps1` — one pinned P-core
  per concurrent match, baseline and candidate always under identical
  conditions, **one control match (baseline vs itself) per batch**; a
  control whose CI excludes 0 invalidates the batch (rerun; budget
  permitting). The parallel limit N comes from PT1 calibration
  (per-game nps within 3% of solo) measured in a quiet window; at least
  2 cores stay reserved for the orchestrator/builds. Speed benchmarks
  never run while matches run on the same chip.

## Worktree/branch discipline

One worktree per task from `release/opt1` (`study/<task>` branches).
Only the orchestrator merges into `study/integration`, one branch at a
time, re-running gates after each merge. `main` is never touched by this
round; close-out backs everything up (`git bundle`), removes worktrees,
keeps all `study/*` branches and tags their tips.
