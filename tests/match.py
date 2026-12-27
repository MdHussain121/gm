#!/usr/bin/env python3
"""
Section 6 match runner for GM UCI engine (../gm.cpp) vs itself / Stockfish.

python-chess is the sole referee (legality, mate/stalemate, insufficient
material, threefold claim, 50-move, repetition). Engines are never trusted
to adjudicate. Known GM quirks handled: `go nodes`/`go mate` ignored ->
only `go movetime` is used; `go ponder` never sent; immediate `stop` race
-> we always wait for `bestmove` with a timeout and only kill/restart on
timeout (never stop-then-wait blindly); a fresh `position fen <board.fen()>`
is sent every move (no long cumulative lists).
BOOK-HARNESS: with --book-file, standard-start-rooted games instead send
`position startpos moves <opening+game history>` (GM's book probe only
fires on startpos-derived positions) and engines get BookFile/OwnBook=1
injected; without --book-file the legacy FEN form above is byte-identical.

Adjudication (checked after every ply, in this order):
  checkmate -> loss for side to move; stalemate -> draw;
  insufficient material -> draw; threefold repetition claimable -> draw;
  halfmove_clock >= 100 (50-move claimable, mate already ruled out) -> draw;
  resignation: mover's last info score <= -1200 cp (side-to-move relative,
  verified for both GM and Stockfish 19) or negative mate, for 3 consecutive
  moves by that same engine, and ply >= 40 -> mover resigns (loss).
  (--no-resign disables; then games are capped at --max-plies -> draw.)
  ply cap --max-plies (default 300) -> draw.
  CLOCK-HARNESS clock mode (--clock-base-ms/--clock, off by default):
  measured go->bestmove wall is charged to the mover's ledger; increment is
  credited only if the bestmove arrives before expiry; expiry before the
  bestmove -> flag loss, except a draw when the opponent certainly cannot
  mate (python-chess has_insufficient_material(opponent)).
Crash/timeout/illegal-bestmove: engine killed & restarted, game recorded as
loss for the crasher, crashes counted separately and logged loudly.

Statistics (computed in this script, after every pair):
  Score x: win=1, draw=0.5, loss=0 (from engine A's perspective).
  Elo estimate: Elo = 400*log10(p/(1-p)), p=mean(x).
  SE: s2 = sample variance of x; SE_p = sqrt(s2/n);
      dElo/dp = 400/(ln(10)*p*(1-p)); SE_Elo = SE_p*dElo/dp (delta method);
      95% CI = Elo +/- 1.96*SE_Elo. p clipped to [0.5/n, 1-0.5/n] for Elo
      only when p is 0 or 1 (CI still from the clipped p, flagged).
  SPRT (Wald, on game scores): H0: Elo<=elo0, H1: Elo>=elo1 (default 0,5),
    alpha=beta=0.05. p0=1/(1+10^(-elo0/400)), p1=1/(1+10^(-elo1/400)).
    LLR += x*log(p1/p0) + (1-x)*log((1-p1)/(1-p0)) per game.
    Accept H1 if LLR >= log((1-beta)/alpha); accept H0 if LLR <= log(beta/(1-alpha))
    (both = +/-log(19) = +/-2.9444 for alpha=beta=0.05). Evaluated after each
    pair (2 games, colours swapped on the same opening). --fixed-n disables
    early stopping (SPRT status still printed).

Usage:
  python tests/match.py --a tests/bin/gm6_default.exe --b tests/bin/gm6_seeoff.exe \
      --games 400 --movetime 30 --seed 6 --sprt 0,5 --out tests/results/matches/b1_see
  python tests/match.py --a tests/bin/gm6_default.exe \
      --b "C:/.../stockfish-windows-x86-64-universal.exe" --b-opt "UCI_Elo=2000,Skill Level=20" \
      --games 40 --movetime 50 --out tests/results/matches/gauntlet_2000
Engines are reused across games (compile/open once); `ucinewgame` is sent
between games when searching is idle, then a fresh position each move.
"""
import argparse, chess, json, math, os, queue, random, re, subprocess, sys, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

