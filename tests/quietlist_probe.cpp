// White-box probe for F5: search()'s quietList[64] cap (src/search.h).
// A beta-cutoff by the 65th+ searched quiet gets no history bonus while the
// first 64 searched quiets are penalized. Black-box observation is limited to
// move-ordering/node-count side effects in later iterations, so this probe
// inspects history[] directly after a controlled cutoff search.
//
// Method (deterministic, self-calibrating):
//  1. Position has 72 legal moves, all quiets, no captures/promotions.
//  2. Score every child with a full-window qsearch (throwaway, history-free).
//  3. Seed history[] so search() explores quiets in ascending child-score
//     order, with the unique maximum-scoring quiet uniquely last (history 0).
//  4. Call search(depth=1, alpha=-INF, beta=maxChildScore) at a PV window
//     (beta-alpha>1 disables LMP/futility/RFP/null-move, so all 72 quiets
//     are searched in seeded order until the first score >= beta - which by
//     construction is the last quiet, index 71).
//  5. The cutoff move is read from pvTable[0][0]. PASS iff that move's
//     history increased (bonus applied). Before the fix it is not in
//     quietList[64], so its history is unchanged while quiets 0..63 are
//     penalized. INCONCLUSIVE (probe precondition broken) is reported
//     distinctly instead of a bug verdict.
// Marker parsed by suite_probes() in tests/run_tests.py:
//   quietlist-cutoff-bonus: PASS|FAIL|INCONCLUSIVE ...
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
    memset(pvTable, 0, sizeof pvTable);
    memset(pvLen, 0, sizeof pvLen);
    histN = 0;
}

int main() {
    initAll();
    for (int d = 1; d < 64; d++)
        for (int m = 1; m < 64; m++)
            lmrT[d][m] = (int)(0.75 + log((double)d) * log((double)m) / 2.25);
    ttResize(128);

    const char *fen = "4k3/8/8/8/8/8/QQQ5/4K2Q w - - 0 1"; // report §3 F5 position
    Pos root; setFen(root, fen);

    struct Item { int m; int score; };
    vector<Item> items;
    bool sawNonQuiet = false;
    {
        int mv[MAXGENMOVES], n = genMoves(root, mv, false);
        for (int i = 0; i < n; i++) {
            Pos qq = root;
            if (!makeMove(qq, mv[i])) continue;
            bool quiet = !(root.mb[mto(mv[i])] != EMPTY || (mv[i] & EPF) || mpromo(mv[i]));
            if (!quiet) sawNonQuiet = true;
            resetSearchGlobals();
            histN = 1; histKeys[0] = qq.key;
            int child = qsearch(qq, -INF, INF, 1); // opponent perspective
            items.push_back({mv[i], -child});
        }
    }
    sort(items.begin(), items.end(), [](const Item &a, const Item &b) { return a.score < b.score; });
    int nMax = 0;
    for (auto &it : items) if (it.score == items.back().score) nMax++;
    printf("evidence F5 legal=%zu nonquiet=%d scoreRange=%d..%d maxCount=%d\n",
           items.size(), sawNonQuiet ? 1 : 0,
           items.empty() ? 0 : items.front().score, items.empty() ? 0 : items.back().score, nMax);
    if (sawNonQuiet || items.size() <= 64 || nMax != 1) {
        printf("quietlist-cutoff-bonus: INCONCLUSIVE (precondition: >64 quiets, unique max child score)\n");
        return 1;
    }

    int beta = items.back().score;
    resetSearchGlobals();
    for (size_t i = 0; i < items.size(); i++) {
        int h = (i + 1 == items.size()) ? 0 : (int)(items.size() - i) * 1000;
        history[WHITE][mfrom(items[i].m)][mto(items[i].m)] = h;
    }
    vector<int> before(items.size());
    for (size_t i = 0; i < items.size(); i++)
        before[i] = history[WHITE][mfrom(items[i].m)][mto(items[i].m)];
    histN = 1; histKeys[0] = root.key;

    int r = search(root, 1, -INF, beta, 0, false);
    int cutoff = pvLen[0] > 0 ? pvTable[0][0] : 0;
    int cidx = -1;
    for (size_t i = 0; i < items.size(); i++) if (items[i].m == cutoff) cidx = (int)i;
    int delta = 0;
    if (cidx >= 0) delta = history[WHITE][mfrom(cutoff)][mto(cutoff)] - before[cidx];
    printf("evidence F5 search r=%d beta=%d cutoff=%s idx=%d histDelta=%d nodes=%lld\n",
           r, beta, cutoff ? moveStr(cutoff).c_str() : "none", cidx, delta, nodes);
    if (cidx < 64 || r < beta) { // cutoff did not land past the 64-cap: probe cannot judge F5
        printf("quietlist-cutoff-bonus: INCONCLUSIVE (cutoff idx=%d r=%d beta=%d)\n", cidx, r, beta);
        return 1;
    }
    bool pass = delta > 0;
    printf("quietlist-cutoff-bonus: %s (cutoff searched #%d, history delta=%d, expected >0)\n",
           pass ? "PASS" : "FAIL", cidx + 1, delta);
    return pass ? 0 : 1;
}
