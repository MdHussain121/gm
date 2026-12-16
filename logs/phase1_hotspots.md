# Phase 1 (Speed Track) — Search / Eval / Movegen Hotspots

Branch: `speed/search-hotspots` (worktree: `.worktrees/speed-hotspots`)

## 1. Profiling & Code Inspection Findings
- **Compiler baseline**: `baseline.exe` (353,576 B) matches `mingw32-make release` (`g++ 16.2.0 -O3 -march=native`), whereas default `mingw32-make` (`-O3` portable) is ~5.8% slower due to software `__popcountdi2` calls in `evaluate()`.
- **Out-of-line lambdas (`nm --size-sort`)**:
  - `genStagedMoves` failed to inline `emitCap` and `emitQuiet` lambdas, causing an out-of-line call per generated move.
  - `search()`'s `tryMove` lambda was 7,792 bytes out-of-line, holding the quiet beta-cutoff history gravity loop inline inside it.
- **Eager quiet move generation**: `search()` called `genStagedMoves<false, 0>()` before Stage 1 (captures), generating all quiet moves and running castling `attacked()` checks even when Stage 1 caused a beta cutoff.
- **Unnecessary `popcnt` & loops in `evaluate()`**: Boolean cardinality checks (`<= 1`, `== 0`, `== 1`, `>= 2`, `> 1`) and same-colour bishop loop used `popcnt` / bit-iteration instead of `x & (x - 1)` and square-colour bitmasks (`0x55AA55AA55AA55AAULL`).
- **`seeMove` & `attackersOfSq`**: Unconditionally computed `bishopAtt` and `rookAtt` on every swap iteration even when a pawn or knight recaptured or no aligned sliders existed.
- **`qsearch` TT probe**: `qsearch()` and `qsearchUnstaged()` did not prefetch `&tt[q.key & ttMask]` after `makeMoveLegal(q, m)`, and `tt.empty()` reloaded vector begin/end pointers.

## 2. Optimizations Implemented (Exact Tree Preserved)
1. **`src/eval.h`**:
   - Replaced `popcnt` boolean checks (`<= 1`, `== 0`, `== 1`, `>= 2`, `> 1`) with `x & (x - 1)` / `!x` bit-twiddling.
   - Replaced the same-colour bishop `while (bbAll)` loop with bitmask checks (`0x55AA55AA55AA55AAULL` / `0xAA55AA55AA55AA55ULL`).
   - Hoisted `mobMask = ~(p.occ[c] | enemyPawnAtt[c])` out of the piece loop; gated KPK `popcnt(p.all) == 3` behind single-pawn check.
2. **`src/search.h`**:
   - Added `__attribute__((always_inline))` to `genStagedPiece`, `emitCap`, and `emitQuiet`.
   - Split quiet generation into `genQuietMoves()` called lazily after Stage 1 (captures/promotions) fails to beta-cut off.
   - Cached `ttPtr = tt.data()` in `ttResize()` and added `__builtin_prefetch(&ttPtr[q.key & ttMask])` in `qsearch()` and `qsearchUnstaged()`.
   - Checked `PAWN` and `KNIGHT` before sliding `bishopAtt`/`rookAtt` (guarded by `pseudoBishopAtt`/`pseudoRookAtt`) in `seeMove()` and `attackersOfSq()`.
   - Removed redundant `mvSee` initialization/swapping in Stage 1, guarded repetition loop with `p.half >= 4`, and extracted cold `recordQuietCutoff()` (`noinline`).
3. **`src/position.h`**:
   - Added `__builtin_expect` hints on rare flags (`EPF`, `CASF`, `DPF`, `promo`) in `makeMoveLegal()`.

### Rejected Experiments (Measured Slower)
- **Inline SWAR `popcnt` (`src/types.h`)**: `+6.41%` ms (`-6.02%` nps) vs `baseline.exe` (instruction-cache bloat in `evaluate()`). Reverted.
- **Unrolling 4 piece-type loops in `evaluate()`**: `+5.09%` ms (duplicated `GM_EVAL2` blocks bloated L1i). Reverted.
- **Static `PlyBuf[MAXPLY + 2]` move arrays in BSS**: `+25.42%` ms (`-20.27%` nps) due to 8 KB/ply BSS stride and L1d set conflicts vs stack. Reverted.

## 3. Verification
- `gm_release.exe perft 5`: `4865609` (`0.01s`, `373.8 Mnps`).
- `python tests/run_tests.py --suites perft,mates`: **72/72 PASS** (62 perft, 8 mates, 1 build, 1 skipped `divide-regression`).
- `bench 12`: `nodes = 4721320`, `bench-signature = 0d2e6df00b24528a` (identical to `baseline.exe`).

## 4. Benchmark (`gm_release.exe` vs `baseline.exe`, 7 interleaved pinned runs, affinity mask `0x4`)
| Build | Median Time | Min–Max (ms) | StdDev (ms) | Median NPS | Min–Max NPS | StdDev NPS |
|---|---:|---|---:|---:|---|---:|
| `baseline.exe` | 1,314 ms | 1,255–1,435 | 71.5 | 3,593,089 | 3,290,118–3,762,007 | 185,967 |
| `gm_release.exe` | 1,308 ms | 1,294–1,485 | 64.3 | 3,609,571 | 3,179,340–3,648,624 | 158,322 |
| **Delta** | **-0.46%** | | | **+0.46%** | | |