BOOK = [
    ("italian",       "e2e4 e7e5 g1f3 b8c6 f1c4 f8c5 c2c3 g8f6 d2d4".split()),
    ("ruy-lopez",     "e2e4 e7e5 g1f3 b8c6 f1b5 a7a6 b5a4 g8f6 e1g1 f8e7 f1e1 b7b5".split()),
    ("sicilian-najd", "e2e4 c7c5 g1f3 d7d6 d2d4 c5d4 f3d4 g8f6 b1c3 a7a6 c1e3".split()),
    ("sicilian-classical", "e2e4 c7c5 g1f3 b8c6 d2d4 c5d4 f3d4 g8f6 b1c3 e7e6".split()),
    ("french",        "e2e4 e7e6 d2d4 d7d5 b1c3 g8f6 e4e5 f6d7 g1f3 c7c5".split()),
    ("caro-kann",     "e2e4 c7c6 d2d4 d7d5 b1c3 d5e4 c3e4 c8f5 g1f3 e7e6".split()),
    ("scotch",        "e2e4 e7e5 g1f3 b8c6 d2d4 e5d4 f3d4 f8c5 d4f3 g8f6".split()),
    ("petrov",        "e2e4 e7e5 g1f3 g8f6 f3e5 d7d6 e5f3 f6e4 d2d3 e4f6".split()),
    ("philidor",      "e2e4 e7e5 g1f3 d7d6 d2d4 b8d7 f1c4 c7c6 e1g1 f8e7".split()),
    ("vienna",        "e2e4 e7e5 b1c3 g8f6 f2f4 d7d5 f4e5 f6e4 g1f3 f8c5".split()),
    ("four-knights",  "e2e4 e7e5 g1f3 b8c6 b1c3 g8f6 f1b5 f8b4 e1g1 e8g8".split()),
    ("kings-indian",  "d2d4 g8f6 c2c4 g7g6 b1c3 f8g7 e2e4 d7d6 g1f3 e8g8".split()),
    ("qgd",           "d2d4 d7d5 c2c4 e7e6 b1c3 g8f6 c1g5 f8e7 e2e3 e8g8".split()),
    ("gruenfeld",     "d2d4 g8f6 c2c4 g7g6 b1c3 d7d5 c4d5 f6d5 e2e4 d5c3".split()),
    ("benoni-modern", "d2d4 g8f6 c2c4 c7c5 d4d5 e7e6 b1c3 e6d5 c4d5 d7d6".split()),
    ("london",        "d2d4 d7d5 c1f4 g8f6 e2e3 e7e6 g1f3 f8e7 f1d3 c7c5".split()),
    ("catalan",       "d2d4 d7d5 c2c4 e7e6 g2g3 g8f6 f1g2 f8e7 g1f3 e8g8".split()),
    ("english",       "c2c4 e7e5 b1c3 b8c6 g2g3 g7g6 f1g2 f8g7 e2e3 d7d6".split()),
    ("scandinavian",  "e2e4 d7d5 e4d5 d8d5 b1c3 d5a5 d2d4 g8f6 g1f3 c7c6".split()),
    ("alekhine",      "e2e4 g8f6 e4e5 f6d5 d2d4 d7d6 g1f3 c8g4 f1e2 e7e6".split()),
    ("pirc",          "e2e4 d7d6 d2d4 g8f6 b1c3 g7g6 g1f3 f8g7 f1e2 e8g8".split()),
    ("dutch-len",     "d2d4 f7f5 g2g3 g8f6 f1g2 e7e6 c2c4 d7d5 g1f3 f8e7".split()),
    ("kiattack",      "e2e4 e7e5 g1f3 b8c6 f1e2 g8f6 d2d4 e5d4 e4e5 f6e4".split()),
    ("bp-carocann",   "e2e4 c7c6 d2d4 d7d5 e4e5 c8f5 g1f3 e7e6 f1e2 b8d7".split()),
]

# === BOOK-HARNESS begin (opt/book-harness; markers keep parallel clock-harness merge clean) ===
STARTPOS_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"

def build_position_command(fen, history_moves, opening_fen=None, book_mode=False):
    """UCI position command for one move (BOOK-HARNESS).

    Legacy (book_mode=False): exactly f"position fen {fen}", byte-identical
    to the pre-book-harness behaviour, so non-book movetime screens are
    unchanged.

    Book mode + standard-start-rooted game (opening_fen is None, or the
    exact STARTPOS_FEN): "position startpos moves <history_moves>", where
    history_moves is opening moves + game moves played so far. GM's book
    probe fires only for standard-start-derived positions (src/uci.h sets
    gameIsStandardStart for `position startpos` or a FEN byte-equal to
    START; src/book.h gates on it), and match.py's builtin BOOK openings
    are startpos move sequences, so tracking history makes the book fire.

    Book mode + non-start opening FEN: legacy FEN form. Verified on the
    frozen baseline (tests/probes/probe_book_harness.py cases b2/b3):
    `position fen <exact START> moves ...` probes, but
    `position fen <non-START> moves ...` does not -- so for non-start
    openings cumulative history would change engine-visible repetition
    history for zero book benefit. Keep FEN there.
    """
    if book_mode and (opening_fen is None or opening_fen == STARTPOS_FEN):
        if history_moves:
            return "position startpos moves " + " ".join(history_moves)
        return "position startpos"
    return f"position fen {fen}"

def resolve_book_file(path_str):
    """BOOK-HARNESS: anchor a --book-file path to an absolute path.

    Rule: expanduser, then resolve against the process cwd AT LAUNCH
    (Path.cwd() when match.py starts) -- never the engine's cwd or binary
    directory: the absolute BookFile sent via setoption makes loading
    independent of both (the engine default "book.bin" is cwd-relative
    and silently disables the book from any other cwd). GM's setoption
    parser takes a single value token, so whitespace anywhere in the
    resolved path is rejected loudly instead of silently truncating at
    the engine. Existence is checked by main() (fail fast), not here.
    """
    p = Path(path_str).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    p = p.resolve()
    if any(c.isspace() for c in str(p)):
        raise ValueError(f"--book-file path contains whitespace (GM setoption takes one token): {p}")
    return p

def apply_book_opts(opts, book_abs):
    """BOOK-HARNESS: BookFile/OwnBook=1 defaults under explicit per-engine opts.

    Explicit --a-opt/--b-opt entries win, so a book-off control arm is
    `--book-file <abs> --a-opt OwnBook=0,--b-opt OwnBook=0` (identical
    position strings and BookFile; only probing differs).
    """
    return {**{"BookFile": str(book_abs), "OwnBook": "1"}, **opts}
# === BOOK-HARNESS end ===

def parse_score(lines):
    last = None
    for l in lines:
        m = re.search(r"\bscore\s+(cp|mate)\s+(-?\d+)", l)
        if m: last = (m.group(1), int(m.group(2)))
    return last

# CLOCK-HARNESS begin -------------------------------------------------------
# Clock mode (h-time.md SCREEN REQUEST): per-side Fischer ledgers charged by
# MEASURED go->bestmove wall (Engine.move times from just before the `go`
# send, so driver latency is charged to the mover, not nominal movetime).
# Increment credited only when the bestmove arrives before expiry; flag
# adjudication is in play_game. The insufficient-mating-material exception
# delegates to python-chess (already the referee): has_insufficient_material
# is True only when that colour certainly cannot mate.
def parse_clock_shorthand(s):
    """'60+1' -> (60000, 1000): BASE+INC in seconds (floats allowed)."""
    parts = str(s).split("+")
    if len(parts) != 2:
        raise ValueError(f"clock shorthand {s!r}: want BASE+INC seconds, e.g. 60+1")
    try:
        base_s, inc_s = float(parts[0]), float(parts[1])
    except ValueError:
        raise ValueError(f"clock shorthand {s!r}: want BASE+INC seconds, e.g. 60+1") from None
    if base_s < 0 or inc_s < 0:
        raise ValueError(f"clock shorthand {s!r}: negative base/inc")
    return int(round(base_s * 1000)), int(round(inc_s * 1000))

