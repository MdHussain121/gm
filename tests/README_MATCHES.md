# Section 6 — Strength measurement & tuning (GM engine, `../gm.cpp`)

Runner: `tests/match.py` (python-chess referee). Binaries for matches are built
`-O3 -march=native -std=c++17` (Section 5 measured `-march=native` fastest,
signature-identical). cutechess-cli / fastchess were **not found** (PATH,
`C:\Program Files`, `C:\Program Files (x86)`, user profile depth-3) at Section 6
time, so the equivalent commands below are documented but the executed evidence
is from `match.py`. Stockfish: `Stockfish 19` at
`<path-to-stockfish>` (supply via the `STOCKFISH` environment variable or an explicit path)
(verified: `uci` reply `id name Stockfish 19`, `UCI_Elo` spin 1320–3190,
`Skill Level` spin 0–20; info scores are side-to-move-relative, probed on
KQ-vs-K with both sides to move).
**UCI_Elo caveat (measured, and source-verified in the shipped `src.7z`,
extracted to `tests/probes/sf_src/`):** `UCI_Elo` alone does nothing —
SF-full vs SF(`UCI_Elo=1320` only) drew 8/10 (`sf_elo_check`). The gate is
`UCI_LimitStrength=true` (`search.cpp: Skill(options["Skill Level"],
options["UCI_LimitStrength"] ? int(options["UCI_Elo"]) : 0)`); without it
Elo pilots vs 1500/2000/2500 all scored 0W/1D/9L for GM (full-strength SF).
With the gate, UCI_Elo maps to a fractional skill level via the cubic in
`search.h` (`Skill 0..19 covers CCRL Blitz Elo 1320..3190`, anchored to Stash):
level = clamp(((37.2473e−40.8525)e+22.2943)e−0.311438, 0, 19), e=(elo−1320)/1870.
Inverted: Skill 0≈1320, 5≈2197, 10≈2786, 15≈3057 (Skill 20 = full, above the fit).
All gauntlet levels below therefore set **both** `UCI_LimitStrength=true`
and `UCI_Elo=<level>`; Skill-Level pilots (0/5/10) are supplementary points.

## match.py

```text
python tests/match.py --a <engineA.exe> [--a-opt "Name=value,..."] [--a-name X]
                      --b <engineB.exe> [--b-opt "Name=value,..."] [--b-name Y]
                      --games N --movetime MS --seed S [--sprt elo0,elo1 | off]
                      [--fixed-n] [--max-plies 300] [--no-resign] --out <dir>
```

- Engines opened once, reused; `position fen <board.fen()>` + `go movetime MS`
  every move (never `go nodes`/`go mate`/`go ponder`; never `stop` — wait for
  `bestmove` with timeout = movetime+5 s, then kill+restart on timeout).
- Book: 24 built-in openings (6–12 plies) in `match.py:BOOK`, seeded shuffle,
  each opening played as a colour-swapped pair.
- Referee (python-chess, after every ply): mate > stalemate >
  insufficient-material > threefold claim > 50-move (halfmove≥100) >
  resignation (mover's last info ≤ −1200 cp or negative mate, 3 consecutive
  moves by that engine, ply≥40; `--no-resign` to disable) > ply cap (draw).
- Crash/timeout/illegal bestmove = loss for the mover, engine restarted,
  counted in `summary.json:engine_*.crashes`, loud `*** CRASH ***` log line.
- Elo: `Elo = 400·log10(p/(1−p))`, `p = mean(win=1/draw=0.5/loss=0)`.
  SE by delta method: `s²` = sample variance of scores, `SE_p=√(s²/n)`,
  `SE_Elo = SE_p · 400/(ln10·p(1−p))`, 95% CI = Elo ± 1.96·SE_Elo
  (p clipped to [0.5/n, 1−0.5/n] only if p∈{0,1}).
- SPRT (Wald, score-based): `LLR += x·log(p1/p0)+(1−x)·log((1−p1)/(1−p0))`,
  `pk = 1/(1+10^(−elok/400))`, α=β=0.05 → bounds ±log(19)=±2.9444;
  judged after each pair. `--fixed-n` disables early stop.
