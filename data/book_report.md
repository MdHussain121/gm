# GM — opening book (data/book_report.md)

The book binary is **not in this repository**: at 177,973,984 bytes it
exceeds the ~50 MB limit for committed files. This file is the record
needed to regenerate it byte-identically. The engine ships no book and
searches normally when the file is absent (`BookFile` default
`book.bin`, resolved relative to the engine's working directory).

## Identity

- Book: **Cerebellum Light 3Merge** (`Cerebellum3Merge.bin`)
- Entries: 11,123,374 over 10,981,751 unique Polyglot keys
- `book.bin` SHA256: `5b2f1794c20f095e23364a966f682b1c235afd46ec1f1acbc6e4bf72f1f92bfe`
  (also in `data/book.sha256`)
- Source archive: `Cerebellum_Light_3Merge_200916.7z`, 77,814,139 bytes,
  SHA256 `ee59412308aa98d6f5487b3cb1fcb5325842f63c239223d8e3a98834d81addff`

## Regenerate

```sh
curl -L -o Cerebellum_Light_3Merge_200916.7z \
  https://zipproth.de/Brainfish/Cerebellum_Light_3Merge_200916.7z
# verify the archive SHA256 above, then extract with 7-Zip:
7z x Cerebellum_Light_3Merge_200916.7z
# copy Cerebellum3Merge.bin to ./book.bin (engine cwd), or set the
# UCI option BookFile to its absolute path. Verify:
sha256sum book.bin   # must equal data/book.sha256
```

On Windows PowerShell use `curl.exe -L -o ... <url>` and
`Get-FileHash book.bin -Algorithm SHA256`.

## Builder/verifier tooling (kept in-tree)

`tools/merge_cerebellum.py` — audit tooling used for this book:
`--help` lists subcommands (`parse`, `audit`, `coverage`, `validate`;
`--help` alone is the dry mode). Note: the ECO/PGN book builder that
existed on the archived `book-builder` branch was stopped by user
decision (Cerebellum only) and is not in this tree; see `archive/book-builder`
tag and CHANGELOG.md.

Sample audit of this file (600 positions, Stockfish depth 18):
93.0% of book moves within 10cp of best, 100% within 40cp, worst +37cp.
Coverage is informational only — gaps were deliberately not filled.
