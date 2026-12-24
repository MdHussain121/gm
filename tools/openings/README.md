# Opening suites (match harness)

## suite_v1.pgn — sanctioned match opening suite (2026-12-16)

- **File**: `suite_v1.pgn` — 48 openings, 6–12 plies each (mean 9.4).
- **SHA256**: `bff42164cf01b3aac2f5770a532307c92c8773e5cc37bdc02c3e9fcf6cd487e9`
  (registered in `test_registry.json` → `opening_suite`; `run_test.sh` refuses to
  run if the file hash drifts from the registry).
- **Generator**: `build_suite_v1.py` (deterministic; re-run to reproduce byte-identical output).
- **Consumer**: `run_test.sh` → fastchess `-openings file=... format=pgn order=sequential`.
  fastchess swaps colours on odd game ids, and `run_test.sh` plays 2 games per
  round (`-games 2`), so **every opening is played with both colours** (paired).

### Provenance / rules

- Base set (24): hand-written openings imported from `tests/match.py:BOOK`
  (italian, ruy-lopez, sicilian-najd/classical, french, caro-kann, scotch,
  petrov, philidor, vienna, four-knights, kings-indian, qgd, gruenfeld,
  benoni-modern, london, catalan, english, scandinavian, alekhine, pirc,
  dutch-len, kiattack, bp-carocann).
- Additions (24): well-known standard ECO lines hand-authored in
  `build_suite_v1.py` (nimzo-indian, queens-indian, slav, exchange-qgd,
  tarrasch, semi-slav, reti, nimzo-larsen, bird, benko, budapest, modern,
  alekhine-four-pawns, two-knights, sicilian-dragon, sicilian-rossolimo,
  french-exchange, caro-exchange, ki-classical, ragozin, qga, ruy-exchange,
  kings-gambit, grunfeld-exchange).
- Every line is validated move-by-move with python-chess (legality + game not
  over) before writing.
- **NOT** derived from the engine's own `book.bin`; not mined from engine
  self-play; fixed file (no randomization at match time — `order=sequential`).
- First-move balance: 1.e4 ×24, 1.d4 ×20, 1.c4 ×1, flank ×3 (Reti/Larsen/Bird).

### Superseded suites

None yet. Any future suite is a new versioned file (`suite_v2.pgn`, new sha256)
registered in `test_registry.json`; old registry entries keep pointing at the
suite hash they were run with.
