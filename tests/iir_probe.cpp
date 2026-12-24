// White-box IIR gating probes (R12, spec05 Item B corrected PV-tier gating).
// Pattern follows tests/qsearch_probe.cpp: #include "../gm.cpp" with main
// renamed, drive engine internals directly.
// Marker lines are parsed by suite_probes() in tests/run_tests.py:
//   iir-gating-helper: PASS|FAIL ...
//   iir-gating-behaviour: PASS|FAIL ...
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
    ttClear();
    histN = 0;
}

// One isolated search() call at the given ply/window. Behavioural cases set
// optIIRDepth == call depth so only the node under test can reach the
// threshold (descendants search at depth-1, below it) -- except the in-check
// case, which sets the threshold one higher to absorb the chk depth++.
struct SearchOut { int score; long long nodes; };
static SearchOut runSearch(const string &fen, int depth, int alpha, int beta, int ply,
                           bool iirOn, int iirDepth, bool plantTtMove) {
    Pos p; setFen(p, fen);
    resetSearchGlobals();
    histN = 1; histKeys[0] = p.key;
    if (plantTtMove) {
        int mv[256], n = genMoves(p, mv, false), legal = 0;
        for (int i = 0; i < n && !legal; i++) { Pos q = p; if (makeMove(q, mv[i])) legal = mv[i]; }
        TTE &e = tt[p.key & ttMask];
        uint64_t nd = packTTData(legal, 0, 100, T_EXACT);
        e.keyXor.store(p.key ^ nd, memory_order_relaxed);
        e.data.store(nd, memory_order_relaxed);
    }
    optIIR = iirOn ? 1 : 0;
    optIIRDepth = iirDepth;
    optIIRNonPV = 1; // deprecated-inert: must not change any outcome below
    int s = search(p, depth, alpha, beta, ply, false);
    SearchOut o{s, nodes};
    printf("evidence search(fen=%.24s ply=%d depth=%d a=%d b=%d iir=%d thr=%d tt=%d) score=%d nodes=%lld\n",
           fen.c_str(), ply, depth, alpha, beta, iirOn ? 1 : 0, iirDepth, plantTtMove ? 1 : 0, s, nodes);
    return o;
}

int main() {
    initAll();
    for (int d = 1; d < 64; d++)
        for (int m = 1; m < 64; m++)
            lmrT[d][m] = (int)(0.75 + log((double)d) * log((double)m) / 2.25);
    ttResize(128);

    // ---- Helper all-combos: fire iff enabled && pv && ttMove==0 && !chk &&
    //      ply>0 && depth>=minDepth (spec05 5B.1 + 5B.3 ply/root exclusion).
    int checked = 0, mismatches = 0;
    const int ttMoves[2] = {0, 12345};
    const int plys[3] = {0, 1, 2};
    const int depths[3] = {5, 6, 7}; // minDepth-1, minDepth, minDepth+1
    for (int en = 0; en <= 1; en++)
        for (int pv = 0; pv <= 1; pv++)
            for (int t = 0; t < 2; t++)
                for (int chk = 0; chk <= 1; chk++)
                    for (int pi = 0; pi < 3; pi++)
                        for (int di = 0; di < 3; di++) {
                            bool got = iirEligible(en, pv, ttMoves[t], chk, depths[di], plys[pi], 6);
                            bool exp = en && pv && ttMoves[t] == 0 && !chk && plys[pi] > 0 && depths[di] >= 6;
                            checked++;
                            if (got != exp) mismatches++;
                        }
    bool helperPass = checked == 2 * 2 * 2 * 2 * 3 * 3 && mismatches == 0;
    printf("iir-gating-helper: %s (checked=%d mismatches=%d minDepth=6)\n",
           helperPass ? "PASS" : "FAIL", checked, mismatches);

    // ---- Behavioural via real search(). Only the top node can fire (see above).
    const string START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
    const string CHK_FEN = "4r2k/8/8/8/8/8/8/4K3 w - - 0 1"; // Re8+ down the e-file on Ke1
    // A: PV, ply>0, no TT move, depth>=thr: ON reduces -> strictly fewer nodes.
    SearchOut pvOff = runSearch(START_FEN, 6, -INF, INF, 1, false, 6, false);
    SearchOut pvOn = runSearch(START_FEN, 6, -INF, INF, 1, true, 6, false);
    bool caseA = pvOn.nodes < pvOff.nodes;
    // B: non-PV (zero window), ply>0, no TT move, IIRNonPV=1: ON == OFF exactly
    //    (proves the deprecated spin cannot restore the collapsed variant).
    SearchOut npvOff = runSearch(START_FEN, 6, 0, 1, 1, false, 6, false);
    SearchOut npvOn = runSearch(START_FEN, 6, 0, 1, 1, true, 6, false);
    bool caseB = npvOn.nodes == npvOff.nodes && npvOn.score == npvOff.score;
    // C: PV at ply==0 (root exclusion, spec05 5B.3): ON == OFF exactly.
    SearchOut rootOff = runSearch(START_FEN, 6, -INF, INF, 0, false, 6, false);
    SearchOut rootOn = runSearch(START_FEN, 6, -INF, INF, 0, true, 6, false);
    bool caseC = rootOn.nodes == rootOff.nodes && rootOn.score == rootOff.score;
    // D: PV, ply>0, planted TT move: ON == OFF exactly (no fire with a table move).
    SearchOut ttOff = runSearch(START_FEN, 6, -INF, INF, 1, false, 6, true);
    SearchOut ttOn = runSearch(START_FEN, 6, -INF, INF, 1, true, 6, true);
    bool caseD = ttOn.nodes == ttOff.nodes && ttOn.score == ttOff.score;
    // E: PV, ply>0, in check (thr=7 absorbs the chk depth++ 6->7): ON == OFF.
    SearchOut chkOff = runSearch(CHK_FEN, 6, -INF, INF, 1, false, 7, false);
    SearchOut chkOn = runSearch(CHK_FEN, 6, -INF, INF, 1, true, 7, false);
    bool caseE = chkOn.nodes == chkOff.nodes && chkOn.score == chkOff.score;

    bool behPass = caseA && caseB && caseC && caseD && caseE;
    printf("iir-gating-behaviour: %s (pvOn=%lld pvOff=%lld nonPvOn=%lld nonPvOff=%lld rootOn=%lld rootOff=%lld ttOn=%lld ttOff=%lld chkOn=%lld chkOff=%lld cases A=%d B=%d C=%d D=%d E=%d)\n",
           behPass ? "PASS" : "FAIL", pvOn.nodes, pvOff.nodes, npvOn.nodes, npvOff.nodes,
           rootOn.nodes, rootOff.nodes, ttOn.nodes, ttOff.nodes, chkOn.nodes, chkOff.nodes,
           caseA ? 1 : 0, caseB ? 1 : 0, caseC ? 1 : 0, caseD ? 1 : 0, caseE ? 1 : 0);

    printf("RESULT %s\n", (helperPass && behPass) ? "PASS" : "FAIL");
    return (helperPass && behPass) ? 0 : 1;
}
