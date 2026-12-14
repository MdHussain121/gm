# Security policy

## Supported versions

Only the `main` branch (pre-release) is supported. Tagged releases, once
created, will be listed here.

## Reporting a vulnerability

Please report suspected vulnerabilities privately — do **not** open a
public issue for security bugs, and never paste credentials, tokens or
private paths into an issue, PR or commit.

- Preferred: GitHub private vulnerability reporting (the repository's
  **Security** tab → *Report a vulnerability*), once enabled by the
  maintainers.
- Include: affected component (engine core, UCI parser, book/tablebase
  probing, match tooling), reproduction steps, impact, and whether any
  secret or user data was exposed.

We will acknowledge reports and agree on an embargo and fix timeline with
the reporter before publishing details.

## Handling secrets (users)

- **Credentials and tokens**: supply any API token (e.g. a Lichess token
  for a bot harness) only via environment variables or a gitignored local
  secrets file — never as a literal in code, config or a commit. `.env*`
  files and `secrets.json` are gitignored for this reason. If a token is
  ever committed or shared, revoke it with the provider and issue a new
  one — removing it from git history afterwards does not un-leak it.
- **Engine data files**: `book.bin` and Syzygy tablebases are local data,
  gitignored on purpose. Keep them out of commits and images.

## Scope notes for reporters

- The engine is a local UCI process: it parses untrusted input (FENs,
  UCI commands, book/tablebase files) but runs with the permissions of
  the GUI/harness that launches it. Crashes and hangs from malformed
  input are in scope; "the engine searched badly" is not a vulnerability.
- The sheet-anchor for this project is correctness under adversarial
  input: see the fuzz and sanitizer suites in `tests/`.