class ClockLedger:
    """One side's remaining clock per colour; fresh instance per game."""
    def __init__(self, base_ms, inc_ms, movestogo=0):
        if base_ms is None or int(base_ms) < 0 or int(inc_ms) < 0 or int(movestogo) < 0:
            raise ValueError(f"bad clock spec base={base_ms!r} inc={inc_ms!r} movestogo={movestogo!r}")
        self.base_ms, self.inc_ms, self.movestogo = int(base_ms), int(inc_ms), int(movestogo)
        self.remaining = {chess.WHITE: float(base_ms), chess.BLACK: float(base_ms)}
    def clamped(self, side):
        return max(0, int(self.remaining[side]))
    def go_command(self, mover):
        cmd = (f"go wtime {self.clamped(chess.WHITE)} btime {self.clamped(chess.BLACK)} "
               f"winc {self.inc_ms} binc {self.inc_ms}")
        if self.movestogo > 0:
            cmd += f" movestogo {self.movestogo}"
        return cmd
    def settle(self, side, elapsed_ms):
        """Charge measured elapsed; credit increment iff timely. True iff flagged."""
        before = self.remaining[side]
        self.remaining[side] = before - float(elapsed_ms)
        if elapsed_ms >= before:
            return True
        self.remaining[side] += self.inc_ms
        return False

def opponent_cannot_mate(board, flagged_side):
    opp = chess.BLACK if flagged_side == chess.WHITE else chess.WHITE
    return board.has_insufficient_material(opp)

def clock_flag_stats(records):
    """Flag/illegal/no-move counts from per-game `reason` prefixes (summary.json).

    no_bestmove_games: crash_timeout:/crash: endings (no usable bestmove).
    no_legal_move_games: illegal_bestmove + no_bestmove (mover produced no
    legal move); flag_* are reported separately and never overlap these.
    """
    def n(prefixes):
        return sum(1 for r in records if (r.get("reason") or "").startswith(prefixes))
    flag_losses = n(("flag:",))
    flag_draws = n(("flag_insufficient_material_draw:",))
    illegal = n(("illegal_bestmove:",))
    no_bestmove = n(("crash_timeout:", "crash:"))
    flags = flag_losses + flag_draws
    return dict(flag_losses=flag_losses, flag_draws_insufficient_material=flag_draws,
                flag_games=flags, flag_rate=(flags / len(records) if records else 0.0),
                illegal_bestmove_games=illegal, no_bestmove_games=no_bestmove,
                no_legal_move_games=illegal + no_bestmove)
# CLOCK-HARNESS end ---------------------------------------------------------

