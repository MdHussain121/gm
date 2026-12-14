// White-box qsearch probes (Phase-1 Step 1a regression cases F2 + F10).
// Pattern follows tests/zobrist_test.cpp / tests/eval_audit.cpp:
// #include "../gm.cpp" with main renamed, drive engine internals directly.
// Marker lines are parsed by suite_probes() in tests/run_tests.py:
//   qsearch-halfmove-draw: PASS|FAIL ...
//   qsearch-knightpromo-mate: PASS|FAIL ...
// Exit code 0 iff both cases pass.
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
}

static int qsearchFen(const string &fen, int ply) {
    Pos p; setFen(p, fen);
    resetSearchGlobals();
    histN = 1; histKeys[0] = p.key;
    int chk = inCheckP(p) ? 1 : 0;
    int r = qsearch(p, -INF, INF, ply, chk);
    printf("evidence qsearch(ply=%d, chk=%d, half=%d) = %d fen=%s\n", ply, chk, p.half, r, fen.c_str());
    return r;
}

int main() {
    initAll();
    for (int d = 1; d < 64; d++)
        for (int m = 1; m < 64; m++)
            lmrT[d][m] = (int)(0.75 + log((double)d) * log((double)m) / 2.25);
    ttResize(128);

    // ---- F2: qsearch must score halfmove>=100 descendants as draw 0,
    //      but a position that is actually mate at half=100 must stay mate.
    // A: report §3 repro. search(ply>0) returns 0 here; qsearch must agree.
    int a = qsearchFen("k7/8/8/8/4N3/8/8/4K2R b - - 100 60", 1);
    // B: in check at half=99; every legal evasion is a quiet king move to
    //    half=100, so the qsearch value must be the draw score 0.
    int b = qsearchFen("k7/8/8/8/8/8/8/R3K3 b - - 99 60", 1);
    // Guard: black is checkmated (Qe8# back rank) with half=100.
    // A blind "return 0 at qsearch entry" fix fails this sub-check.
    int g = qsearchFen("4Q1k1/5ppp/8/8/8/8/8/6K1 b - - 100 50", 1);
    bool f2pass = (a == 0) && (b == 0) && (g == -MATE + 1);
    printf("qsearch-halfmove-draw: %s (half100=%d half99evasion=%d matedAt100=%d expected=0,0,%d)\n",
           f2pass ? "PASS" : "FAIL", a, b, g, -MATE + 1);

    // ---- F10: qsearch (captures mode) generates queen promotions only.
    // Position (python-chess verified): b7b8=N is checkmate, b7b8=Q is not.
    // Main search handles underpromotion (search depth1 finds mate), but
    // qsearch at the horizon only sees b7b8=Q and misevaluates.
    const char *rootFen = "8/pP6/k1K5/b7/8/8/8/8 w - - 0 1";
    {
        Pos p; setFen(p, rootFen);
        int mv[MAXGENMOVES], n = genMoves(p, mv, true);
        printf("evidence F10 caps-mode genMoves n=%d chk=%d:", n, inCheckP(p) ? 1 : 0);
        for (int i = 0; i < n; i++) printf(" %s(promo=%d)", moveStr(mv[i]).c_str(), mpromo(mv[i]));
        printf("\n");
    }
    int root = qsearchFen(rootFen, 1);
    int afterN = qsearchFen("1N6/p7/k1K5/b7/8/8/8/8 b - - 0 1", 2); // guard: mate
    int afterQ = qsearchFen("1Q6/p7/k1K5/b7/8/8/8/8 b - - 0 1", 2); // guard: not mate
    bool guardN = afterN <= -30000;
    bool guardQ = afterQ > -30000 && afterQ < 0;
    bool f10pass = (root >= 30000) && guardN && guardQ;
    printf("qsearch-knightpromo-mate: %s (root qsearch=%d expected>=30000 mate-ish; afterN=%d afterQ=%d guards N-mate=%d Q-notmate=%d)\n",
           f10pass ? "PASS" : "FAIL", root, afterN, afterQ, guardN ? 1 : 0, guardQ ? 1 : 0);

    printf("RESULT %s\n", (f2pass && f10pass) ? "PASS" : "FAIL");
    return (f2pass && f10pass) ? 0 : 1;
}
