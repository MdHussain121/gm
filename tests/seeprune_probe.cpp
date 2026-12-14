// White-box probe for R15 SEE pruning (SPECS/07 part B, depth-scaled).
// Pattern follows tests/qsearch_probe.cpp: #include "../gm.cpp" with main
// renamed, drive engine internals directly.
// Covers: (i) threshold-helper units (margin sign/scale/boundaries by depth),
// (ii) behavioural: B1 capture pruned with spin on / not off on a crafted
// position, B2 quiet pruned only with SeePruneQuiet on (deeper verification
// values printed), (iii) spin OFF: counters stay 0 and repeated searches
// are node-identical.
// Optional mode: `seeprune_probe bench [master] [quiet]` runs the fixed
// 33-position bench suite at depth 12 via think() and prints totals +
// SEE-prune trigger counters (used for the bench ON/OFF evidence).
// Marker lines:
//   seeprune-thresholds: PASS|FAIL ...
//   seeprune-b1-behaviour: PASS|FAIL ...
//   seeprune-b2-behaviour: PASS|FAIL ...
//   seeprune-off-identical: PASS|FAIL ...
#define main gm_engine_main_unused
#include "../gm.cpp"
#undef main

static void resetSearchGlobals() {
    stopFlag = false;
    nodes = 0;
    softMs = hardMs = 1LL << 60;
    nodeLimit = 0;
    maxDepth = 64;
    t0 = chrono::steady_clock::now();
    memset(killers, 0, sizeof killers);
    memset(history, 0, sizeof history);
    memset(counterMove, 0, sizeof counterMove);
    fill(tt.begin(), tt.end(), TTE{0, 0, 0, 0, 0});
    memset(pvTable, 0, sizeof pvTable);
    memset(pvLen, 0, sizeof pvLen);
    histN = 0;
    optSeePrune = 0; optSeeCapSlope = 70; optSeeCapDepth = 3;
    optSeePruneQuiet = 0; optSeeQuietSlope = 20; optSeeQuietDepth = 3;
    optStagedPick = 1; optCounterMove = 0; optIIR = 0;
    seeEligibleCap = seePrunedCap = seeEligibleQuiet = seePrunedQuiet = 0;
}

// Zero-window search with beta above static eval (no RFP/null return at
// the root, pv==false so SEE pruning can fire). Offset must stay small for
// the B2 quiet test: at alpha=eval+2000 the baseline futility gate
// (staticEval+base+slope*depth <= alpha) would prune every root quiet
// before search, masking the SEE prune. Returns {score, nodes}.
static pair<int, long long> runZeroWindow(Pos &p, int depth, int offset = 2000) {
    histN = 1; histKeys[0] = p.key;
    nodes = 0;
    int beta = evaluate(p) + offset, alpha = beta - 1;
    int s = search(p, depth, alpha, beta, 0, false);
    return {s, nodes};
}

// Full-window child value (for the mover) at the given depth, spin OFF.
static int childValue(Pos &p, int m, int depth) {
    Pos q = p;
    if (!makeMove(q, m)) return -INF;
    resetSearchGlobals();
    histN = 1; histKeys[0] = q.key;
    int s = search(q, depth, -INF, INF, 1, false, m);
    return -s;
}

