"""`go searchmoves` correctness probe (opt/searchmoves track, roadmap item 7).

Fresh-process UCI driver in the probe_s6_options.py style: one engine process
per case (case 11 reuses one process for two sequential gos), queue-based line
reader, assertions on bestmove / info-PV root moves. Legality oracles use
python-chess when importable, else hardcoded legal sets for the fixtures.

Semantics under test (documented in src/uci.h):
- tokens after `searchmoves` up to the next recognized go keyword (or EOL)
  are candidate moves; tokens not parsing as legal root moves are ignored
  (collection continues); a recognized keyword ends the list anywhere.
- nonempty effective set (legal ∩ requested, deduped): bestmove and every
  info PV root move are ALWAYS in the set -- instant stages (single-legal,
  mate-in-1, book, TB, mate-threat, verified-mate), TB handler instants,
  think()'s fallback seed and early stops included.
- empty effective set (bare keyword, keyword-terminated empty list, or all
  entries illegal): NO restriction -- unrestricted search, still a legal
  bestmove whenever a legal move exists.

Run: python tests/probes/probe_searchmoves.py [path-to-gm.exe]
Exit 0 iff every case passes. Also runnable against the ASan build (pass its
path; copy clang_rt.asan_dynamic-*.dll beside it first, see
tests/run_sanitizers.ps1).
"""
import subprocess, threading, queue, time, sys, os

exe = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("GM_EXE", "gm.exe")
try:
    import chess
    HAVE_CHESS = True
except ImportError:
    HAVE_CHESS = False

START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
MATE1 = "6k1/5ppp/8/8/8/8/8/4Q1K1 w - - 0 1"      # Qe1-e8 is mate in 1
PROMO = "8/P7/8/8/8/8/1k6/7K w - - 0 1"          # a7-a8 promo square empty
ONELEGAL = "8/8/8/8/8/1k6/1p6/K7 w - - 0 1"      # only a1b1 is legal


def is_legal(fen, uci):
    if uci == "0000":
        return False
    if HAVE_CHESS:
        b = chess.Board(fen)
        try:
            return chess.Move.from_uci(uci) in b.legal_moves
        except Exception:
            return False
    # hardcoded fallbacks for the fixtures above
    if fen == START:
        return uci in ("a2a3", "a2a4", "b2b3", "b2b4", "c2c3", "c2c4", "d2d3", "d2d4",
                       "e2e3", "e2e4", "f2f3", "f2f4", "g2g3", "g2g4", "h2h3", "h2h4",
                       "b1a3", "b1c3", "g1f3", "g1h3")
    if fen == ONELEGAL:
        return uci == "a1b1"
    return uci not in ("0000", "")


class Engine:
    def __init__(self):
        self.p = subprocess.Popen([exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, bufsize=1)
        self.q = queue.Queue()
        self.err = []

        def rd():
            for l in self.p.stdout:
                self.q.put(l.rstrip())
            self.q.put(None)
        threading.Thread(target=rd, daemon=True).start()
        self.send("uci")
        self.wait_for(lambda l: l == "uciok", timeout=15)
        self.send("isready")
        self.wait_for(lambda l: l == "readyok", timeout=15)

    def send(self, s):
        self.p.stdin.write(s + "\n")
        self.p.stdin.flush()

    def wait_for(self, pred, timeout=30):
        lines, end = [], time.time() + timeout
        while time.time() < end:
            try:
                l = self.q.get(timeout=0.2)
            except queue.Empty:
                continue
            if l is None:
                break
            lines.append(l)
            if pred(l):
                return lines, True
        return lines, False

    def collect(self, secs):
        """Collect lines for `secs` without expecting a particular one."""
        lines, end = [], time.time() + secs
        while time.time() < end:
            try:
                l = self.q.get(timeout=0.1)
            except queue.Empty:
                continue
            if l is None:
                break
            lines.append(l)
        return lines

    def go(self, position_cmd, go_cmd, timeout=30):
        """Send position+go, return (all lines since go, bestmove or None, ok)."""
        self.send(position_cmd)
        self.send(go_cmd)
        lines, ok = self.wait_for(lambda l: l.startswith("bestmove"), timeout=timeout)
        bm = bestmove_of(lines)
        return lines, bm, ok

    def quit(self):
        try:
            self.send("quit")
            self.p.wait(timeout=5)
            return self.p.returncode
        except Exception:
            try:
                self.p.kill()
            except Exception:
                pass
            return None


def bestmove_of(lines):
    for l in lines:
        if l.startswith("bestmove"):
            parts = l.split()
            return parts[1] if len(parts) > 1 else None
    return None


def pv_firsts(lines):
    out = []
    for l in lines:
        if l.startswith("info depth") and " pv " in l:
            out.append(l.split(" pv ", 1)[1].split()[0])
    return out


def pos_cmd(fen):
    return "position startpos" if fen == START else f"position fen {fen}"


results = []


def record(name, ok, detail):
    results.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}", flush=True)


