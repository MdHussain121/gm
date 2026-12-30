# Changelog — GM chess engine

Evidence levels used below: **Measured Elo** (match with confidence
interval), **Partial** (match stopped early/frozen — weak evidence),
**Correctness** (test/audit evidence, no Elo claim), **Unmeasured**
(default chosen without a match). Bench invariant through the pre-opt1
rounds: `bench 12` = `d14080e2358fd631` (5,302,475 nodes); from opt1 the
default (StagedPick ON) is `5c672c75f20864e3` (5,741,032 nodes), with
`StagedPick=0` reproducing the old signature exactly.

## v1.3.0 — 2026-12-31

Engine ID bumped to `GMBot 1.3`. New default bench signature:
`87294ec0d4d36787` (6,856,180 nodes @ depth 12).

- **Correctness & stability:**
  - Fixed `0xC0000005` crash on fresh UCI `searchThread` / `verifiedMateMove()` by binding `gmPawnTTPtr` to `mainTD.pawnTT` (`tests/pawntt_bind_crash_test.cpp`).
  - Syzygy TB score guards, removed halfmove-blind depth-100 TT poisoning, `rule50` WDL handling, mate-in-1 tiebreak, effective castling rights, and limit 7.
  - Search correctness: null-move halfmove / `pliesFromNull`, `ply > 0` root guards, SE `!pv` + `storeMultiCutTT()`, winning-mate timed-only exit, quiet promo SEE, `completedPV` ponder snapshot.
  - Eval, position, book, UCI, and time-management fixes (`A-S5-*`, `A-S1-*`, `A-S7-*`, `A-S9-*`, `A-S10-*`).
  - Reverted `A-S3-01` (cut-node IIR `minDepth` back from 6 to 4) after it did not pass its own SPRT.
- **Same-behaviour speed & memory:**
  - Legality before SEE in staged Stage-1, `pawnTT` in `ThreadData` + persistent RAII `WorkerPool`, slider-attack cache from caps to quiet stage.
  - Polyglot `book.bin` mmap + `splitmix64` (faster startup), deferred 128 MiB TT allocation on `perft`/`divide`, `memset` TT clear, `int16_t` history table.
- **Tooling & verification:**
  - Pentanomial SPRT in `tests/match.py`, fixed Texel/SPSA pipeline, zero-overhead `#ifdef GM_STATS` counters, Makefile/CMake/CI build fixes.
  - GitHub Actions CI green on Linux, macOS, Windows/MinGW, and Linux ASan/UBSan + TSan (`Threads=1,2,4,8`, `ponderhit`/`stop` stress: 0 errors, 0 races).
  - Match vs `v1.2.0` (`fee66e9`) at `5+0.05` (`openings_600.epd`, `Threads=1`, `Hash=128`): `+2.85 ± 6.90` Elo over 4,143 games (`W=1123, L=1090, D=1930`, 0 timeouts, 0 crashes; stopped early before SPRT bound).

## v1.2.0 — 2026-12-24

Engine ID bumped to `GMBot 1.2`. New default bench signature:
`52bd11a23cf308b2` (7,192,786 nodes @ depth 12).

| ID | Change | Measured Gain | Games / Notes |
| --- | --- | --- | --- |
| T01 | `v3` & `native` build targets | +5.75% NPS, +26.7 Elo | 300 games |
| T02 | `GM_FASTPOS=1` default macro | +27.85 Elo | 300 games (already active in base) |
| T04 | `Pos` struct packing & deferred analytic `givesCheckMove` | +3.6% NPS, +12.75 Elo | 300 games |
| T15 | TT-adjusted static eval (`TTScoreEval=1`) | +35.36 Elo | 1,000 games |
| T22 | `HistoryTune`, `CounterMove=1`, `OrderTune` | +23.36 Elo | 1,000 games |
| T31 | `TimeMgmt`, `TimeShare`, `IterGuard`, `PhaseTime` | +305.9 Elo @ 1+0, +9.4 Elo @ 10+0.1 | 700 games (corrected from 1,000) |
| T40 | Lazy SMP (`Threads` 1..16, lockless XOR TT, `ThreadData`) | +155.5 Elo @ `Threads=4` | 200 games (corrected from 520) |
| E03 | `PasserTune=1` (blocked scaling, rook behind passer, rule of the square) | +17.39 Elo | 1,000 games |
| B02 | `BookAutoPly=1` & weighted book mode default | +4.34 Elo | 400 games |
| B01 | Syzygy probe fix & 5-man auto-load | +15.21 Elo | 1,006 games |

## engine-study round — 2026-12-10 (base `release/opt1` `36865bc`; branch `study/integration`, not merged to main)