class Engine:
    def __init__(self, exe, opts, label):
        self.exe, self.opts, self.label = exe, opts, label
        self.crashes = 0
        self.p = None; self.q = None
        self.start()
    def start(self):
        self.p = subprocess.Popen([self.exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, bufsize=1)
        self.q = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()
        ok, lines = self.handshake()
        if not ok:
            raise RuntimeError(f"{self.label}: handshake failed {lines}")
        self.id_lines = lines
        for ln in lines:
            if ln.startswith("id name"): self.label_id = ln
        for name, val in self.opts.items():
            self.send(f"setoption name {name} value {val}")
        self.send("isready")
        lines, ok = self.wait_for(lambda l: l == "readyok", 10)
        if not ok: raise RuntimeError(f"{self.label}: readyok after setoption failed")
    def _reader(self):
        try:
            for line in self.p.stdout: self.q.put(line.rstrip("\n"))
        except Exception: pass
        self.q.put(None)
    def poll(self): return self.p.poll()
    def send(self, s):
        if self.p.poll() is not None: raise BrokenPipeError(f"{self.label} dead rc={self.p.poll()} sending {s!r}")
        self.p.stdin.write(s + "\n"); self.p.stdin.flush()
    def wait_for(self, pred, timeout):
        lines = []; end = time.time() + timeout
        while time.time() < end:
            if self.p.poll() is not None and self.q.empty(): break
            try: line = self.q.get(timeout=0.15)
            except queue.Empty: continue
            if line is None: break
            lines.append(line)
            if pred(line): return lines, True
        return lines, False
    def handshake(self, timeout=10):
        self.send("uci")
        l1, ok1 = self.wait_for(lambda l: l == "uciok", timeout)
        self.send("isready")
        l2, ok2 = self.wait_for(lambda l: l == "readyok", timeout)
        return ok1 and ok2, l1 + l2
    def newgame(self):
        try:
            self.send("ucinewgame"); self.send("isready")
            self.wait_for(lambda l: l == "readyok", 10)
        except Exception as e:
            print(f"CRASH-RESTART {self.label}: ucinewgame failed: {e}", flush=True)
            self.restart()
    def restart(self):
        self.crashes += 1
        print(f"*** CRASH-RESTART {self.label}: killing pid, restarting ***", flush=True)
        try:
            if self.p.poll() is None: self.p.kill()
            self.p.wait(timeout=3)
        except Exception: pass
        self.start()
    def kill_engine(self):
        try:
            if self.p.poll() is None:
                self.send("quit"); self.p.wait(timeout=3)
        except Exception:
            try: self.p.kill()
            except Exception: pass
    def move(self, fen, movetime_ms, timeout_s, position_cmd=None, go_cmd=None):  # BOOK-HARNESS + CLOCK-HARNESS union
        """Send fresh position + go; wait (no stop) for bestmove.

        BOOK-HARNESS: position_cmd overrides the legacy fen position string.
        CLOCK-HARNESS: go_cmd overrides the movetime go; also returns measured
        go->bestmove wall ms (timed from just before the go send, driver
        latency included). With go_cmd=None the sent command is exactly as
        before: `go movetime <ms>`.
        """
        # BOOK-HARNESS begin
        self.send(position_cmd if position_cmd is not None else f"position fen {fen}")
        # BOOK-HARNESS end
        t0 = time.perf_counter()  # CLOCK-HARNESS
        self.send(go_cmd if go_cmd is not None else f"go movetime {movetime_ms}")  # CLOCK-HARNESS
        lines, ok = self.wait_for(lambda l: l.startswith("bestmove"), timeout_s)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0  # CLOCK-HARNESS
        bm = None
        for l in lines:
            if l.startswith("bestmove "): bm = l.split()[1]
        return bm, parse_score(lines), lines, ok, elapsed_ms  # CLOCK-HARNESS

def parse_opt_str(s):
    opts = {}
    if not s: return opts
    for part in s.split(","):
        part = part.strip()
        if not part: continue
        if "=" in part:
            k, v = part.split("=", 1); opts[k.strip()] = v.strip()
        else:
            opts[part] = "1"
    return opts

def SPRTState(elo0, elo1, alpha=0.05, beta=0.05, model="pentanomial"):
    p0 = 1/(1+10**(-elo0/400)); p1 = 1/(1+10**(-elo1/400))
    return dict(p0=p0, p1=p1, llr=0.0, model=model,
                upper=math.log((1-beta)/alpha), lower=math.log(beta/(1-alpha)))

def pentanomial_counts(pairs):
    """Bin colour-swapped pair totals (g1+g2 in {0,0.5,1,1.5,2}) into [LL,LD,DD/WL,WD,WW]."""
    c = [0, 0, 0, 0, 0]
    for g1, g2 in pairs:
        idx = int(round((float(g1) + float(g2)) * 2.0))
        if idx < 0 or idx > 4:
            raise ValueError(f"invalid pair score sum {g1 + g2!r} (expected in 0..2 step 0.5)")
        c[idx] += 1
    return c

def pentanomial_stats(pairs):
    """Paired-variance Elo/SE/CI from pentanomial buckets [LL,LD,DD/WL,WD,WW]."""
    counts = pentanomial_counts(pairs)
    n_pairs = sum(counts)
    n_games = 2 * n_pairs
    if n_pairs == 0:
        return dict(n_pairs=0, n_games=0, counts=counts, elo=0.0, se=0.0,
                    ci=(0.0, 0.0), p=0.5, var_pair=0.0, s2_pair=0.0)
    xs = [k / 4.0 for k in range(5)]  # per-game mean score of each bucket
    p = sum(counts[k] * xs[k] for k in range(5)) / n_pairs
    pcl = min(max(p, 0.5 / n_games), 1.0 - 0.5 / n_games)
    elo = 400.0 * math.log10(pcl / (1.0 - pcl))
    var_pair = sum(counts[k] * (xs[k] - p) ** 2 for k in range(5)) / n_pairs
    s2_pair = (var_pair * n_pairs / (n_pairs - 1)) if n_pairs > 1 else (p * (1.0 - p))
    s2_pair = max(s2_pair, 0.0)
    se_p = math.sqrt(s2_pair / n_pairs)
    d = 400.0 / (math.log(10.0) * pcl * (1.0 - pcl))
    se_elo = se_p * d
    return dict(n_pairs=n_pairs, n_games=n_games, counts=counts, elo=elo, se=se_elo,
                ci=(elo - 1.96 * se_elo, elo + 1.96 * se_elo), p=p,
                var_pair=var_pair, s2_pair=s2_pair)

def pentanomial_llr(counts, p0, p1):
    """Generalized pentanomial SPRT LLR (logistic Elo, paired variance).

    Uses the standard Fishtest/fastchess Brownian-motion approximation:
      LLR = N * ((mu - p0)^2 - (mu - p1)^2) / (2 * var_pair)
    where N is the number of pairs, mu is the empirical per-game mean score
    across pairs, and var_pair is the population variance of pair mean scores.
    Falls back to 0.0 when fewer than 2 pairs or zero variance has been seen
    with mu near the midpoint; returns a bounded sign-consistent step when all
    pairs are strictly identical and clearly separated from the midpoint.
    """
    n_pairs = sum(counts)
    if n_pairs < 2:
        return 0.0
    xs = [k / 4.0 for k in range(5)]
    mu = sum(counts[k] * xs[k] for k in range(5)) / n_pairs
    var_pair = sum(counts[k] * (xs[k] - mu) ** 2 for k in range(5)) / n_pairs
    if var_pair < 1e-9:
        mid = 0.5 * (p0 + p1)
        if abs(mu - mid) < 1e-12:
            return 0.0
        # Degenerate zero-variance case (e.g. every pair is WW or LL).
        var_pair = 1.0 / (4.0 * n_pairs)
    return n_pairs * ((mu - p0) ** 2 - (mu - p1) ** 2) / (2.0 * var_pair)

def validity_stats(records):
    """Explicit timeout/crash counts and validity flag for summary.json."""
    timeout_games = sum(1 for r in records if (r.get("reason") or "").startswith("crash_timeout:"))
    crash_games = sum(1 for r in records if (r.get("reason") or "").startswith(("crash:", "illegal_bestmove:")))
    valid = (timeout_games == 0 and crash_games == 0)
    return dict(valid=valid, timeout_games=timeout_games, crash_games=crash_games)

def stats(scores):
    n = len(scores)
    if n == 0: return dict(n=0, elo=0.0, se=0.0, ci=(0.0,0.0), p=0.5)
    p = sum(scores)/n
    pcl = min(max(p, 0.5/n), 1-0.5/n) if n else 0.5
    elo = 400*math.log10(pcl/(1-pcl))
    if n > 1:
        s2 = (sum(x*x for x in scores) - n*p*p)/(n-1)
        s2 = max(s2, 0.0)
    else:
        s2 = p*(1-p)
    se_p = math.sqrt(s2/n) if n else 0.0
    # delta method at the (possibly clipped) p used for Elo
    d = 400/(math.log(10)*pcl*(1-pcl))
    se_elo = se_p*d
    return dict(n=n, elo=elo, se=se_elo, ci=(elo-1.96*se_elo, elo+1.96*se_elo), p=p, s2=s2)

def play_game(engA, engB, board, movetime_ms, max_plies, resign, out_record, book_mode=False, opening_fen=None, opening_moves=None, clock_spec=None):  # BOOK-HARNESS + CLOCK-HARNESS union
    """engA is engine A spec (scores from A perspective). Returns (score_for_A, result_str, crashes_delta)."""
    engines = {chess.WHITE: None, chess.BLACK: None}
    # caller sets colour assignment via board.turn mapping passed in out_record
    white_eng, black_eng = out_record["white_engine"], out_record["black_engine"]
    eng_of = {chess.WHITE: white_eng, chess.BLACK: black_eng}
    name_of = {chess.WHITE: out_record["white_name"], chess.BLACK: out_record["black_name"]}
    timeout_s = max(5.0, movetime_ms/1000.0 + 5.0)
    ledger = ClockLedger(**clock_spec) if clock_spec else None  # CLOCK-HARNESS: fresh ledger per game
    resign_streak = {chess.WHITE: 0, chess.BLACK: 0}
    moves_uci = []
    # BOOK-HARNESS begin: cumulative history for startpos-rooted games
    # (opening moves seeded here, game moves appended after each push).
    history_moves = list(opening_moves or []) if (opening_fen is None or opening_fen == STARTPOS_FEN) else []
    # BOOK-HARNESS end
    result_str = None; reason = None
    while True:
        # terminal checks before asking for a move
        if board.is_checkmate():
            loser = board.turn  # side to move is mated
            result_str = "0-1" if loser == chess.WHITE else "1-0"; reason = "checkmate"; break
        if board.is_stalemate():
            result_str = "1/2-1/2"; reason = "stalemate"; break
        if board.is_insufficient_material():
            result_str = "1/2-1/2"; reason = "insufficient_material"; break
        if board.can_claim_threefold_repetition():
            result_str = "1/2-1/2"; reason = "threefold_repetition"; break
        if board.halfmove_clock >= 100:
            result_str = "1/2-1/2"; reason = "fifty_move"; break
        if board.ply() >= max_plies:
            result_str = "1/2-1/2"; reason = "ply_cap"; break
        side = board.turn; eng = eng_of[side]
        # CLOCK-HARNESS begin: clock go string; wait bound is remaining+5 s
        # grace (mirrors the movetime +5 s), so a flagging engine's late
        # bestmove is received and adjudicated, not killed as a timeout.
        if ledger is not None:
            go_cmd = ledger.go_command(side)
            move_timeout = max(5.0, ledger.remaining[side] / 1000.0 + 5.0)
        else:
            go_cmd = None; move_timeout = timeout_s
        # CLOCK-HARNESS end
        try:
            # BOOK-HARNESS begin
            pos_cmd = build_position_command(board.fen(), history_moves, opening_fen=opening_fen, book_mode=book_mode)
            # BOOK-HARNESS end
            bm, sc, lines, ok, elapsed_ms = eng.move(board.fen(), movetime_ms, move_timeout, position_cmd=pos_cmd, go_cmd=go_cmd)  # BOOK+CLOCK-HARNESS union
        except Exception as e:
            print(f"*** CRASH {eng.label} exception {e} at ply {board.ply()} ***", flush=True)
            eng.restart()
            # loss for crasher: if crasher is white, black wins
            result_str = "0-1" if side == chess.WHITE else "1-0"
            reason = f"crash:{eng.label}"; out_record["crash"] = eng.label; break
        if not ok or bm is None or bm == "0000" or eng.poll() is not None:
            print(f"*** CRASH/TIMEOUT {eng.label} ok={ok} bm={bm} rc={eng.poll()} ply={board.ply()} lines_tail={lines[-3:]} ***", flush=True)
            eng.restart()
            result_str = "0-1" if side == chess.WHITE else "1-0"
            reason = f"crash_timeout:{eng.label}"; out_record["crash"] = eng.label; break
        # CLOCK-HARNESS begin: charge measured wall BEFORE legality -- a
        # bestmove arriving after expiry does not complete the move. A
        # crash/no-bestmove above still takes precedence (counted as such).
        if ledger is not None:
            flagged = ledger.settle(side, elapsed_ms)
            out_record.setdefault("clock_history", []).append(dict(
                side="white" if side == chess.WHITE else "black", go=go_cmd,
                elapsed_ms=round(elapsed_ms, 3), remaining_after_ms=ledger.clamped(side)))
            if flagged:
                out_record["flagged"] = name_of[side]
                if opponent_cannot_mate(board, side):
                    result_str = "1/2-1/2"; reason = f"flag_insufficient_material_draw:{name_of[side]}"
                else:
                    result_str = "0-1" if side == chess.WHITE else "1-0"; reason = f"flag:{name_of[side]}"
                print(f"*** FLAG {eng.label} ({name_of[side]}) elapsed={elapsed_ms:.1f}ms reason={reason} ***", flush=True)
                break
        # CLOCK-HARNESS end
        mv = None
        try: mv = chess.Move.from_uci(bm)
        except Exception: mv = None
        if mv is None or mv not in board.legal_moves:
            print(f"*** ILLEGAL {eng.label} bestmove={bm} fen={board.fen()} ***", flush=True)
            eng.restart()
            result_str = "0-1" if side == chess.WHITE else "1-0"
            reason = f"illegal_bestmove:{eng.label}:{bm}"; out_record["crash"] = eng.label; break
        board.push(mv); moves_uci.append(bm)
        # BOOK-HARNESS begin
        history_moves.append(bm)
        # BOOK-HARNESS end
        # resignation bookkeeping (score is side-to-move-relative for mover)
        if resign and board.ply() >= 40 and sc is not None:
            losing = (sc[0] == "cp" and sc[1] <= -1200) or (sc[0] == "mate" and sc[1] < 0)
            if losing:
                resign_streak[side] += 1
                if resign_streak[side] >= 3:
                    result_str = "0-1" if side == chess.WHITE else "1-0"
                    reason = f"resignation:{name_of[side]}({sc[0]} {sc[1]} x3)"; break
            else:
                resign_streak[side] = 0
    out_record["moves"] = moves_uci
    out_record["result"] = result_str; out_record["reason"] = reason
    out_record["plies"] = board.ply()
    # CLOCK-HARNESS: final clamped ledgers + spec (clock mode only)
    if ledger is not None:
        out_record["clock_final_ms"] = dict(white=ledger.clamped(chess.WHITE), black=ledger.clamped(chess.BLACK))
        out_record["clock_spec"] = dict(base_ms=ledger.base_ms, inc_ms=ledger.inc_ms, movestogo=ledger.movestogo)
    # score for A
    if result_str == "1/2-1/2": score = 0.5
    elif result_str == "1-0": score = 1.0 if white_eng is engA else 0.0
    else: score = 0.0 if white_eng is engA else 1.0
    return score

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", required=True, help="engine A binary (scores reported from A perspective)")
    ap.add_argument("--b", required=True, help="engine B binary")
    ap.add_argument("--a-opt", default="", help="e.g. 'Hash=128,RfpMargin=85'")
    ap.add_argument("--b-opt", default="", help="e.g. 'UCI_Elo=2000,Skill Level=20'")
    # BOOK-HARNESS begin
    ap.add_argument("--book-file", default="", help="BOOK-HARNESS: Polyglot book path (relative anchored at launch cwd -> absolute). Enables startpos-moves positions + BookFile/OwnBook=1 injection. Default off: legacy position-fen behaviour unchanged.")
    # BOOK-HARNESS end
    ap.add_argument("--a-name", default="A"); ap.add_argument("--b-name", default="B")
    ap.add_argument("--games", type=int, default=100, help="max games (pairs of 2; rounded down to even)")
    ap.add_argument("--movetime", type=int, default=30)
    # CLOCK-HARNESS begin: clock-mode CLI (movetime remains the default)
    ap.add_argument("--clock-base-ms", type=int, default=None, help="clock base ms per side (e.g. 60000 for 60+1); enables clock mode")
    ap.add_argument("--clock-inc-ms", type=int, default=0, help="Fischer increment ms credited per timely completed move (clock mode)")
    ap.add_argument("--clock-movestogo", type=int, default=0, help="if >0 sent verbatim as movestogo on every go (clock mode); 0 = omit token")
    ap.add_argument("--clock", default=None, help="shorthand BASE+INC in seconds, e.g. 60+1 / 300+3; sets --clock-base-ms/--clock-inc-ms")
    # CLOCK-HARNESS end
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--sprt", default="0,5", help="elo0,elo1 ; empty/'off' disables early stop")
    ap.add_argument("--sprt-model", choices=["pentanomial", "bernoulli"], default="pentanomial",
                    help="SPRT model: pentanomial (paired, default) or legacy bernoulli (per-game)")
    ap.add_argument("--fail-on-timeout", action="store_true",
                    help="exit nonzero if any engine timeout (crash_timeout) occurs")
    ap.add_argument("--fixed-n", action="store_true", help="disable SPRT early stopping")
    ap.add_argument("--max-plies", type=int, default=300)
    ap.add_argument("--no-resign", action="store_true")
    ap.add_argument("--out", required=True, help="results dir (created)")
    ap.add_argument("--book-offset", type=int, default=0)
    args = ap.parse_args()

    # CLOCK-HARNESS begin: resolve --clock shorthand and validate clock CLI
    if args.clock is not None:
        if args.clock_base_ms is not None:
            ap.error("--clock and --clock-base-ms are mutually exclusive")
        try:
            args.clock_base_ms, args.clock_inc_ms = parse_clock_shorthand(args.clock)
        except ValueError as e:
            ap.error(str(e))
    if args.clock_base_ms is not None and args.clock_base_ms < 0:
        ap.error("--clock-base-ms must be >= 0")
    if args.clock_inc_ms < 0:
        ap.error("--clock-inc-ms must be >= 0")
    if args.clock_movestogo < 0:
        ap.error("--clock-movestogo must be >= 0")
    if args.clock_base_ms is None and args.clock_inc_ms != 0:
        ap.error("--clock-inc-ms requires --clock-base-ms (or use --clock)")
    clock_spec = dict(base_ms=args.clock_base_ms, inc_ms=args.clock_inc_ms,
                      movestogo=args.clock_movestogo) if args.clock_base_ms is not None else None
    # CLOCK-HARNESS end

    # validate book legality
    for name, seq in BOOK:
        b = chess.Board()
        for u in seq:
            assert chess.Move.from_uci(u) in b.legal_moves, f"book {name} illegal {u}"
            b.push_uci(u)
    print(f"book ok: {len(BOOK)} openings", flush=True)

    outdir = Path(args.out); outdir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)
    order = list(range(len(BOOK))); rng.shuffle(order)
    # deterministic seeded opening sequence, cycling the shuffled book
    def opening_for_pair(pair_idx):
        return BOOK[order[(pair_idx + args.book_offset) % len(order)]]

    optsA, optsB = parse_opt_str(args.a_opt), parse_opt_str(args.b_opt)
    # BOOK-HARNESS begin
    book_mode = bool(args.book_file)
    args.book_file_abs = None
    if book_mode:
        try:
            _bf = resolve_book_file(args.book_file)
        except ValueError as e:
            ap.error(str(e))
        if not _bf.is_file():
            ap.error(f"--book-file not found (anchored absolute): {_bf}")
        args.book_file_abs = str(_bf)
        optsA, optsB = apply_book_opts(optsA, _bf), apply_book_opts(optsB, _bf)
        print(f"BOOK-HARNESS book mode ON BookFile={_bf} (startpos-moves positions; explicit --a-opt/--b-opt incl. OwnBook=0 win)", flush=True)
    # BOOK-HARNESS end
    print(f"A={args.a} opts={optsA}\nB={args.b} opts={optsB}", flush=True)
    engA = Engine(args.a, optsA, args.a_name)
    engB = Engine(args.b, optsB, args.b_name)
    print(f"A id: {getattr(engA,'label_id','?')}\nB id: {getattr(engB,'label_id','?')}", flush=True)

    sprt_on = args.sprt and args.sprt.lower() not in ("off","none","")
    if sprt_on:
        e0, e1 = [float(x) for x in args.sprt.split(",")]
        st = SPRTState(e0, e1, model=args.sprt_model)
    else:
        st = None
    resign = not args.no_resign
    scores = []; pairs = []; records = []
    max_games = args.games - (args.games % 2)
    t_start = time.time(); verdict = "undecided (cap reached)"
    npairs = max_games // 2
    try:
        for pair in range(npairs):
            opname, opseq = opening_for_pair(pair)
            pair_scores = []
            for game_in_pair in range(2):
                a_is_white = (game_in_pair == 0)
                board = chess.Board()
                for u in opseq: board.push_uci(u)
                rec = dict(pair=pair, game=pair*2+game_in_pair, opening=opname,
                           opening_moves=opseq,
                           white_engine=engA if a_is_white else engB,
                           black_engine=engB if a_is_white else engA,
                           white_name=args.a_name if a_is_white else args.b_name,
                           black_name=args.b_name if a_is_white else args.a_name,
                           a_is_white=a_is_white)
                # serialisable copies (engine objects not json-able): keep refs in rec for play, strip later
                # BOOK-HARNESS begin: builtin openings are startpos-rooted (opening_fen=None)
                score = play_game(engA, engB, board, args.movetime, args.max_plies, resign, rec,
                                  book_mode=book_mode, opening_moves=opseq, clock_spec=clock_spec)  # BOOK+CLOCK-HARNESS union
                # BOOK-HARNESS end
                pair_scores.append(score); scores.append(score)
                rec_ser = {k: v for k, v in rec.items() if k not in ("white_engine","black_engine")}
                rec_ser["score_for_A"] = score
                rec_ser["movetime_ms"] = args.movetime
                records.append(rec_ser)
                wdl = (sum(1 for s in scores if s==1), sum(1 for s in scores if s==0.5), sum(1 for s in scores if s==0))
                s = stats(scores)
                print(f"game {len(scores)}/{max_games} pair={pair} opening={opname} Awhite={a_is_white} result={rec['result']} ({rec['reason']}) plies={rec['plies']} W/D/L(A)={wdl} Elo={s['elo']:.1f}±{1.96*s['se']:.1f} crashes A={engA.crashes} B={engB.crashes} elapsed={time.time()-t_start:.0f}s", flush=True)
                crash_note = f" CRASH={rec.get('crash')}" if rec.get("crash") else ""
                if crash_note: print(crash_note, flush=True)
            pairs.append((pair_scores[0], pair_scores[1]))
            # newgame between pairs (idle engines only)
            engA.newgame(); engB.newgame()
            if st is not None:
                ps = pentanomial_stats(pairs)
                if st["model"] == "pentanomial":
                    st["llr"] = pentanomial_llr(ps["counts"], st["p0"], st["p1"])
                    s_disp = ps
                else:
                    for x in pair_scores:
                        st["llr"] += x*math.log(st["p1"]/st["p0"]) + (1-x)*math.log((1-st["p1"])/(1-st["p0"]))
                    s_disp = stats(scores)
                status = "continue"
                if st["llr"] >= st["upper"]: status = "ACCEPT H1 (Elo>=elo1)"
                elif st["llr"] <= st["lower"]: status = "ACCEPT H0 (Elo<=elo0)"
                print(f"  SPRT({st['model']}) after pair {pair}: n={len(scores)} Ptnml={ps['counts']} LLR={st['llr']:.3f} bounds=[{st['lower']:.3f},{st['upper']:.3f}] -> {status} Elo={s_disp['elo']:.1f} 95%CI=[{s_disp['ci'][0]:.1f},{s_disp['ci'][1]:.1f}]", flush=True)
                if not args.fixed_n and status.startswith("ACCEPT"):
                    verdict = status; break
            # save incrementally
            save_results(outdir, args, records, scores, pairs, st, engA, engB, time.time()-t_start, verdict if st is None or args.fixed_n else ("undecided (running)" if pair < npairs-1 else verdict))
    finally:
        wall = time.time()-t_start
        save_results(outdir, args, records, scores, pairs, st, engA, engB, wall, verdict)
        engA.kill_engine(); engB.kill_engine()
    s = stats(scores)
    ps = pentanomial_stats(pairs)
    vs = validity_stats(records)
    wdl = (sum(1 for x in scores if x==1), sum(1 for x in scores if x==0.5), sum(1 for x in scores if x==0))
    print(f"FINAL n={len(scores)} W/D/L(A)={wdl} Ptnml={ps['counts']} Elo={ps['elo']:.2f} SE_paired={ps['se']:.2f} 95%CI_paired=[{ps['ci'][0]:.1f},{ps['ci'][1]:.1f}] SE_game={s['se']:.2f} SPRT({args.sprt_model})={verdict} LLR={st['llr'] if st else None} valid={vs['valid']} timeouts={vs['timeout_games']} crashes={vs['crash_games']} wall={wall:.1f}s crashes A={engA.crashes} B={engB.crashes}", flush=True)
    if not vs["valid"]:
        print(f"WARNING: match marked INVALID (timeouts={vs['timeout_games']}, crashes/illegal={vs['crash_games']})", flush=True)
    # CLOCK-HARNESS begin: flag/illegal counts alongside the SPRT line
    if clock_spec is not None:
        cs = clock_flag_stats(records)
        print(f"CLOCK base_ms={clock_spec['base_ms']} inc_ms={clock_spec['inc_ms']} movestogo={clock_spec['movestogo']} "
              f"flags={cs['flag_games']}/{len(records)} flag_rate={cs['flag_rate']:.3f} flag_losses={cs['flag_losses']} "
              f"flag_draws_insufficient={cs['flag_draws_insufficient_material']} illegal={cs['illegal_bestmove_games']} "
              f"no_bestmove={cs['no_bestmove_games']} no_legal_move={cs['no_legal_move_games']}", flush=True)
    # CLOCK-HARNESS end
    print(f"saved to {outdir}", flush=True)
    if args.fail_on_timeout and vs["timeout_games"] > 0:
        print(f"ERROR: --fail-on-timeout triggered ({vs['timeout_games']} timeout game(s))", file=sys.stderr, flush=True)
        return 2
    return 0

