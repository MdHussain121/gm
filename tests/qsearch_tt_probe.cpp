// White-box R02 qsearch TT probes. Style follows tests/qsearch_probe.cpp:
// #include "../gm.cpp" with main renamed, drive engine internals directly.
// Marker lines:
//   qsearchtt-no-exact: PASS|FAIL ...
//   qsearchtt-no-pv-return: PASS|FAIL ...
//   qsearchtt-slot-protection: PASS|FAIL ...
//   qsearchtt-off-identical: PASS|FAIL ...
// Exit code 0 iff all four pass.
#define main gm_engine_main_unused
#include "../gm.cpp"
#undef main

static void resetSearchGlobals() {
    stopFlag = false;
    nodes = 0;
    softMs = hardMs = 1LL << 60;
    nodeLimit = 0;
    t0 = chrono::steady_clock::now();
    memset(killers, 0, sizeof killers);
    memset(history, 0, sizeof history);
    memset(counterMove, 0, sizeof counterMove);
    fill(tt.begin(), tt.end(), TTE{0, 0, 0, 0, 0});
    histN = 0;
    optStagedPick = 1;
}

static void setupPos(Pos &p, const char *fen) {
    setFen(p, fen);
    resetSearchGlobals();
    histN = 1; histKeys[0] = p.key;
}

static const char *STARTFEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
static const char *CAPFEN = "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1";

