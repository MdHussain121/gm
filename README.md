# GM

GM is a small chess program I wrote as a side project. It plays chess
against you, or against other programs, and it thinks a few moves ahead
before choosing each move. I built it to learn how chess programs work,
so the code is kept in one place and easy to read: `gm.cpp` pulls in the
engine code from `src/` in order, and that is most of the program.

## Download and run

The [Releases](https://github.com/MdHussain121/gm/releases) page has a
ready-made file for each system:

- `gm-linux-x86_64` — for 64-bit Linux
- `gm-macos-arm64` — for Macs with Apple silicon
- `gm-windows-x86_64.exe` — for 64-bit Windows

On Linux and macOS, rename the downloaded file to `gm` and make it
runnable once:

```bash
chmod +x gm
```

On Windows there is nothing extra to do; the file already ends in
`.exe`.

### Play a game in the terminal

```bash
./gm play
```

On Windows, run `gm.exe play` instead.

You play White. Each turn the program prints the board and waits for
your move. Type a move and press Enter, for example `e2e4` (a pawn
promotion looks like `e7e8q`). Type `quit` and press Enter to stop.

Two optional arguments: how long it may think per move, in
milliseconds, and which colour you play. For example, to play Black
against a GM that thinks about two seconds per move:

```bash
./gm play 2000 black
```

### Use it in a chess app

Most chess apps (Arena, Cute Chess, and similar) can load an engine
file. When the app asks you to pick an engine — it may call this a
"UCI engine" — pick the `gm` file you downloaded.

The same file also works for a Lichess bot account through the
lichess-bot tool: point its engine setting at the `gm` file.

Chess apps show a long list of settings the engine accepts. You do
not need to touch them; the defaults already play sensibly.

### Optional extras

- **Opening book.** If a file named `book.bin` sits next to `gm`,
  GM plays common opening moves from it when it can. Without the
  file it simply thinks from the first move. See
  `data/book_report.md` for where the book used in testing came from
  and how to check a book file you already have.
- **Endgame files.** If you have Syzygy endgame files on disk, point
  the `SyzygyPath` setting at their folder (in your chess app's
  engine settings) and GM will use them in simple endgames. This is
  optional; without them GM plays endgames by thinking alone.
  `tools/get_tablebases.sh` (or `.ps1` on Windows) downloads such a
  set.

Neither extra is required, and neither file is included in this
repository.

## Build it yourself

You need a C++ compiler: GCC or Clang (C++17). On Windows, use
MinGW-w64's `g++`; the Visual Studio compiler (MSVC) will not work.

```bash
make
```

This builds `gm` in the folder you are in (`gm.exe` on Windows).

`make NATIVE=1` builds a version tuned for your own computer's
processor. Only use that on the machine you built it on; the files
from the Releases page are the ones to share.

CMake works too, if you prefer it:

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build
```

## Check that it works

```bash
make test
```

This runs the built-in checks: move counting from known positions,
and finding forced mates. On Windows use `mingw32-make` in place of
`make`, with `PY=python` added if `python3` is not found.

## Version comparison

| Version | Playing strength | How it's different |
| --- | --- | --- |
| `v1.0.0` | Baseline | Initial public release: single-threaded search, staged move ordering, incremental eval, optional Polyglot book and Syzygy probing |
| `v1.1.0` | Stronger (+65 Elo vs `v1.0.0`) | Added singular extensions, cut-node IIR, razoring, king safety, dynamic passed pawns, search/eval/movegen hotspot speedups, `x86-64-v3` build option, and lower-latency UCI handling (zero-alloc parsing, CV ponder wakeup, 64 KB stdout buffer) |
| `v1.2.0` | Strongest (`GMBot 1.2`) | Added Lazy SMP multithreading (`Threads` 1–16 with lockless XOR TT), improved time management (`TimeMgmt`, `TimeShare`, `IterGuard`, `PhaseTime`), TT-adjusted static eval, improved history/countermove/move ordering, stronger passed-pawn evaluation, `Pos` struct packing, deferred check detection, weighted/auto-ply book mode, Syzygy probe fix with 5-man auto-load, and `v3`/`native` build targets |

## What's in this repository

- `gm.cpp`, `src/` — the engine itself
- `tests/` — the checks, plus tools for playing games between two
  copies of the engine
- `scripts/` — helpers for running those games
- `tools/`, `data/` — helpers for the optional book and endgame
  files described above
- `.github/workflows/` — the automated checks and release builds

## Licence

GM is released under the GPL-3.0 licence; see `LICENSE`. The
endgame probing uses the Fathom library in `src/fathom/`, which is
MIT-licensed and keeps its own `LICENSE` file there. The book and
endgame files mentioned above are not part of this repository and
come under their own terms — `data/book_report.md` and
`THIRD_PARTY.md` give the details.