- Outputs per match dir: `summary.json`, `games.jsonl`, `games.pgn`.

## Reproduce the executed matches

```powershell
# B1: SEE (candidate A) vs no-SEE, eval pack ON in both, -DGM_SEE=0 for B
g++ -O3 -march=native -std=c++17 -o tests\bin\gm6_default.exe gm.cpp
g++ -O3 -march=native -std=c++17 -DGM_SEE=0 -o tests\bin\gm6_seeoff.exe gm.cpp
python tests\match.py --a tests\bin\gm6_default.exe --a-name GM_SEEon_EVALon --b tests\bin\gm6_seeoff.exe --b-name GM_SEEoff_EVALon --games 400 --movetime 40 --seed 6 --sprt 0,5 --out tests\results\matches\b1_see

# B2: eval pack (candidate A) vs no-eval-pack, SEE ON in both, -DGM_EVAL2=0 for B
g++ -O3 -march=native -std=c++17 -DGM_EVAL2=0 -o tests\bin\gm6_evaloff.exe gm.cpp
python tests\match.py --a tests\bin\gm6_default.exe --a-name GM_EVALon_SEEon --b tests\bin\gm6_evaloff.exe --b-name GM_EVALoff_SEEon --games 400 --movetime 40 --seed 6 --sprt 0,5 --out tests\results\matches\b2_eval

# Gauntlet (per level; levels/results in the Section-6 report)
python tests\match.py --a tests\bin\gm6_default.exe --a-name GM --b "<path-to-stockfish>" --b-name SF_Elo<LO> --b-opt "UCI_LimitStrength=true,UCI_Elo=<LO>" --games 30 --movetime 50 --seed 21 --sprt off --out tests\results\matches\gauntlet_<LO>
```

## Equivalent cutechess-cli / fastchess commands (documented, not run — tools absent)

```bash
SF="${STOCKFISH:-stockfish}"
# cutechess-cli: GM vs Stockfish UCI_Elo 2000, 40 games, 50ms/move equivalent via movetime TC is not
# native to cutechess; closest is a short clock. Epd book = our 24 openings exported as EPD would be needed.
cutechess-cli -engine cmd=tests/bin/gm6_default.exe name=GM proto=uci -engine cmd="$SF" name=SF2000 proto=uci option.UCI_LimitStrength=true option.UCI_Elo=2000 -each tc=0.05/1 -games 40 -rounds 20 -repeat -sprt elo0=0 elo1=5 alpha=0.05 beta=0.05 -pgnout tests/results/matches/cute_gauntlet.pgn
# fastchess:
fastchess -engine cmd=tests/bin/gm6_default.exe name=GM proto=uci -engine cmd="$SF" name=SF2000 proto=uci option.UCI_LimitStrength=true option.UCI_Elo=2000 -each tc=0.05/1 -games 40 -rounds 20 -repeat -sprt elo0=0 elo1=5 alpha=0.05 beta=0.05 -pgnout tests/results/matches/fast_gauntlet.pgn
# Self-play A/B equivalents (SEE on/off):
cutechess-cli -engine cmd=tests/bin/gm6_default.exe name=SEEon proto=uci -engine cmd=tests/bin/gm6_seeoff.exe name=SEEoff proto=uci -each tc=0.04/1 -games 400 -rounds 200 -repeat -sprt elo0=0 elo1=5 alpha=0.05 beta=0.05 -pgnout tests/results/matches/cute_b1.pgn
fastchess -engine cmd=tests/bin/gm6_default.exe name=SEEon proto=uci -engine cmd=tests/bin/gm6_seeoff.exe name=SEEoff proto=uci -each tc=0.04/1 -games 400 -rounds 200 -repeat -sprt elo0=0 elo1=5 alpha=0.05 beta=0.05 -pgnout tests/results/matches/fast_b1.pgn
```
Note: cutechess/fastchess `-each tc=0.04/1` is a 40 ms/move clock, not identical
to `go movetime 40` (GM internally uses movetime−10 ms); for exact movetime
replication use the `match.py` commands above.