static int benchMain(int master, int quiet) {
    static const char *BENCH[] = {
        "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
        "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
        "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1",
        "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1",
        "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8",
        "r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10",
        "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1",
        "rnbqkb1r/1p2pppp/p2p1n2/8/3NP3/2N5/PPP2PPP/R1BQKB1R w KQkq - 0 6",
        "r1bqk2r/2p1bppp/p1np1n2/1p2p3/4P3/1B3N2/PPPP1PPP/RNBQR1K1 w kq - 0 8",
        "r1bqk2r/pppp1ppp/2n2n2/8/1bBPP3/5N2/PP3PPP/RNBQK2R w KQkq - 1 7",
        "rnbqkb1r/pp1n1ppp/4p3/2ppP3/3P1P2/2N5/PPP3PP/R1BQKBNR w KQkq - 0 6",
        "rn1qkbnr/pp2pppp/2p5/5b2/3PN3/8/PPP2PPP/R1BQKBNR w KQkq - 1 5",
        "rnbq1rk1/ppp1bppp/4pn2/3p2B1/2PP4/2N1P3/PP3PPP/R2QKBNR w KQ - 1 6",
        "rnbq1rk1/ppp2pbp/3p1np1/4p3/2PPP3/2N2N2/PP2BPPP/R1BQK2R w KQ - 0 7",
        "rnbqkb1r/ppp2ppp/8/3np3/8/2N3P1/PP1PPP1P/R1BQKBNR w KQkq - 0 5",
        "r1bq1rk1/pp2bppp/2n1pn2/2Pp4/2P5/2NBPN2/PP3PPP/R1BQK2R w KQ - 1 8",
        "r1bq1rk1/pp2ppbp/2np1np1/1B6/3PP3/2N2N2/PP3PPP/R1BQ1RK1 w - - 2 9",
        "rnbq1rk1/ppp2pbp/3p1np1/4p3/2PP4/2N1P1P1/PP3PBP/R1BQK1NR w KQ - 0 7",
        "8/3k4/8/3P4/8/8/5P2/4K3 w - - 0 1",
        "r7/8/4k3/8/8/8/8/R3K3 w - - 0 1",
        "6k1/8/6K1/8/8/8/8/7Q w - - 0 1",
        "8/8/8/2k5/2P5/8/8/4K3 w - - 0 1",
        "2b4k/8/8/3p4/3P4/8/8/2B1K3 w - - 0 1",
        "3b3k/8/8/3p4/3P4/8/8/2B1K3 w - - 0 1",
        "8/5k2/3p4/1p1Pp2p/pP2Pp1P/P4PP1/8/4K2R w K - 0 1",
        "8/5k2/3p4/1p1Pp2p/pP2Pp1P/P4PP1/8/4K3 w - - 0 1",
        "4q1k1/5ppp/8/8/8/8/5PPP/4Q1K1 w - - 0 1",
        "8/8/1p3k2/1Pp5/P1P5/8/6K1/8 w - - 0 1",
        "8/5k2/3p1p2/3n1P2/3N1P2/8/5K2/8 w - - 0 1",
        "rnb2rk1/pp1bppbp/2n2np1/8/3PP3/2N2N2/PP3PPP/R1BQ1RK1 w - - 0 1",
        "8/2k3b1/8/3p4/3P4/8/2B1K3/8 w - - 0 1",
        "2rr1k1r/pp1bppbp/2n2np1/q7/3PP3/2N2N2/PP3PPP/R1BQ1RK1 w - - 0 1",
        "6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1",
    };
    long long totNodes = 0, totEligCap = 0, totPruneCap = 0, totEligQ = 0, totPruneQ = 0;
    // Replicate gm.cpp bench exactly (TT+history cleared per position,
    // killers persist across positions) so OFF totals match bench12.
    maxDepth = 12; softMs = hardMs = 1LL << 30;
    optSeePrune = master; optSeePruneQuiet = quiet;
    optSeeCapSlope = 70; optSeeCapDepth = 3; optSeeQuietSlope = 20; optSeeQuietDepth = 3;
    optStagedPick = 1; optCounterMove = 0; optIIR = 0;
    int bidx = 0;
    for (auto fen : BENCH) {
        fill(tt.begin(), tt.end(), TTE{0, 0, 0, 0, 0}); memset(history, 0, sizeof history);
        Pos p; setFen(p, fen);
        histN = 1; histKeys[0] = p.key;
        stopFlag = false;
        t0 = chrono::steady_clock::now(); nodes = 0;
        long long eC0 = seeEligibleCap, pC0 = seePrunedCap, eQ0 = seeEligibleQuiet, pQ0 = seePrunedQuiet;
        printf("bench-seeprune pos %d start fen=%s\n", bidx, fen); fflush(stdout);
        think(p, true);
        printf("bench-seeprune pos %d done nodes=%lld\n", bidx, nodes); fflush(stdout);
        bidx++;
        totEligCap += seeEligibleCap - eC0; totPruneCap += seePrunedCap - pC0;
        totEligQ += seeEligibleQuiet - eQ0; totPruneQ += seePrunedQuiet - pQ0;
        totNodes += nodes;
    }
    printf("bench-seeprune master=%d quiet=%d total-nodes %lld eligibleCap %lld prunedCap %lld eligibleQuiet %lld prunedQuiet %lld\n",
           master, quiet, totNodes, totEligCap, totPruneCap, totEligQ, totPruneQ);
    return 0;
}

