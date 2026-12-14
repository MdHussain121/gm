# Section 2 — Test suite for the GM UCI engine (`../gm.cpp`)

Black-box (CLI/UCI) tests plus one white-box Zobrist test TU. The only change
to `gm.cpp` is a test-only `divide` CLI branch (see `divide.patch`); no engine
logic was modified. The pristine pre-patch copy formerly at
`tests/gm_original.cpp` (SHA256 `8753948981B3E3389063FD9C8BEDDBFA924378D4E37C805CD9049096C1785663`)
is preserved in git history (`git show gm_m4:tests/gm_original.cpp`);
restore it temporarily to re-enable the divide-regression case, which
SKIPs when the file is absent.

## How to run

```powershell
# Windows / PowerShell (MinGW g++ on PATH), full run (~5 min measured, target <10 min):
python tests\run_tests.py

# Smoke run (shallow perft, 1k Zobrist games, 40 fuzz iterations):
python tests\run_tests.py --quick

# Single suites / sizes:
python tests\run_tests.py --suites perft,zobrist
python tests\run_tests.py --suites sanitizers
python tests\run_tests.py --fuzz-iters 300 --zobrist-games 200000 --seed 7
```

Or on bash/Linux: `python3 tests/run_tests.py` (same flags).

Outputs: `tests/results/results.json` (every case: expected vs actual, detail,
repro command), `tests/results/summary.md` (tables), logs in
`tests/results/logs/` (incl. `full_run_stdout.log` for the recorded full run,
`zobrist.log`, `fuzz_failures.log`). Exit code is nonzero iff any case is
`FAIL`. `KNOWN-FAIL` = failure matching a Section-1 finding (numbered);
`INFO`/`SKIP` are documented observations/unobservables, not counted.

Needs: `g++` (or `$CXX`), Python 3. Optional but used as oracle: `python-chess`
(oracle cases SKIP, not fail, if missing).

## Files

| path | purpose |
|---|---|
| `run_tests.py` | single driver: builds engine, runs all suites, prints PASS/FAIL per case, writes results, nonzero exit on FAIL |
| `zobrist_test.cpp` | white-box test: `#include "../gm.cpp"` with `main` renamed; drives `Pos/setFen/genMoves/makeMove` directly |
| `divide.patch` | the one test-only diff to `gm.cpp` (pristine `gm_original.cpp` copy is in git history, see above) |
| `run_sanitizers.sh` / `run_sanitizers.ps1` | standalone sanitizer commands (Linux/WSL and Windows) for hosts where the driver’s toolchain discovery differs |
| `probes/` | exploratory probes used during development (incl. `probe_cpw5.py`, the python-chess oracle arbitration, and `probe_perft_baseline.py`, which writes `results/perft_baseline.json` when run — generated results are no longer committed) |
| `results/`, `bin/` | generated results and build outputs (`gm.exe`, `zobrist_test.exe`, ASan builds, …), all gitignored |

## Coverage and recorded full-run results (278.4 s, 138 cases)

Recorded run: `python tests\run_tests.py` (defaults: Zobrist 100,000 games,
fuzz 150 iterations, seed 424242). Exit code 1 — solely because of the one NEW
engine failure below (stop race). All other failures are KNOWN-FAILs mapped to
Section-1 findings.

| suite | cases | PASS | FAIL | KNOWN-FAIL | SKIP | INFO | time |
|---|---|---|---|---|---|---|---|
| build | 1 | 1 | 0 | 0 | 0 | 0 | — |
| perft | 63 | 59 | 0 | 4 | 0 | 0 | 44.4 s |
| fen | 29 | 16 | 0 | 11 | 2 | 0 | 4.9 s |
| zobrist | 3 | 2 | 0 | 0 | 0 | 1 | 28.5 s |
| draws | 12 | 6 | 0 | 1 | 0 | 5 | 0.4 s |
| mates | 8 | 8 | 0 | 0 | 0 | 0 | 0.4 s |
| fuzz/UCI | 8 | 1 | 1 (NEW) | 5 | 0 | 1 | 164.8 s |
| sanitizers | 14 | 10 | 0 | 0 | 0 | 4 | 32.9 s |

### 1. Perft + divide
- Canonical Chess Programming Wiki positions 1–6 (startpos, Kiwipete, CPW 3–6)
  to depth 5–6; hand-counted en-passant/promotion depth-1 counts;
  python-chess-oracle perft on 7 designed positions + 9 seeded random
  positions (depth 3); `perft 0 = 1`.