def simple_case(name, fen, go_cmd, expect, timeout=30, expect_in=None, min_infos=1):
    """expect: exact bestmove string, or None to use expect_in (set) + legal check.
    min_infos=0 only for the single-legal depth case: think()'s pre-existing
    single-legal shortcut emits no info line at all (audit A9), with or
    without searchmoves; the exact-bestmove assertion is the check there."""
    e = Engine()
    try:
        lines, bm, ok = e.go(pos_cmd(fen), go_cmd, timeout=timeout)
        pvs = pv_firsts(lines)
        if expect is not None:
            good = ok and bm == expect and all(p == expect for p in pvs) and len(pvs) >= min_infos
            detail = f"go[{go_cmd}] bestmove={bm} expect={expect} pv_firsts={pvs[:3]}... n_infos={len(pvs)}"
        else:
            good = ok and bm in expect_in and all(p in expect_in for p in pvs) and len(pvs) >= min_infos
            detail = f"go[{go_cmd}] bestmove={bm} expect_in={sorted(expect_in)} pv_firsts={pvs[:3]}... n_infos={len(pvs)}"
        rc = e.quit()
        record(name, bool(good and rc == 0), detail + f" rc={rc}")
    except Exception as ex:
        record(name, False, f"exception {ex!r}")
        try:
            e.p.kill()
        except Exception:
            pass


# 1. Single move, depth mode (keyword after limits).
simple_case("1-depth10-single", START, "go depth 10 searchmoves e2e4", "e2e4")
# 1b. Token order reversed: keyword terminates the move list.
simple_case("1b-searchmoves-first", START, "go searchmoves e2e4 depth 8", "e2e4")
# 2. Multiple moves: bestmove and every info root move in the set.
simple_case("2-multi", START, "go depth 8 searchmoves d2d4 g1f3", None, expect_in={"d2d4", "g1f3"})
# 3. Illegal + garbage tokens mixed in: ignored, collection continues.
simple_case("3-illegal-mixed", START, "go depth 8 searchmoves e2e5 d2d4 xxxx", "d2d4")
# 4a. Mate-in-1 excluded, timed go (instant stages active): must NOT play e1e8.
simple_case("4a-mate-excluded-timed", MATE1, "go movetime 300 searchmoves g1h1", "g1h1")
# 4b. Mate-in-1 excluded, depth go (search filter only).
simple_case("4b-mate-excluded-depth", MATE1, "go depth 6 searchmoves g1h1", "g1h1")
# 5a. Mate-in-1 is the only searchmove, timed go (stage-2 instant path).
simple_case("5a-mate-only-timed", MATE1, "go movetime 300 searchmoves e1e8", "e1e8")
# 5b. Mate-in-1 is the only searchmove, depth go (search path).
simple_case("5b-mate-only-depth", MATE1, "go depth 6 searchmoves e1e8", "e1e8")
# 6. Promotion (queen) and underpromotion (knight) match generated moves exactly.
simple_case("6-promo-queen", PROMO, "go depth 6 searchmoves a7a8q", "a7a8q")
simple_case("6b-promo-knight", PROMO, "go depth 6 searchmoves a7a8n", "a7a8n")


def legal_case(name, fen, go_cmd):
    """Empty/all-illegal searchmoves => documented unrestricted fallback."""
    e = Engine()
    try:
        lines, bm, ok = e.go(pos_cmd(fen), go_cmd, timeout=30)
        good = ok and bm is not None and is_legal(fen, bm)
        rc = e.quit()
        record(name, bool(good and rc == 0),
               f"go[{go_cmd}] bestmove={bm} legal={is_legal(fen, bm) if bm else None} rc={rc}")
    except Exception as ex:
        record(name, False, f"exception {ex!r}")
        try:
            e.p.kill()
        except Exception:
            pass


# 8. Empty searchmoves edges (all -> unrestricted, legal bestmove, no hang).
legal_case("8a-empty-eol", START, "go depth 6 searchmoves")
legal_case("8b-empty-keyword", START, "go searchmoves depth 6")
legal_case("8c-all-illegal", START, "go depth 6 searchmoves e2e5")

# 9. Combined with other limits.
simple_case("9a-movetime", START, "go movetime 200 searchmoves d2d4 g1f3", None, expect_in={"d2d4", "g1f3"})
simple_case("9b-nodes", START, "go nodes 20000 searchmoves d2d4 g1f3", None, expect_in={"d2d4", "g1f3"})
simple_case("9c-clock", START, "go wtime 10000 winc 0 searchmoves e2e4", "e2e4", timeout=15)