Budget 1,200/1,600 at final (screens 600, controls 200, final 400).
Full record in `DECISIONS.md` ("engine-study round") and the study
pack (`../engine-study/`).

- **Correctness fixes (bench sig `5c672c75f20864e3` preserved):** B1
  lost-`stop` across mate verification; B2 movegen 220-truncation
  (proven bound 512, perft vs python-chess). Regression tests added.
- **Level B (merged ON, R26 OFF):** R02 qsearch TT mode A, R12 corrected
  PV-tier IIR (`IIRDepth` default 6, range 2–10; `IIRNonPV` deprecated),
  R15 depth-scaled SEE pruning B1 (slope 180) — defaults flipped ON at
  merge (new bench `0d2e6df00b24528a`); R26 `TimeShare`
  node-share/stability time scaling stays default OFF (simulator-judged
  only, S− variant). Each passed its 100-game no-harm screen (except
  R26, simulator) or neutral proxies; combined final confirmation
  **+25.2 Elo [+1.2,+49.3] @400g, 60 ms** vs release/opt1, combo bench
  nodes −17.8%. Rollback tag `pre-study-merge`.
- **Level C (not integrated):** R21 correction history, R11 improving,
  R01 TT rework — screen batch invalidated by an out-of-CI control
  (PT3), rerun unaffordable within budget; branches retained.
- **Dropped:** R03 picker V2 (+23.7% bench nodes), R05 pawnTT 128K
  (paired P1 slower), R02 mode B, R15 B2 quiet pruning.
- **Process (R27):** `TESTING.md`, `scripts/bench_check.ps1`,
  `scripts/run_screen_batch.ps1`.

## opt1 round — 2026-12-10 (base `release/final` `d25ad0f`; head at writing `b96fb5b`)

Budget 700/1200 used: control 100 @0.0 CI[-46.4,+46.4]; StagedPick screen
100 +74.1 [+28.4,+119.7]; verifier legality 100 (30-44-26, 0 crashes);
FINAL 400 pooled +27.0 [+1.8,+52.2] (125W/181D/94L) merged-main vs
`release/final` @60ms. Reserve held; parallel-slot race fix `6949b28`,
`-BudgetFile` `b96fb5b`.

- **Level A — speed (bench sig `d14080e2358fd631` preserved):**
  incremental eval sums `d70ac0e` +2.83% 8/8; SEE reuse `cde22a1`
  +2.50% 8/8; portable `-O3` default `0021d62` +3.9% 7/8 (native release
  target kept, LTO rejected); pawnTT `e0d4a9f`→`4c0bfa3` +11.28% 8/8;
  TT prefetch `97d5088`→`1b826da` +1.98% 8/8.
- **Level B — StagedPick default ON:** `39b87b1` + `4d5e290`. New default
  bench `5c672c75f20864e3` / 5741032; `StagedPick=0` reproduces
  `release/final` (204409@d12 startpos). Evidence: screen
  +74.1 [+28.4,+119.7] @100g, P2 neutral +0.50cp [-1.91,+2.91], P4
  stability 69.7→87.9%, final pooled +27.0 [+1.8,+52.2] @400g incl. all
  changes.
- **Rejected (not merged, archive tags):** speed — pawn-count precompute
  −7.83%, selection 4-way argmax −5.59%, givesCheck threading +0.41% (<bar),
  attacked-shortcircuit −0.25%. Proxy — LmrCap/LmrHist (`4a546c0`),
  CounterMove spin (P2 +0.42cp, blunders worst), proper-IIR config
  (+0.93cp), Razor (+1.47cp) + IirV2 (+1.56cp) (`20a8792`), TTBuckets
  (+2.24cp) (`ad86b8f`): all point-worse on 2400-pos SF17-d18 P2 (SF19
  unavailable — deviation recorded), CIs include 0.
- **Track L / Level C:** `clock_sim` (`bd756d4` merge) 64 games, 0 flags
  (resign-short caveat); `TimeMgmt=1` −27.6% wall/move in sim. Code
  defaults unchanged `MoveOverhead(10)`/`TimeMgmt(0)`. Lichess config
  recommendation: bot `move_overhead_ms 300` (not template 2000) + engine
  `MoveOverhead 100` bullet/`150` blitz/`150-200` rapid, `TimeMgmt 1`
  pending clock-SPRT, `Hash 128`. SMP report-only (R5 3-5d, TSan
  unavailable on Windows). R6/P5 blocked: PGN inputs NONE, no bot username
  in repo; export spec `reports/opt1/research-R6bots.md` (reports now in
  `../gm-backup-2026-12-10/opt1-reports/`). Credits: ideas only — CPWiki
  (CC BY-SA), lichess-bot template values (AGPL-3.0 config),
  Stockfish/Berserk/Ethereal/Weiss (GPL-3.0) technique references,
  Fathom MIT pre-existing. Verifier v1 CONDITIONAL (F1 MAJOR→`b96fb5b`,
  F2 MINOR fixed); v2 PASS full suite 147 cases 0 FAIL (100k zobrist,
  fuzz 150).

