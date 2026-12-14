"""Step-0 control-panel options probe.

Verifies, against a built gm binary:
  * every required UCI option is advertised with parseable type/default/min/max
  * `showoptions` reports the same defaults and reflects setoption changes
    (with clamping, garbage values, unknown names, Clear Hash button)
  * MaxDepth / MaxNodes / SkillLevel / UCI_Elo caps actually bite in search
  * defaults are inert: Limited-strength off + Skill 20 == default search
  * Ponder=false makes `go ponder` answer immediately; Quiescence=false,
    Contempt, piece-value and LMR changes do not crash and change the search
  * MinThinkTime floors the move time; MaxThinkTime caps it
  * `d` still prints the board (footer line) followed by option lines

Run: python tests/probes/probe_step0_options.py [path-to-gm]
Exit code 0 iff all checks pass.
"""
import subprocess, threading, queue, time, sys, re, os

EXE = sys.argv[1] if len(sys.argv) > 1 else os.path.join("tests", "bin", "gm.exe" if os.name == "nt" else "gm")
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""))
    if not ok:
        FAILS.append(name)


class Eng:
    def __init__(self):
        self.p = subprocess.Popen([EXE], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.q = queue.Queue()
        threading.Thread(target=self._rd, daemon=True).start()
        self.send("uci")
        self.uci_lines = self.wait(lambda l: l == "uciok", 10)
        self.send("isready")
        self.wait(lambda l: l == "readyok", 10)

    def _rd(self):
        for l in self.p.stdout:
            self.q.put(l.rstrip("\n"))
        self.q.put(None)

    def send(self, s):
        self.p.stdin.write(s + "\n")
        self.p.stdin.flush()

    def wait(self, pred, timeout=20):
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
                return lines
        return lines

    def newgame(self):
        # ucinewgame clears TT+history so fixed-depth node counts are comparable
        # across searches in this process (same discipline as `bench`).
        self.send("ucinewgame")
        self.send("isready")
        self.wait(lambda l: l == "readyok", 10)

    def go(self, cmd, timeout=30):
        t0 = time.time()
        self.send(cmd)
        lines = self.wait(lambda l: l.startswith("bestmove"), timeout)
        return lines, time.time() - t0

    def showoptions(self):
        self.send("showoptions")
        self.send("isready")
        lines = self.wait(lambda l: l == "readyok", 10)
        out = {}
        for l in lines:
            m = re.match(r"info string option (.+)=(\S*)$", l)
            if m:
                out[m.group(1)] = m.group(2)
        return out

    def close(self):
        try:
            self.send("quit")
            self.p.wait(timeout=3)
        except Exception:
            self.p.kill()


def parse_options(lines):
    opts = {}
    for l in lines:
        if not l.startswith("option name "):
            continue
        rest = l[len("option name "):]
        # name runs until " type "
        name, _, tail = rest.partition(" type ")
        toks = tail.split()
        o = {"type": toks[0] if toks else ""}
        for i, t in enumerate(toks):
            if t in ("default", "min", "max") and i + 1 < len(toks):
                o[t] = toks[i + 1]
        opts[name] = o
    return opts


REQUIRED_SPIN = {
    "Hash": ("128", "1", "4096"), "MoveOverhead": ("10", "0", "1000"),
    "SkillLevel": ("20", "0", "20"), "MaxDepth": ("64", "1", "128"), "MaxNodes": ("0", "0", "100000000"),
    "MinThinkTime": ("0", "0", "60000"), "MaxThinkTime": ("0", "0", "600000"),
    "UCI_Elo": ("1350", "1320", "3190"),
    "NullMinDepth": ("3", "1", "10"), "RfpMaxDepth": ("6", "1", "12"), "FutilityMaxDepth": ("3", "1", "12"),
    "LmpQuadCoeff": ("1", "0", "10"), "LmpMaxDepth": ("4", "1", "12"),
    "LmrOffsetX100": ("75", "0", "300"), "LmrDivisorX100": ("225", "25", "1000"), "LmrMinDepth": ("3", "1", "10"),
    "HistoryBonusCap": ("400", "0", "10000"), "HistoryGravityDiv": ("16384", "100", "100000"),
    "TTReplaceMargin": ("2", "0", "10"), "Contempt": ("0", "-200", "200"),
    "PieceMgPawn": ("82", "0", "500"), "PieceEgQueen": ("936", "0", "2000"),
    "MobilityMgKnight": ("4", "0", "50"), "MobilityEgRook": ("4", "0", "50"),
    "PassedMg6": ("100", "0", "300"), "PassedEg1": ("8", "0", "500"),
    "BishopPairMg": ("28", "0", "200"), "RookOpenEg": ("10", "0", "200"), "RookSemiMg": ("10", "0", "200"),
    "DoubledPawnEg": ("12", "0", "100"), "IsolatedPawnMg": ("10", "0", "100"), "KingPawnShield": ("8", "0", "50"),
    "DefaultMovesToGo": ("30", "1", "100"), "TimeSoftCapDivisor": ("3", "1", "20"),
    "TimeHardCapNum": ("2", "0", "10"), "TimeHardCapDiv": ("5", "1", "20"),
    "TimeHardMultiple": ("4", "1", "10"), "IncrementWeightPct": ("75", "0", "100"),
}
REQUIRED_CHECK = {"Ponder": "true", "UCI_LimitStrength": "false", "CheckExtension": "true", "Quiescence": "true"}


def max_depth(lines):
    ds = [int(m.group(1)) for l in lines for m in [re.search(r"^info depth (\d+)", l)] if m]
    return max(ds) if ds else 0


def nodes_at(lines, depth):
    for l in reversed(lines):
        m = re.search(rf"^info depth {depth} .* nodes (\d+)", l)
        if m:
            return int(m.group(1))
    return None


def main():
    e = Eng()
    opts = parse_options(e.uci_lines)
    bad = []
    for name, (d, lo, hi) in REQUIRED_SPIN.items():
        o = opts.get(name)
        if not o or o.get("type") != "spin" or (o.get("default"), o.get("min"), o.get("max")) != (d, lo, hi):
            bad.append(f"{name}={o}")
    check("required spin options advertised (default/min/max)", not bad, "; ".join(bad[:4]))
    bad = [n for n, d in REQUIRED_CHECK.items() if opts.get(n, {}).get("type") != "check" or opts.get(n, {}).get("default") != d]
    check("required check options advertised", not bad, str(bad))
    check("Clear Hash button advertised", opts.get("Clear Hash", {}).get("type") == "button")
    check("no Threads option (single-threaded search)", "Threads" not in opts)
    check(">=100 options advertised", len(opts) >= 100, f"{len(opts)} options")

    so = e.showoptions()
    bad = [n for n, (d, _, _) in REQUIRED_SPIN.items() if so.get(n) != d]
    check("showoptions defaults match UCI defaults", not bad, str(bad[:4]))
    check("showoptions includes checks/button", so.get("Ponder") == "true" and so.get("Clear Hash") == "button")

    # default search reference (depth 8 startpos)
    e.newgame()
    e.send("position startpos")
    ref, _ = e.go("go depth 8")
    ref_nodes = nodes_at(ref, 8)

    # MaxDepth cap bites
    e.send("setoption name MaxDepth value 3")
    e.send("position startpos")
    lines, _ = e.go("go depth 12")
    check("MaxDepth=3 caps search", max_depth(lines) == 3, f"maxdepth={max_depth(lines)}")
    # Skill 0 caps depth at 1
    e.send("setoption name MaxDepth value 64")
    e.send("setoption name SkillLevel value 0")
    e.send("position startpos")
    lines, _ = e.go("go depth 12")
    check("SkillLevel=0 caps depth at 1", max_depth(lines) == 1, f"maxdepth={max_depth(lines)}")
    # UCI_Elo 1320 caps depth at 1; 3190 is uncapped (== default nodes at depth 8)
    e.send("setoption name SkillLevel value 20")
    e.send("setoption name UCI_LimitStrength value true")
    e.send("setoption name UCI_Elo value 1320")
    e.send("position startpos")
    lines, _ = e.go("go depth 12")
    check("UCI_Elo=1320 caps depth at 1", max_depth(lines) == 1, f"maxdepth={max_depth(lines)}")
    e.send("setoption name UCI_Elo value 3190")
    e.newgame()
    e.send("position startpos")
    lines, _ = e.go("go depth 8")
    check("UCI_Elo=3190 == default nodes", nodes_at(lines, 8) == ref_nodes, f"{nodes_at(lines, 8)} vs {ref_nodes}")
    e.send("setoption name UCI_LimitStrength value false")
    # MaxNodes: prompt legal bestmove, tiny search
    e.send("setoption name MaxNodes value 1000")
    e.send("position startpos")
    lines, dt = e.go("go depth 12", 10)
    check("MaxNodes=1000 returns promptly", any(l.startswith("bestmove") for l in lines) and dt < 5, f"{dt:.2f}s")
    e.send("setoption name MaxNodes value 0")
    # LMR constants change the search; piece values change eval search; result still legal
    e.send("setoption name LmrOffsetX100 value 150")
    e.newgame()
    e.send("position startpos")
    lines, _ = e.go("go depth 8")
    check("LmrOffsetX100=150 changes search", nodes_at(lines, 8) != ref_nodes, f"{nodes_at(lines, 8)} vs {ref_nodes}")
    e.send("setoption name LmrOffsetX100 value 75")
    e.send("setoption name PieceMgQueen value 2000")
    e.send("position startpos")
    lines, _ = e.go("go depth 8")
    check("PieceMgQueen=2000 accepted, search runs", nodes_at(lines, 8) is not None)
    e.send("setoption name PieceMgQueen value 1025")
    # Quiescence off + contempt: runs, legal bestmove
    e.send("setoption name Quiescence value false")
    e.send("setoption name Contempt value 50")
    e.send("position startpos")
    lines, _ = e.go("go depth 6")
    check("Quiescence=false + Contempt=50 runs", any(l.startswith("bestmove") for l in lines))
    e.send("setoption name Quiescence value true")
    e.send("setoption name Contempt value 0")
    # Clear Hash button (no value) + clamping + garbage, then still readyok
    e.send("setoption name Clear Hash")
    e.send("setoption name SkillLevel value 99")
    e.send("setoption name Contempt value -9999")
    e.send("setoption name NoSuchOption value 5")
    so = e.showoptions()
    check("clamping: SkillLevel 99->20, Contempt -9999->-200", so.get("SkillLevel") == "20" and so.get("Contempt") == "-200",
          f"SkillLevel={so.get('SkillLevel')} Contempt={so.get('Contempt')}")
    e.send("setoption name SkillLevel value abc") # garbage parses as 0 (existing parser behaviour); must not crash
    so = e.showoptions()
    check("garbage value tolerated, still readyok", so.get("SkillLevel") == "0", f"SkillLevel={so.get('SkillLevel')}")
    e.send("setoption name SkillLevel value 20")
    e.send("setoption name Contempt value 0")
    # Ponder=false: go ponder answers without ponderhit
    e.send("setoption name Ponder value false")
    e.send("position startpos")
    lines, dt = e.go("go ponder depth 3", 10)
    check("Ponder=false answers go ponder immediately", any(l.startswith("bestmove") for l in lines) and dt < 5, f"{dt:.2f}s")
    e.send("setoption name Ponder value true")
    # MinThinkTime floors a movetime move; MaxThinkTime caps a clock move.
    # InstantMoves must be OFF here: with it on, an instant stage (e.g. a
    # book hit at startpos when book.bin sits in the cwd) legitimately
    # answers without searching, so no time floor is observable.
    e.send("setoption name InstantMoves value 0")
    e.send("setoption name MinThinkTime value 800")
    e.send("position startpos")
    _, dt = e.go("go movetime 100", 10)
    check("MinThinkTime=800 floors movetime 100", dt >= 0.6, f"{dt:.2f}s")
    e.send("setoption name MinThinkTime value 0")
    e.send("setoption name MaxThinkTime value 50")
    e.send("position startpos")
    _, dt = e.go("go wtime 60000 btime 60000 winc 0 binc 0", 10)
    check("MaxThinkTime=50 caps clock move", dt < 1.0, f"{dt:.2f}s")
    e.send("setoption name MaxThinkTime value 0")
    e.send("setoption name InstantMoves value 1")
    # d: board footer then option lines
    e.send("position startpos")
    e.send("d")
    e.send("isready")
    lines = e.wait(lambda l: l == "readyok", 10)
    fi = next((i for i, l in enumerate(lines) if "a b c d e f g h" in l), -1)
    check("d prints board then options", fi >= 0 and any("info string option" in l for l in lines[fi:]))
    e.close()
    print("FAILURES:", FAILS if FAILS else "none")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