# Single-legal position: the only legal move is the only searchmove.
simple_case("13-singlelegal-timed", ONELEGAL, "go movetime 200 searchmoves a1b1", "a1b1", timeout=15)
simple_case("13b-singlelegal-depth", ONELEGAL, "go depth 6 searchmoves a1b1", "a1b1", timeout=15, min_infos=0)


def infinite_case():
    e = Engine()
    try:
        e.send("position startpos")
        e.send("go infinite searchmoves e2e4 d2d4")
        lines = e.collect(0.8)
        premature = [l for l in lines if l.startswith("bestmove")]
        pvs = pv_firsts(lines)
        e.send("stop")
        lines2, ok = e.wait_for(lambda l: l.startswith("bestmove"), timeout=10)
        bm = bestmove_of(lines2)
        all_pvs = pvs + pv_firsts(lines2)
        good = (not premature and ok and bm in {"e2e4", "d2d4"}
                and all(p in {"e2e4", "d2d4"} for p in all_pvs) and len(all_pvs) >= 1)
        rc = e.quit()
        record("7-infinite-stop", bool(good and rc == 0),
               f"premature={premature} bestmove={bm} n_pv={len(all_pvs)} rc={rc}")
    except Exception as ex:
        record("7-infinite-stop", False, f"exception {ex!r}")
        try:
            e.p.kill()
        except Exception:
            pass


infinite_case()


def ponder_case():
    e = Engine()
    try:
        e.send("position startpos")
        e.send("go ponder depth 8 searchmoves d2d4 g1f3")
        lines = e.collect(0.6)
        premature = [l for l in lines if l.startswith("bestmove")]
        e.send("ponderhit")
        lines2, ok = e.wait_for(lambda l: l.startswith("bestmove"), timeout=15)
        bm_line = next((l for l in lines2 if l.startswith("bestmove")), "")
        parts = bm_line.split()
        bm = parts[1] if len(parts) > 1 else None
        ponder = parts[3] if len(parts) > 3 and parts[2] == "ponder" else None
        ponder_ok = True
        if ponder and HAVE_CHESS and bm in {"d2d4", "g1f3"}:
            b = chess.Board(START)
            b.push(chess.Move.from_uci(bm))
            ponder_ok = chess.Move.from_uci(ponder) in b.legal_moves
        good = not premature and ok and bm in {"d2d4", "g1f3"} and ponder_ok
        rc = e.quit()
        record("10-ponderhit", bool(good and rc == 0),
               f"premature={premature} bestmove_line={bm_line!r} ponder_legal={ponder_ok} rc={rc}")
    except Exception as ex:
        record("10-ponderhit", False, f"exception {ex!r}")
        try:
            e.p.kill()
        except Exception:
            pass


ponder_case()


def sequential_case():
    """Same process, two gos: second searchmoves set fully replaces the first;
    an unrestricted go after a restricted one is unrestricted again."""
    e = Engine()
    try:
        _, bm1, ok1 = e.go("position startpos", "go depth 8 searchmoves e2e4", timeout=30)
        _, bm2, ok2 = e.go("position startpos", "go depth 8 searchmoves d2d4", timeout=30)
        good = ok1 and bm1 == "e2e4" and ok2 and bm2 == "d2d4"
        rc = e.quit()
        record("11-sequential-reset", bool(good and rc == 0), f"bm1={bm1} bm2={bm2} rc={rc}")
    except Exception as ex:
        record("11-sequential-reset", False, f"exception {ex!r}")
        try:
            e.p.kill()
        except Exception:
            pass


sequential_case()


def early_stop_case():
    """Stop mid-search (after first info line): partial-iteration fallback seed
    must still be an in-set move."""
    e = Engine()
    try:
        e.send("position startpos")
        e.send("go depth 30 searchmoves g1f3 b1c3")
        lines, ok = e.wait_for(lambda l: l.startswith("info depth"), timeout=15)
        e.send("stop")
        lines2, ok2 = e.wait_for(lambda l: l.startswith("bestmove"), timeout=10)
        bm = bestmove_of(lines2)
        good = ok and ok2 and bm in {"g1f3", "b1c3"}
        rc = e.quit()
        record("12-early-stop", bool(good and rc == 0),
               f"first_info_seen={ok} bestmove={bm} rc={rc}")
    except Exception as ex:
        record("12-early-stop", False, f"exception {ex!r}")
        try:
            e.p.kill()
        except Exception:
            pass


early_stop_case()

npass = sum(1 for _, ok, _ in results if ok)
print(f"SUMMARY: {npass}/{len(results)} PASS, {len(results) - npass} FAIL (exe={exe})")
sys.exit(0 if npass == len(results) else 1)