## Final consolidation — 2026-12-10 (release/final)

No engine behaviour change. Shipped book/Syzygy/instant code was already
in `main`; experimental default-OFF branches were preserved as
`archive/*` tags instead of merged (see DECISIONS.md). Tree cleaned to
the final layout (reports/docs/results/binaries/book.bin/tablebases moved
to an out-of-tree archive; originals remain in git history and in the
verified backup bundle). Gates on the pre-cleanup tree: full suite
147 cases PASS (0 FAIL), 100k-game Zobrist PASS, fuzz 150/150,
ASan+UBSan PASS, bench exact.

Final build recipe (SHA256 of the recipe files at release/final):
Makefile `F680CC47130FB8D2FAD7DA3FA1B565448CB88A9F2A39388A64B85EC6E33A6C29`,
CMakeLists.txt `BDDBCAB5D45D00046916A5DB750E6E150EBEB51B96304A81F07E4BFE1609AA15`,
gm.cpp `89ADEA3D518F206E9350EABB740096ABA5D75EBD4A45E02F1AD451ECB09ACA44`.
Release binary (built `-O3 -march=native`, CPU-specific) is kept outside
the repo with its SHA256; rebuild from this recipe instead of committing it.

## Book / Syzygy / Instant round — tags release/verified → release/verified2

- **Instant moves, default ON** — **Measured Elo (sanity)**: +27.0
  [+2.7, +51.3] @400g vs previous main, 0 crashes. Correctness: mate-in-1
  200/200, single-legal 200/200, mate-threat 8/8, verified-mate PV-follow.
  Clock-saved measurement: not run (stopped by user order).
- **Syzygy 3-5 man probing, path empty by default** — **Correctness**:
  python-chess cross-check 0 mismatches; perfect-defender conversions
  50/50 in branch tests. Sanity with the dormant path: -9.6 [-33.0, +13.9]
  @400g (CI includes 0; no Elo claim). TB-on game suite generated but
  0 games played (stopped by user order).
- **Polyglot book (Cerebellum Light 3Merge only), default ON** —
  **Partial/Correctness**: Polyglot keys match python-chess exactly
  (0/10,000 mismatches); sample audit 100% of book moves within 40cp.
  Sanity match frozen at 100/400 games, -27.9 [-79.1, +23.4] — inconclusive,
  no Elo claim. The ECO/PGN-built book was cancelled by user decision and
  was never merged (archived as `archive/book-builder`).

## Audit / M1-M4 rounds — tags gm_baseline → gm_m1..gm_m4

Since the original single-file engine (`gm_baseline`):

- Correctness fixes (phantom castling, FEN validation, EP hashing,
  qsearch halfmove/promotions, perft at depth <= 0, mate at the
  halfmove-100 boundary, ponder, Hash clamp, immediate-stop race, …)
  and the verbatim split of `gm.cpp` into `src/*.h` unity headers.
  **Correctness** evidence (perft canonical values, regression suites).
- **SEE default ON** — **Measured Elo**: +45.4 [+28.0, +62.8] @808g
  (stopped per time-box; SPRT formally undecided).
- **EvalEndgame default ON** — **Correctness** only, no Elo claim.
- **EvalPositional default OFF** — **Measured**: -8.7 @400g audit;
  Texel-tuned variant -45.0 @202g stopped-early (fail-to-prove), not adopted.
- **CounterMove / IIR / TimeMgmt default OFF** — **Unmeasured** choices
  (their matches were cancelled by time-box override, 0 games).
- **Overall vs pristine baseline: +34.0 [+10.3, +57.7] Elo @400g**
  (fresh verifier, clean clone). This is the audit round's gain, not
  the later feature round's.
- Feature bundle (continuation history, history pruning, improving,
  singular extensions, qsearch TT, SEE-prune, king safety) — **Rejected**:
  -98.1 [-126.6, -69.5] @360g, SPRT ACCEPT H0. Code reverted from `main`,
  preserved on `ready/*` and `archive/*` tags only. TT aging, Texel
  apply/data/train, and CM/IIR retune spins likewise archived, not shipped.
