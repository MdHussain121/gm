# Licence and third-party credits

## GM engine — GPL-3.0

The GM engine code in this repository is licensed under the GNU General
Public License version 3 (see `LICENSE`). Vendored third-party code below
keeps its own licence.

## Fathom (vendored in `src/fathom/`) — MIT

Syzygy tablebase probing uses the vendored Fathom library:

- Copyright (c) 2013-2018 Ronald de Man
- Copyright (c) 2015 basil00
- Copyright (c) 2016-2025 by Jon Dart

Full MIT licence text: `src/fathom/LICENSE` (kept with the vendored code).

## Syzygy tablebase data (not in this repository)

The 3-5 man Syzygy files (~984 MB, 290 files) are downloadable data, not
source. Download/verify them with `tools/get_tablebases.ps1` /
`tools/get_tablebases.sh` (file list and sizes: `tools/tb_manifest.tsv`);
they are gitignored (`/tools/tb-data/`). The set used during development
was downloaded from the Lichess tablebase mirror
(`tablebase.lichess.ovh/tables/standard/{3-4-5-wdl,3-4-5-dtz}`) and
SHA-verified. Credit the Syzygy tablebase generators (Ronald de Man /
the Fathom project) for the data format and generation.

## Opening book data (not in this repository)

The book used in testing was **Cerebellum Light 3Merge** by the
Brainfish/Cerebellum author (https://zipproth.de/Brainfish/). The
downloaded archive contains the author's licence text (RTF); use the
file under that licence. The book binary (177,973,984 bytes) is *not*
kept in this repository — see `data/book_report.md` for the source URL,
SHA256 checksum, and regeneration steps.

Note on Lichess data: Lichess elite/standard PGN databases are CC0, but
no Lichess games were merged into the shipped Cerebellum book (the
ECO/PGN merge was cancelled by decision; see CHANGELOG.md). If you build
a book from Lichess PGNs yourself, credit Lichess (CC0) accordingly.

## Stockfish (not vendored)

Stockfish is referenced only as an external opponent/audit binary by
user-supplied path in match scripts and probes. No Stockfish source is
vendored in the final tree (an old GPL snapshot under tests/probes was
moved to the out-of-tree archive during consolidation).