## Runtime UCI options added (Section 6, item 4)

Globals in `gm.cpp` (defaults = former literals; bench signature at defaults
unchanged, see report): AspirationDelta=20 [1,500], RfpMargin=85 [0,500],
NullRBase=3 [0,10], NullRDepthDiv=4 [1,10], NullEvalDiv=200 [10,1000],
FutilityBase=100 [0,500], FutilitySlope=110 [0,500], LmpBase=3 [0,20],
DeltaMargin=200 [0,1000], Tempo=10 [0,100], ThreatScale=100 (%) [0,300]
(multiplies GM_EVAL2 pawn-threat mg/eg penalties; 100 = identity).
`setoption` parser now collects tokens up to `value` (multi-word names) and
clamps every spin to its advertised range (this also clamps Hash to [1,4096],
fixing the Section-1 bug#5 abort for out-of-range values at default play).
SEE/EVAL2/CM/IIR remain compile-time (`-DGM_*`); no plumbing refactor done.

Proofs: `tests/probes/probe_s6_options.py` (fresh process per setting):
startpos depth-10 default 51,356 nodes vs RfpMargin=200 97,783 nodes (+90%).

## Tuning plan

### Search constants (SPSA; all exposed above except where noted)
| param | current | plausible range | SPSA step (initial) |
|---|---|---|---|
| AspirationDelta | 20 | 10–50 | ±8 |
| RfpMargin (per depth) | 85 | 50–150 | ±15 |
| NullRBase | 3 | 2–4 | ±1 (Bernoulli ±1) |
| NullRDepthDiv | 4 | 3–6 | ±1 |
| NullEvalDiv | 200 | 100–300 | ±50 |
| FutilityBase | 100 | 50–200 | ±25 |
| FutilitySlope | 110 | 50–200 | ±25 |
| LmpBase | 3 | 2–6 | ±1 |
| DeltaMargin | 200 | 100–400 | ±50 |
| Tempo | 10 | 0–25 | ±5 |
| ThreatScale | 100% | 50–150% | ±25% |

Method: simultaneous perturbation (SPSA): per iteration draw Δ∈{±1}^11,
play θ+cΔ vs θ−cΔ, gradient estimate ĝ=(L(θ+cΔ)−L(θ−cΔ))/(2cΔ) on mean score,
update θ←θ−a·ĝ with decaying a,c (start a such that one iteration moves a
typical param by ~its step). Acceptance of the *tuned endpoint* vs baseline:
SPRT [0,5] with `match.py` (reuse). Games needed to *resolve* 5 Elo head-to-head
at the measured rate (formulas in match.py header): SE_Elo≈694·√(s²/n); with
s²≈0.16 (draw-heavy self-play) SE_Elo≈278/√n → ±5 Elo 95% CI needs n≈12,000
games, and SPRT[0,5] ASN when the true gain is exactly 5 Elo is ~25,000 games —
so SPSA iterations use noisy 2×150–300-game evaluations and rely on averaging
over iterations, with a final SPRT confirmation match, not on per-iteration
significance.

Measured rate at 40 ms (B1/B2 `summary.json:games_per_hour`, under parallel
contention): B1 908/hr, B2 855/hr ⇒ ~880 games/hr per match process.
Score variance in B1/B2 was s²≈0.12 (draw-heavy: ~50% draws), so
SE_Elo ≈ 694·√(0.12/n) ≈ 240/√n: ±5 Elo (95% CI) needs n≈9,000 games;
SPRT[0,5] ASN at a true 5-Elo gain is roughly 15,000–25,000 games.
One SPSA run estimate: 60 iterations × 2×200 games = 24,000 games
≈ 27 wall-hours single-process (iterations are sequential; parallel cores
help only via independent restarts or a parallelised match runner, neither
of which shortens a single SPSA chain). A shorter coarse run (30 iterations
× 2×150) = 9,000 games ≈ 10 h gives a rough direction only.

### Eval weights (Texel / gradient)
Section-4 pack current values (mg/eg): pawn-threat by piece
N 14/12, B 14/12, R 22/18, Q 35/28 (×ThreatScale); knight outpost by relRank
3..6: 12/22/32/42 mg, 6/11/16/21 eg; connected pawn by relRank 2..6:
2/4/7/11/15 mg, 2/5/9/13/17 eg; rook-on-7th 20+8·(enemy pawns on rank) mg /
12+6·cnt eg; opposite-bishop drawish factor ×3/5; KPK corner=0 / in-front ×3/10.
Pre-existing terms also tunable later: mobility tables, passed-pawn
mg/eg by rank, doubled −6/−12, isolated −10/−14, open/semi-open rook file
25/10 & 10/5, bishop pair 28/50, king-shelter 8·(own pawns adjacent).
Plausible ranges: scale each mg/eg weight by 0–200% in 10–25% steps (monotonic
tables constrained non-decreasing where they are rank-indexed).

Texel dataset: self-play (current best binary, movetime ≥100 ms to reduce
label noise vs search depth) positions sampled every ply after ply 10 with
game outcome (1/0.5/0 from White) as target; fit weights by minimising
∑(σ(score/λ)−outcome)², λ≈150–250 cp tuned on a validation split.
Volume: ~30 weights ⇒ ≥300k–1M positions ⇒ ~4,000–12,000 games at ~80 sampled
positions/game ⇒ at 100 ms TC (≈350 games/hr by scaling the measured
880/hr at 40 ms) ≈ 11–34 h single-process; dataset generation parallelises
perfectly across processes (independent games) ⇒ ≈2–4 h with 8 workers on a
16-core host. Then confirm with SPRT[0,5] `match.py` A/B (tuned vs baseline),
never ship on Texel loss alone.

### PeSTO tables (later phase)
768 MG + 768 EG PSQT values: only after search SPSA + Texel terms converge;
would need a PSQT-capable Texel tuner and the same SPRT gate per stage.
Not attempted in Section 6.

## Recorded Section-6 results (see per-match summary.json/games.pgn/logs)

Gauntlet (GM default, movetime 50 ms, `UCI_LimitStrength=true`):
2100: 25-3-2 (+352±171), 2300: 20-6-4 (+207±127), 2500: 16-6-8 (+95±116),
2700: 8-9-13 (−58±107) — 30 games each, 0 crashes. Grid fit GM Elo ≈2569,
inverse-variance mean 2571±62 (95%), bracketing interpolation 2623.
Skill pilots (10 games each): Skill0 10-0-0, Skill5 7-2-1 (+241±235 vs
nominal 2197), Skill10 0-3-7 (−301±204 vs nominal 2786) — consistent ≈2450–2600.
Nominal = SF UCI_Elo CCRL-Blitz anchor; at 50 ms movetime the effective scale
may shift, treat as ±~100.

A/B self-play (movetime 40 ms, seed 6, SPRT[0,5], cap 400):
- B1 SEE on vs off (eval ON both): 105-212-83, Elo +19.1, SE 11.9,
  95% CI [−4.2, +42.5], SPRT LLR +0.28 — **undecided at cap**.
- B2 EVAL2 on vs off (SEE ON both): 101-188-111, Elo −8.7, SE 12.7,
  95% CI [−33.5, +16.1], SPRT LLR −0.19 — **undecided at cap**.
- B3 CM on vs off (200 games, 40 ms, seed 8): 50-91-59, Elo −15.6, SE 18.2,
  95% CI [−51.3, +20.0], SPRT LLR −0.15 — undecided at cap (CM shipped OFF).
- B3 IIR on vs off (200 games, 40 ms, seed 8): 53-97-50, Elo +5.2, SE 17.7,
  95% CI [−29.4, +39.9], SPRT LLR +0.02 — undecided at cap (IIR shipped OFF).
0 crashes in all matches. Honest reading: neither SEE nor the eval pack (nor
CM/IIR) shows a resolvable Elo gain at 40 ms within these samples (effects,
if any, ≲20 Elo); do not claim any of them from these data — longer SPRT
matches would be needed.