int main(int argc, char **argv) {
    initAll();
    for (int d = 1; d < 64; d++)
        for (int m = 1; m < 64; m++)
            lmrT[d][m] = (int)(0.75 + log((double)d) * log((double)m) / 2.25);
    ttResize(128);
    if (argc > 1 && !strcmp(argv[1], "bench")) {
        int master = argc > 2 ? atoi(argv[2]) : 0;
        int quiet = argc > 3 ? atoi(argv[3]) : 0;
        return benchMain(master, quiet);
    }

    // ---- (i) threshold units: margins scale with depth, strict '<', caps.
    bool tPass = true;
    tPass &= seeCapMargin(1, 70) == 70 && seeCapMargin(2, 70) == 140 && seeCapMargin(3, 70) == 210;
    tPass &= !seeCapPrune(-70, 1, 70, 3) && seeCapPrune(-71, 1, 70, 3);      // strict at depth 1
    tPass &= !seeCapPrune(-210, 3, 70, 3) && seeCapPrune(-211, 3, 70, 3);    // strict at depth 3
    tPass &= !seeCapPrune(-100000, 4, 70, 3);                                // depth cap (B1: depth <= cap)
    tPass &= seeQuietMargin(1, 20) == 20 && seeQuietMargin(2, 20) == 80 && seeQuietMargin(3, 20) == 180;
    tPass &= !seeQuietPrune(-80, 2, 20, 3) && seeQuietPrune(-81, 2, 20, 3);  // strict, quadratic
    tPass &= !seeQuietPrune(-100000, 3, 20, 3);                              // B2: depth < cap (spec literal)
    printf("seeprune-thresholds: %s (capMargins d1/2/3=%d/%d/%d quietMargins=%d/%d/%d)\n",
           tPass ? "PASS" : "FAIL", seeCapMargin(1, 70), seeCapMargin(2, 70), seeCapMargin(3, 70),
           seeQuietMargin(1, 20), seeQuietMargin(2, 20), seeQuietMargin(3, 20));

    // ---- (ii-a) B1 behaviour: Qxd5 (SEE=-800, margin -210 @d3) after a good
    // capture bxa7 (SEE=+100) has been searched first (legal>1 at the bad cap).
    const char *fenB1 = "7k/p7/1P2p3/3p4/8/8/8/3Q2K1 w - - 0 1"; // Kh8: pawn e6 NOT pinned (Qd5-g8 diagonal misses king)
    Pos p1; setFen(p1, fenB1);
    int badCap = parseMove(p1, "d1d5"), goodCap = parseMove(p1, "b6a7");
    int seeBad = seeMove(p1, badCap), seeGood = seeMove(p1, goodCap);
    int deeperBad = childValue(p1, badCap, 3), deeperGood = childValue(p1, goodCap, 3);
    printf("evidence B1 seeMove(bad)=%d seeMove(good)=%d deeperValue(bad)=%d deeperValue(good)=%d\n",
           seeBad, seeGood, deeperBad, deeperGood);
    resetSearchGlobals(); optSeePrune = 1;
    Pos pb1 = p1;
    auto onB1 = runZeroWindow(pb1, 3);
    long long prunedB1 = seePrunedCap, eligB1 = seeEligibleCap;
    resetSearchGlobals(); // spin OFF
    Pos pb1off = p1;
    auto offB1 = runZeroWindow(pb1off, 3);
    long long offPrunedB1 = seePrunedCap;
    bool b1Pass = seeBad == -800 && seeGood == 100 && deeperBad < deeperGood &&
                  prunedB1 >= 1 && offPrunedB1 == 0 && onB1.second < offB1.second;
    printf("seeprune-b1-behaviour: %s (seeBad=%d prunedCap=%lld/%lld nodes ON=%lld OFF=%lld scores ON=%d OFF=%d)\n",
           b1Pass ? "PASS" : "FAIL", seeBad, prunedB1, eligB1, onB1.second, offB1.second, onB1.first, offB1.first);

    // ---- (ii-b) B2 behaviour, first the seeQuietMove units on a queen
    // hang (Qe2e4 to pawn d5: -900 undefended, -800 defended by pawn f3,
    // 0 on a safe king move), then the behavioural search on a tiny knight
    // position: Ne2d4 hangs the knight to pawn c5 (quiet SEE=-320, margin
    // -80 @d2). History seeds Ne2c1 first, Nd4 second; knight+king have
    // few legal moves so the target is reliably reached at the root.
    Pos p2q; setFen(p2q, "7k/8/8/3p4/8/8/4Q3/6K1 w - - 0 1");
    int seeHangQ = seeQuietMove(p2q, parseMove(p2q, "e2e4"));
    int seeSafeQ = seeQuietMove(p2q, parseMove(p2q, "g1h1"));
    Pos p2def; setFen(p2def, "7k/8/8/3p4/8/5P2/4Q3/6K1 w - - 0 1"); // pawn f3 defends e4
    int seeDefQ = seeQuietMove(p2def, parseMove(p2def, "e2e4"));
    Pos p2; setFen(p2, "7k/8/8/2p5/8/8/4N3/6K1 w - - 0 1");
    int hangQ = parseMove(p2, "e2d4"), safeKing = parseMove(p2, "e2c1");
    int seeHang = seeQuietMove(p2, hangQ), seeSafe = seeQuietMove(p2, safeKing);
    int deeperHang = childValue(p2, hangQ, 2), deeperSafe = childValue(p2, safeKing, 2);
    printf("evidence B2 seeQuiet(queenHang)=%d seeQuiet(safeK)=%d seeQuiet(queenDefended)=%d seeQuiet(knightHang)=%d seeQuiet(knightSafe)=%d deeperValue(hang)=%d deeperValue(safe)=%d\n",
           seeHangQ, seeSafeQ, seeDefQ, seeHang, seeSafe, deeperHang, deeperSafe);
    auto runB2 = [&](int master, int quietOn) {
        resetSearchGlobals();
        optSeePrune = master; optSeePruneQuiet = quietOn;
        Pos p = p2;
        int mv[256], n = genMoves(p, mv, false);
        for (int i = 0; i < n; i++) history[WHITE][mfrom(mv[i])][mto(mv[i])] = -10000;
        if (safeKing) history[WHITE][mfrom(safeKing)][mto(safeKing)] = 10000;
        if (hangQ) history[WHITE][mfrom(hangQ)][mto(hangQ)] = 9000;
        auto r = runZeroWindow(p, 2, 200);
        int mv2[256], n2 = genMoves(p2, mv2, false), legal2 = 0;
        for (int i = 0; i < n2; i++) { Pos qq = p2; if (makeMove(qq, mv2[i])) legal2++; }
        printf("evidence B2 run master=%d quiet=%d score=%d nodes=%lld nodesGlobal=%lld prunedQuiet=%lld eligibleQuiet=%lld legalRoot=%d pv0=%s eval=%d\n",
               master, quietOn, r.first, r.second, nodes, seePrunedQuiet, seeEligibleQuiet, legal2,
               pvLen[0] > 0 ? moveStr(pvTable[0][0]).c_str() : "none", evaluate(p2));
        return r;
    };
    auto offB2 = runB2(0, 0);
    long long offPruneQ = seePrunedQuiet;
    auto masterOnlyB2 = runB2(1, 0);
    long long masterOnlyPruneQ = seePrunedQuiet;
    auto onB2 = runB2(1, 1);
    long long onPruneQ = seePrunedQuiet, onEligQ = seeEligibleQuiet;
    // Node totals net to zero here (the pruned quiet also does not increment
    // `quiets`, so LMP admits one extra later quiet); the observable prune
    // signal is the changed node score (hang move was OFF's fail-low best).
    bool b2Pass = seeHangQ == -900 && seeSafeQ == 0 && seeDefQ == -800 && seeHang == -320 && seeSafe == 0 &&
                  deeperHang < deeperSafe &&
                  offPruneQ == 0 && masterOnlyPruneQ == 0 && onPruneQ >= 1 && onB2.first != offB2.first && masterOnlyB2.first == offB2.first;
    printf("seeprune-b2-behaviour: %s (seeKnightHang=%d prunedQuiet=%lld/%lld masterOnlyPrunedQuiet=%lld scores ON=%d OFF=%d masterOnly=%d nodes ON=%lld OFF=%lld)\n",
           b2Pass ? "PASS" : "FAIL", seeHang, onPruneQ, onEligQ, masterOnlyPruneQ, onB2.first, offB2.first, masterOnlyB2.first, onB2.second, offB2.second);

    // ---- (iii) spin OFF identical path: repeat OFF B1 search, node/score equal, counters 0.
    resetSearchGlobals();
    Pos pb1off2 = p1;
    auto offB1b = runZeroWindow(pb1off2, 3);
    bool offPass = offB1b == offB1 && seePrunedCap == 0 && seePrunedQuiet == 0 &&
                   seeEligibleCap == 0 && seeEligibleQuiet == 0;
    printf("seeprune-off-identical: %s (off1 nodes=%lld score=%d off2 nodes=%lld score=%d counters cap=%lld/%lld quiet=%lld/%lld)\n",
           offPass ? "PASS" : "FAIL", offB1.second, offB1.first, offB1b.second, offB1b.first,
           seePrunedCap, seeEligibleCap, seePrunedQuiet, seeEligibleQuiet);

    bool all = tPass && b1Pass && b2Pass && offPass;
    printf("RESULT %s\n", all ? "PASS" : "FAIL");
    return all ? 0 : 1;
}
