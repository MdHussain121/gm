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
    ttClear();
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
        uint64_t hiD = hi.data.load(memory_order_relaxed);
        uint64_t hiKey = hi.keyXor.load(memory_order_relaxed) ^ hiD;
        int hiMove; int16_t hiScore; int8_t hiDepth; uint8_t hiFlag;
        unpackTTData(hiD, hiMove, hiScore, hiDepth, hiFlag);
        bool hiOk = (capV > capStand) && (rHi == capV) && hiKey == p.key && hiFlag == T_LOWER && hiDepth == 0 && hiMove == 0;
        printf("evidence no-exact failhigh r=%d capV=%d capStand=%d beta=%d flag=%d depth=%d move=%d score=%d\n",
               rHi, capV, capStand, betaHi, (int)hiFlag, (int)hiDepth, hiMove, (int)hiScore);
        // Fail-low mode A (Upper=0): nothing stored.
        setupPos(p, STARTFEN);
        optQsearchTT = 1; optQsearchTTUpper = 0;
        int rLoA = qsearch(p, v0 + 500, v0 + 2000, 1, 0, 0);
        const TTE &loA = tt[p.key & ttMask];
        uint64_t loAD = loA.data.load(memory_order_relaxed);
        int loAM; int16_t loAS; int8_t loADep; uint8_t loAFlagU;
        unpackTTData(loAD, loAM, loAS, loADep, loAFlagU);
        int loAFlag = loAFlagU;
        bool loAOk = (rLoA == v0) && loAFlag == 0;
        // Fail-low mode B (Upper=1): UPPER depth 0, never EXACT.
        setupPos(p, STARTFEN);
        optQsearchTT = 1; optQsearchTTUpper = 1;
        int rLoB = qsearch(p, v0 + 500, v0 + 2000, 1, 0, 0);
        const TTE &loB = tt[p.key & ttMask];
        uint64_t loBD = loB.data.load(memory_order_relaxed);
        uint64_t loBKey = loB.keyXor.load(memory_order_relaxed) ^ loBD;
        int loBM; int16_t loBScore; int8_t loBDepth; uint8_t loBFlag;
        unpackTTData(loBD, loBM, loBScore, loBDepth, loBFlag);
        bool loBOk = (rLoB == v0) && loBKey == p.key && loBFlag == T_UPPER && loBDepth == 0 && loBFlag != T_EXACT;
        printf("evidence no-exact faillowA r=%d flag=%d; faillowB r=%d flag=%d depth=%d score=%d\n",
               rLoA, loAFlag, rLoB, (int)loBFlag, (int)loBDepth, (int)loBScore);
        // Direct helper: in-window and mate-range scores store nothing.
        setupPos(p, STARTFEN);
        optQsearchTT = 1; optQsearchTTUpper = 1;
        qsTTStoreBound(p, 10, -100, 100);            // inside window
        int iwM; int16_t iwS; int8_t iwDep; uint8_t iwFlag;
        unpackTTData(tt[p.key & ttMask].data.load(memory_order_relaxed), iwM, iwS, iwDep, iwFlag);
        bool inWinOk = (iwFlag == 0);
        qsTTStoreBound(p, MATE - 10, -INF, 100);     // mate-range fail-high
        int mtM; int16_t mtS; int8_t mtDep; uint8_t mtFlag;
        unpackTTData(tt[p.key & ttMask].data.load(memory_order_relaxed), mtM, mtS, mtDep, mtFlag);
        bool mateOk = (mtFlag == 0);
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
        {
            uint64_t sd = packTTData(0, 5000, 0, T_LOWER);
            tt[p.key & ttMask].keyXor.store(p.key ^ sd, memory_order_relaxed);
            tt[p.key & ttMask].data.store(sd, memory_order_relaxed);
        }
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
        {
            uint64_t sd = packTTData(0, 5000, 0, T_EXACT);
            tt[p.key & ttMask].keyXor.store(p.key ^ sd, memory_order_relaxed);
            tt[p.key & ttMask].data.store(sd, memory_order_relaxed);
        }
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
        auto seedSlot = [&](U64 k, int mv, int16_t sc, int8_t dep, uint8_t fl) {
            uint64_t d = packTTData(mv, sc, dep, fl);
            slot.keyXor.store(k ^ d, memory_order_relaxed);
            slot.data.store(d, memory_order_relaxed);
        };
        auto readSlot = [&](U64 &k, int &mv, int16_t &sc, int8_t &dep, uint8_t &fl) {
            uint64_t d = slot.data.load(memory_order_relaxed);
            k = slot.keyXor.load(memory_order_relaxed) ^ d;
            unpackTTData(d, mv, sc, dep, fl);
        };
        U64 sk; int smv; int16_t ssc; int8_t sdep; uint8_t sfl;
        seedSlot(p.key, 4242, 777, 5, T_EXACT); // same-key main entry
        qsTTStoreBound(p, 9000, 0, 1000);      // would be LOWER
        readSlot(sk, smv, ssc, sdep, sfl);
        bool sameOk = sk == p.key && smv == 4242 && ssc == 777 &&
                      sdep == 5 && sfl == T_EXACT;
        U64 otherKey = p.key ^ 0x123456789ULL;
        seedSlot(otherKey, 4242, -777, 3, T_UPPER); // colliding other key
        qsTTStoreBound(p, 9000, 0, 1000);
        readSlot(sk, smv, ssc, sdep, sfl);
        bool diffOk = sk == otherKey && smv == 4242 && ssc == -777 &&
                      sdep == 3 && sfl == T_UPPER;
        // Positive controls: depth-0 QS slot and empty slot may be replaced.
        seedSlot(p.key ^ 0x123456789ULL, 0, 111, 0, T_LOWER);
        qsTTStoreBound(p, 9000, 0, 1000);
        readSlot(sk, smv, ssc, sdep, sfl);
        bool qsSlotOk = sk == p.key && ssc == 9000 && sdep == 0 && sfl == T_LOWER;
        seedSlot(0, 0, 0, 0, 0);
        qsTTStoreBound(p, 9000, 0, 1000);
        readSlot(sk, smv, ssc, sdep, sfl);
        bool emptyOk = sk == p.key && ssc == 9000 && sfl == T_LOWER;
        printf("evidence slot-protect same=%d diff=%d qsSlot=%d empty=%d slotScore=%d flag=%d depth=%d\n",
               sameOk ? 1 : 0, diffOk ? 1 : 0, qsSlotOk ? 1 : 0, emptyOk ? 1 : 0,
               (int)ssc, (int)sfl, (int)sdep);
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
        for (auto &e : tt) {
            int em; int16_t es; int8_t edep; uint8_t efl;
            unpackTTData(e.data.load(memory_order_relaxed), em, es, edep, efl);
            if (efl != 0) { ttClean = false; break; }
        }
        // Repeat with a fitting LOWER bound seeded: spin off => ignored entirely.
        setupPos(p, CAPFEN);
        optQsearchTT = 0; optQsearchTTUpper = 0;
        {
            uint64_t sd = packTTData(0, 9999, 0, T_LOWER);
            tt[p.key & ttMask].keyXor.store(p.key ^ sd, memory_order_relaxed);
            tt[p.key & ttMask].data.store(sd, memory_order_relaxed);
        }
        int rOff = qsearch(p, -1000, 1000, 1, chk, 0);
        long long nOff = nodes;
        int sm; int16_t ssc; int8_t sdep; uint8_t sfl;
        unpackTTData(tt[p.key & ttMask].data.load(memory_order_relaxed), sm, ssc, sdep, sfl);
        bool seedIntact = ssc == 9999 && sfl == T_LOWER;
        printf("evidence off-identical base r=%d nodes=%lld ttClean=%d; seeded r=%d nodes=%lld seedIntact=%d\n",
               rBase, nBase, ttClean ? 1 : 0, rOff, nOff, seedIntact ? 1 : 0);
        ok4 = (rBase == rOff) && (nBase == nOff) && (nBase > 1) && ttClean && seedIntact;
        printf("qsearchtt-off-identical: %s (QsearchTT=0 ignores seeded bound, writes nothing)\n",
               ok4 ? "PASS" : "FAIL");
    }

    printf("RESULT %s\n", (ok1 && ok2 && ok3 && ok4) ? "PASS" : "FAIL");
    return (ok1 && ok2 && ok3 && ok4) ? 0 : 1;
}