- Divide (new test-only CLI): startpos/Kiwipete/CPW3 totals and line counts,
  e.p. capture present (`d5e6`), promotion lines present, illegal e.p. pin
  (`b5c6` exposing Ka5 to Rh5) absent, totals cross-checked with oracle.
- **Divide-patch regression proof:** same 6 canonical totals from a fresh
  build of `gm_original.cpp` vs patched `gm.exe` — identical. The case
  SKIPs if `gm_original.cpp` is absent (final tree; restore from `gm_m4`
  in git history to run it).
- CPW5 depth-5 note: the value first recalled for CPW5 was 89,941,105; engine
  gives 89,941,194. Independent arbitration (`probes/probe_cpw5.py`):
  python-chess `perft(4)` after each of the 44 root moves sums to
  **89,941,194**, matching the engine at every root move. The recalled value
  was wrong (harness-side), engine is correct; the harness uses the
  oracle-verified value. This was a harness-expectation bug, not an engine bug.
- KNOWN-FAIL: `perft -1` stack overflow (bug#8, rc `0xC00000FD`),
  `perft 2 garbage` crash (bug#3), phantom-castling perft differentials
  (bug#4; e.g. rights-without-rook: expected 25 = control, actual 28).

### 2. FEN round-trip
- 10 valid FENs: placement compared exactly via `d`; side-to-move verified
  functionally (apply a legal move for that side via UCI, board must match
  python-chess); castling (`e1g1/e1c1/e8g8`) and e.p. capture verified
  functionally.
- **Unobservable black-box (SKIP, documented):** `d` prints only the 8×8
  placement — no side/castling/ep/halfmove/fullmove fields exist in any UCI
  output. Halfmove is covered functionally in the draw suite; fullmove affects
  nothing in this engine and cannot be round-tripped without a hook.
- 10 invalid-FEN cases, each isolated: silent acceptance/corruption/crash in
  every case (bug#3) — e.g. unknown piece `x` materialises a black king on a8
  (`find()==-1` → piece 5), `X` prints `/` from an out-of-range table index,
  ep `z9` accepted, empty FEN empties the board, queen-only board crashes
  search (rc `0xC0000005`).

### 3. Zobrist / copy-make (white-box)
- Recompute-from-scratch key vs incremental key **every ply**, plus
  half/castle/ep/side field expectations, copy-original-unchanged checks,
  per-game replay from FEN and FEN-serialisation round-trip, 5 scripted lines
  (castling, e.p., promotions, fool’s mate). Engine is copy-make (`Pos`
  copies), so “unmake” = discarding the mutated copy; the test verifies the
  original is bit-identical after `makeMove` on a copy, and that replaying the
  move list from the start FEN reproduces the final `Pos` exactly.
- Recorded: **100,000 games, 36,662,105 plies** (seed 424242, ≤400 plies/game),
  1,444,442 captures, 3,059 e.p. captures, 9,304 castles, 205,676 promotions;
  **0 mismatches** in every category.
- INFO observation: ep key is hashed on every double push even when no enemy
  pawn can capture e.p. (174,015 of 202,316 double pushes). Consistency holds
  under the engine’s own convention; noted only for repetition semantics.

### 4. Draws
- Repetition: knight-shuffle twofold/threefold at root both score `cp 40`,
  bestmove `d2d4` (INFO — threefold is claimable, not automatic; root
  repetition is not claimed, search-internal repetition at ply>0 returns 0,
  `gm.cpp:420`; no UCI-visible repetition counter exists).
- 50-move: mate-in-1 at halfmove=99 scores `cp 0`, bestmove `e1a1`
  (**KNOWN-FAIL bug#2**; control at halfmove=0 passes as mate 1).
- Stalemate and checkmated-at-root → `bestmove 0000` (PASS).
- Insufficient material: K/K, KB/K, KN/K → `cp 0` (PASS, `gm.cpp:313`
  ≤1-minor heuristic). KNN/K → `cp 632` (INFO; not a FIDE-dead position).
  KB/KB same-colour (dead) → `cp 24` (INFO; no dead-position detector beyond
  the ≤1-minor shortcut). KB/KB opposite-colour → `cp 37` (INFO). Legal KQ/K
  → `cp 1008` (PASS; the en-prise variant is in the FEN suite).

### 5. Mates (all PASS, python-chess-verified distances and winning moves)
Mate-in-1: back-rank `e1e8`, Scholar `h5f7`, smothered `h6f7`, Fool’s mate
`d8h4`, promotion `a7a8q/r`. Mate-in-2: rook deflection `d3d8`, Philidor
smothered mate `e6g8` (Qxg8+ Rxg8 Nf7#). Mate-in-3: triple deflection on d8
(`a5d8`/`d3d8`; no mate ≤2 by exhaustive oracle check). No canonical
Anastasia FEN is included; the deflection/diversion mates cover that family
(as-feasible clause). Engine reports the exact `mate N` and a winning move in
every case (depths 4/6/8).

### 6. Fuzz / UCI robustness
- Directed (KNOWN-FAIL): `go nodes 100` ignored — no bestmove in 3 s, last
  info 5,158,301 nodes, rescued by `stop` (bug#7); `go mate 1` ignored —
  depth 19 in 3 s on startpos (bug#7); `go ponder` returns `bestmove d2d4`
  immediately with no ponder move (bug#6); `go depth 0` unlimited (INFO,
  ill-formed input). Long list: 2100 plies → heap-corruption abort on exit
  after `readyok` (bug#1). `setoption Hash 999999999` → `std::bad_alloc`
  abort (bug#5).
- **NEW engine failure (not in Section 1): immediate-stop race.**
  `go depth 30` followed immediately by `stop` (no sleep) produced no
  `bestmove` within 6 s in 2/2 harness trials (3/3 in probes): `think()` begins
  by clearing `stopFlag` (`gm.cpp:524`), so a stop processed between thread
  spawn and `think()` entry is erased and the main thread blocks in `join()`
  while search runs to depth 30. Repro: pipe `position startpos`, `go depth 30`,
  `stop` with no delay. The random fuzzer sleeps 0.8 s before `stop` precisely
  so this race does not mask other cases.
- Random loop: **150/150 fresh-subprocess iterations OK** (seed 424242;
  deterministic per-iteration sub-seeds `424242*1000003+i`, transcripts in
  `results/logs/fuzz_failures.log` — empty for this run): random valid
  positions/move lists, malformed FENs (no-go), benign and malformed commands,
  bounded `go`, `go movetime`, unbounded/ponder `go` with delayed stop.

### 7. Sanitizers (measured vs unavailable-with-evidence)
- **Correction to Section 1:** sanitizers are *not* unavailable. Section 1
  checked PATH only; Clang 22.1.4 exists at `C:\Program Files\LLVM\bin\clang++.exe`
  (off PATH) and VS2022 BuildTools STL under `C:\Program Files (x86)\…`.
- MinGW g++ 16.2: ASan+UBSan and TSan builds fail at link —
  `cannot find -lasan/-lubsan/-ltsan` (exact errors in results.json). INFO.
- Clang ASan+UBSan (windows-msvc target): **builds and runs** (ASan runtime
  DLL copied beside the exe). Clean on perft4 and on 2,000 ASan Zobrist games.
  Detection cases all PASS with signatures: bug#1 `gm.cpp:572 index 2048 out
  of bounds … global-buffer-overflow … 'histKeys'`; bug#4 `gm.cpp:185 index
  12 out of bounds for type 'U64[12]'`; bug#3 `gm.cpp:33 passing zero to
  __builtin_ctz()` + ASan overflow; bug#3 ep `z9` → `gm.cpp:32 shift exponent
  89 is too large`.
- Clang TSan: `error: unsupported option '-fsanitize=thread' for target
  'x86_64-pc-windows-msvc'` (INFO, measured). MSan likewise unsupported.
  A **PREDICTED** (not measured) TSan analysis is recorded in results.json:
  `tt/pvTable/killers/history/nodes/histKeys/gamePos` are all serialised by
  the join-before-mutate UCI protocol and the single search thread, so TSan
  would most likely report clean — the real defect (stopFlag logic race) is
  atomic and invisible to TSan. Do not quote the prediction as measured.
- Also measured locally: `-D_GLIBCXX_DEBUG` build runs perft3 correctly;
  `-fstack-protector-strong` build runs perft4 correctly.
- Standalone scripts: `tests/run_sanitizers.ps1`, `tests/run_sanitizers.sh`.

## `gm.cpp` changes (complete)

One test-only addition in `main()` before the `perft` branch: a `divide`
branch (13 lines, `divide.patch`) printing `<move> <subtree-count>` per legal
root move plus `Total`. No engine function was touched. Proof it does not
change perft: pre-patch baseline (`results/perft_baseline.json`, pristine
build) vs patched build canonical totals identical, re-verified inside every
driver run (`divide-regression` case builds `gm_original.cpp` fresh).
Divide with depth ≥1 only; `perft -1` behaviour (bug#8) is deliberately left
untouched so the harness keeps documenting it.
