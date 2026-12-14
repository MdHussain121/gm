# Contributing to GM

Thanks for your interest. GM is a C++17 chess engine at the repo root.

## Before you start

- Report bugs and request features with the issue templates. For a
  suspected vulnerability, follow `SECURITY.md` instead of opening a
  public issue.
- Keep changes focused: one concern per pull request, with tests where
  the change is testable.

## Engine (C++17)

Prerequisites: GCC or Clang with C++17 (MinGW-w64 g++, GCC, or Clang —
MSVC is not supported; the code uses `__builtin_ctzll`/`__builtin_popcountll`)
and Python 3 for the test harness. `python-chess` is optional for the core
gate (`pip install -r requirements.txt`).

```bash
make                 # build (portable -O2) -> ./gm
make bench           # ./gm bench 12
make test            # behaviour gate: perft + mates suites
make test-quick      # full --quick smoke suite
```

Or with CMake (Ninja + g++/clang++):

```bash
cmake -S . -B build -G Ninja -DCMAKE_CXX_COMPILER=g++ -DCMAKE_BUILD_TYPE=Release
cmake --build build
ctest --test-dir build
```

### Rules that will save you a review round

- **Unity build**: `src/*.h` contain definitions and are included exactly
  once, in order, from `gm.cpp`. Do not include them standalone or from
  multiple translation units. White-box tests `#include "../gm.cpp"` and
  depend on this layout.
- **Bench signature**: `bench 12` must print
  `bench-signature d14080e2358fd631` (5,302,475 nodes) unless your change
  intentionally alters search/eval behaviour. If it changes, say so in the
  PR, explain why, and update the documented reference.
- **Warnings**: the build must stay clean under `-Wall -Wextra -Wpedantic`.
- **Style**: `.clang-format` is guidance for new code only — do not
  reformat the whole tree (the split of `gm.cpp` was verbatim by design).
- Never commit binaries, `book.bin`, tablebase files, test outputs or
  secrets; `.gitignore` covers these paths.

Run the full suite before opening a PR that touches search, evaluation,
movegen, FEN/UCI parsing or the book/tablebase probes:

```bash
python tests/run_tests.py            # full suite (several minutes)
python tests/probes/probe_step0_options.py   # Step-0 UCI options probe
```

## Licensing note

This project is licensed under the Apache License 2.0 (see `LICENSE`).
By opening a pull request you agree that your contribution is licensed
under those terms (Apache-2.0 §5), unless your PR conspicuously states
otherwise. Vendored Fathom code (`src/fathom/`) keeps its MIT licence —
do not modify its licence headers.

## Commit style

Short imperative subject lines with an optional scope prefix, e.g.
`fix(search): keep TT entry on failed resize`. Explain *why* in the body
when the reason is not obvious from the diff.