int main() {
    initAll();
    for (int d = 1; d < 64; d++)
        for (int m = 1; m < 64; m++)
            lmrT[d][m] = (int)(0.75 + log((double)d) * log((double)m) / 2.25);
    ttResize(128);

    bool ok1 = false, ok2 = false, ok3 = false, ok4 = false;

    // ---- (i) QS store never writes EXACT; bound-only, depth 0, mode gating.
    {
        Pos p; setupPos(p, STARTFEN);
        optQsearchTT = 0; optQsearchTTUpper = 0;
        int v0 = qsearch(p, -INF, INF, 1, 0, 1); // baseline value (no captures: stand-pat)
        // Fail-high via a searched capture (stand-pat alone must NOT store):
        // pawn can take an undefended queen, so searched value capV >> stand.
        // Window (alphaHi,betaHi] sits between stand and capV.
        setupPos(p, "4k3/8/8/3q4/4P3/8/8/4K3 w - - 0 1");
        optQsearchTT = 0; optQsearchTTUpper = 0;
        int capStand = evaluate(p);
        int capV = qsearch(p, -INF, INF, 1, 0, 1);
        int betaHi = capStand + 1; if (betaHi > capV) betaHi = capV;
        int alphaHi = betaHi - 1000;
        setupPos(p, "4k3/8/8/3q4/4P3/8/8/4K3 w - - 0 1");
        optQsearchTT = 1; optQsearchTTUpper = 0;
        int rHi = qsearch(p, alphaHi, betaHi, 1, 0, 0);
        const TTE &hi = tt[p.key & ttMask];
        bool hiOk = (capV > capStand) && (rHi == capV) && hi.key == p.key && hi.flag == T_LOWER && hi.depth == 0 && hi.move == 0;
        printf("evidence no-exact failhigh r=%d capV=%d capStand=%d beta=%d flag=%d depth=%d move=%d score=%d\n",
               rHi, capV, capStand, betaHi, (int)hi.flag, (int)hi.depth, hi.move, (int)hi.score);
        // Fail-low mode A (Upper=0): nothing stored.
        setupPos(p, STARTFEN);
        optQsearchTT = 1; optQsearchTTUpper = 0;
        int rLoA = qsearch(p, v0 + 500, v0 + 2000, 1, 0, 0);
        const TTE &loA = tt[p.key & ttMask];
        int loAFlag = loA.flag;
        bool loAOk = (rLoA == v0) && loAFlag == 0;
        // Fail-low mode B (Upper=1): UPPER depth 0, never EXACT.
        setupPos(p, STARTFEN);
        optQsearchTT = 1; optQsearchTTUpper = 1;
        int rLoB = qsearch(p, v0 + 500, v0 + 2000, 1, 0, 0);
        const TTE &loB = tt[p.key & ttMask];
        bool loBOk = (rLoB == v0) && loB.key == p.key && loB.flag == T_UPPER && loB.depth == 0 && loB.flag != T_EXACT;
        printf("evidence no-exact faillowA r=%d flag=%d; faillowB r=%d flag=%d depth=%d score=%d\n",
               rLoA, loAFlag, rLoB, (int)loB.flag, (int)loB.depth, (int)loB.score);
        // Direct helper: in-window and mate-range scores store nothing.
        setupPos(p, STARTFEN);
        optQsearchTT = 1; optQsearchTTUpper = 1;
        qsTTStoreBound(p, 10, -100, 100);            // inside window
        bool inWinOk = (tt[p.key & ttMask].flag == 0);
        qsTTStoreBound(p, MATE - 10, -INF, 100);     // mate-range fail-high
        bool mateOk = (tt[p.key & ttMask].flag == 0);
        printf("evidence no-exact inwindow-empty=%d mate-empty=%d\n", inWinOk ? 1 : 0, mateOk ? 1 : 0);
        ok1 = hiOk && loAOk && loBOk && inWinOk && mateOk;
        printf("qsearchtt-no-exact: %s (failhigh=LOWER, modeA faillow=empty, modeB faillow=UPPER, inwindow/mate=empty)\n",
               ok1 ? "PASS" : "FAIL");
    }

    // ---- (ii) Probe returns bound-fit only at non-PV; never at PV window;
    //      and never returns a seeded EXACT entry.
    {
        Pos p; setupPos(p, STARTFEN);
        optQsearchTT = 1; optQsearchTTUpper = 1;
        int v0 = qsearch(p, -INF, INF, 1, 0, 1);
        // Seed a fitting LOWER bound (5000 >= beta=1000), depth 0.
        setupPos(p, STARTFEN);
        optQsearchTT = 1; optQsearchTTUpper = 1;
        tt[p.key & ttMask] = TTE{p.key, 0, 5000, 0, T_LOWER};
        long long nBefore = nodes;
        int rNarrow = qsearch(p, 0, 1000, 1, 0, 0);
        long long nNarrow = nodes - nBefore;
        bool narrowOk = (rNarrow == 5000) && (nNarrow == 1); // probe cut: entry node only
        // PV window (explicit pvQS=1): probe must be skipped, real value returned.
        long long n2 = nodes;
        int rPV = qsearch(p, -INF, INF, 1, 0, 1);
        bool pvOk = (rPV == v0) && (rPV != 5000);
        // PV window (derived: pvQSArg omitted, beta-alpha>1): also skipped.
        int rPVd = qsearch(p, -INF, INF, 1, 0);
        bool pvdOk = (rPVd == v0);
        // Narrow window but seeded EXACT: probe must ignore EXACT.
        setupPos(p, STARTFEN);
        optQsearchTT = 1; optQsearchTTUpper = 1;
        tt[p.key & ttMask] = TTE{p.key, 0, 5000, 0, T_EXACT};
        int rExact = qsearch(p, 0, 1000, 1, 0, 0);
        bool exactOk = (rExact != 5000);
        printf("evidence no-pv narrow=%d(deltaNodes=%lld) pvExplicit=%d pvDerived=%d exactSeeded=%d v0=%d\n",
               rNarrow, nNarrow, rPV, rPVd, rExact, v0);
        (void)n2;
        ok2 = narrowOk && pvOk && pvdOk && exactOk;
        printf("qsearchtt-no-pv-return: %s (narrow cuts, PV explicit+derived search through, EXACT ignored)\n",
               ok2 ? "PASS" : "FAIL");
    }

    // ---- (iii) QS store never overwrites a depth>0 main entry (same key or
    //      colliding different key); empty/depth-0 slots are usable.
    {
        Pos p; setupPos(p, STARTFEN);
        optQsearchTT = 1; optQsearchTTUpper = 1;
        TTE &slot = tt[p.key & ttMask];
        slot = TTE{p.key, 4242, 777, 5, T_EXACT}; // same-key main entry
        qsTTStoreBound(p, 9000, 0, 1000);         // would be LOWER
        bool sameOk = slot.key == p.key && slot.move == 4242 && slot.score == 777 &&
                      slot.depth == 5 && slot.flag == T_EXACT;
        slot = TTE{p.key ^ 0x123456789ULL, 4242, -777, 3, T_UPPER}; // colliding other key
        U64 otherKey = slot.key;
        qsTTStoreBound(p, 9000, 0, 1000);
        bool diffOk = slot.key == otherKey && slot.move == 4242 && slot.score == -777 &&
                      slot.depth == 3 && slot.flag == T_UPPER;
        // Positive controls: depth-0 QS slot and empty slot may be replaced.
        slot = TTE{p.key ^ 0x123456789ULL, 0, 111, 0, T_LOWER};
        qsTTStoreBound(p, 9000, 0, 1000);
        bool qsSlotOk = slot.key == p.key && slot.score == 9000 && slot.depth == 0 && slot.flag == T_LOWER;
        slot = TTE{0, 0, 0, 0, 0};
        qsTTStoreBound(p, 9000, 0, 1000);
        bool emptyOk = slot.key == p.key && slot.score == 9000 && slot.flag == T_LOWER;
        printf("evidence slot-protect same=%d diff=%d qsSlot=%d empty=%d slotScore=%d flag=%d depth=%d\n",
               sameOk ? 1 : 0, diffOk ? 1 : 0, qsSlotOk ? 1 : 0, emptyOk ? 1 : 0,
               (int)slot.score, (int)slot.flag, (int)slot.depth);
        ok3 = sameOk && diffOk && qsSlotOk && emptyOk;
        printf("qsearchtt-slot-protection: %s (depth>0 same/other key intact; depth0/empty writable)\n",
               ok3 ? "PASS" : "FAIL");
    }

    // ---- (iv) QsearchTT=0: identical score+node counters, TT untouched,
    //      even with a fitting bound seeded in the slot.
    {
        Pos p; setupPos(p, CAPFEN);
        optQsearchTT = 0; optQsearchTTUpper = 0;
        int chk = inCheckP(p) ? 1 : 0;
        int rBase = qsearch(p, -1000, 1000, 1, chk, 0);
        long long nBase = nodes;
        bool ttClean = true;
        for (auto &e : tt) if (e.flag != 0) { ttClean = false; break; }
        // Repeat with a fitting LOWER bound seeded: spin off => ignored entirely.
        setupPos(p, CAPFEN);
        optQsearchTT = 0; optQsearchTTUpper = 0;
        tt[p.key & ttMask] = TTE{p.key, 0, 9999, 0, T_LOWER};
        int rOff = qsearch(p, -1000, 1000, 1, chk, 0);
        long long nOff = nodes;
        bool seedIntact = tt[p.key & ttMask].score == 9999 && tt[p.key & ttMask].flag == T_LOWER;
        printf("evidence off-identical base r=%d nodes=%lld ttClean=%d; seeded r=%d nodes=%lld seedIntact=%d\n",
               rBase, nBase, ttClean ? 1 : 0, rOff, nOff, seedIntact ? 1 : 0);
        ok4 = (rBase == rOff) && (nBase == nOff) && (nBase > 1) && ttClean && seedIntact;
        printf("qsearchtt-off-identical: %s (QsearchTT=0 ignores seeded bound, writes nothing)\n",
               ok4 ? "PASS" : "FAIL");
    }

    printf("RESULT %s\n", (ok1 && ok2 && ok3 && ok4) ? "PASS" : "FAIL");
    return (ok1 && ok2 && ok3 && ok4) ? 0 : 1;
}