def save_results(outdir, args, records, scores, pairs, st, engA, engB, wall, verdict):
    s = stats(scores)
    ps = pentanomial_stats(pairs)
    vs = validity_stats(records)
    wdl = [sum(1 for x in scores if x==1), sum(1 for x in scores if x==0.5), sum(1 for x in scores if x==0)]
    use_paired = (st is None or st.get("model") == "pentanomial") and ps["n_pairs"] > 0
    rep_se = ps["se"] if use_paired else s["se"]
    rep_ci = [ps["ci"][0], ps["ci"][1]] if use_paired else [s["ci"][0], s["ci"][1]]
    summary = dict(
        engine_a=dict(path=args.a, name=args.a_name, opts=parse_opt_str(args.a_opt), id=getattr(engA,'label_id','?'), crashes=engA.crashes),
        engine_b=dict(path=args.b, name=args.b_name, opts=parse_opt_str(args.b_opt), id=getattr(engB,'label_id','?'), crashes=engB.crashes),
        movetime_ms=args.movetime, seed=args.seed, max_plies=args.max_plies, resign=not args.no_resign,
        # BOOK-HARNESS begin
        book_file=getattr(args, "book_file_abs", None), book_mode=bool(getattr(args, "book_file_abs", None)),
        # BOOK-HARNESS end
        n_games=len(scores), n_pairs=ps["n_pairs"], wdl_a=wdl,
        pentanomial=dict(LL=ps["counts"][0], LD=ps["counts"][1], DD_WL=ps["counts"][2],
                         WD=ps["counts"][3], WW=ps["counts"][4], counts=ps["counts"]),
        elo=s["elo"], se_elo=rep_se, ci95=rep_ci,
        se_elo_paired=ps["se"], ci95_paired=[ps["ci"][0], ps["ci"][1]],
        se_elo_game=s["se"], ci95_game=[s["ci"][0], s["ci"][1]],
        p=s["p"],
        valid=vs["valid"], timeout_games=vs["timeout_games"], crash_games=vs["crash_games"],
        sprt=(dict(model=st["model"], elo0=float(args.sprt.split(",")[0]), elo1=float(args.sprt.split(",")[1]),
                   llr=st["llr"], upper=st["upper"], lower=st["lower"], p0=st["p0"], p1=st["p1"], verdict=verdict) if st else None),
        wall_seconds=wall, games_per_hour=(len(scores)/wall*3600 if wall>0 and scores else None),
        # CLOCK-HARNESS begin: additive keys only (movetime mode: clock=None, counts 0)
        clock_mode=("clock" if args.clock_base_ms is not None else "movetime"),
        clock=(dict(base_ms=args.clock_base_ms, inc_ms=args.clock_inc_ms, movestogo=args.clock_movestogo)
               if args.clock_base_ms is not None else None),
        **clock_flag_stats(records),
        # CLOCK-HARNESS end
    )
    (outdir/"summary.json").write_text(json.dumps(summary, indent=2))
    with open(outdir/"games.jsonl","w") as f:
        for r in records: f.write(json.dumps(r)+"\n")
    with open(outdir/"games.pgn","w") as f:
        for r in records:
            f.write(f'[Event "{Path(outdir).name}"]\n[White "{r["white_name"]}"]\n[Black "{r["black_name"]}"]\n')
            f.write(f'[Opening "{r["opening"]}"]\n[Result "{r["result"]}"]\n[Reason "{r["reason"]}"]\n\n')
            b = chess.Board()
            sans = []
            for u in r["opening_moves"]:
                mv = chess.Move.from_uci(u); sans.append(b.san(mv)); b.push(mv)
            for u in r["moves"]:
                mv = chess.Move.from_uci(u); sans.append(b.san(mv)); b.push(mv)
            txt = ""
            for i, san in enumerate(sans):
                if i % 2 == 0: txt += f"{i//2+1}. {san} "
                else: txt += f"{san} "
            f.write(txt + r["result"] + "\n\n")

if __name__ == "__main__":
    sys.exit(main())
