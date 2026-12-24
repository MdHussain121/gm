// White-box probes for F12: ttResize() allocation-failure path (src/search.h).
// Pattern follows tests/qsearch_probe.cpp: #include "../gm.cpp" with main
// renamed, drive engine internals directly.
// Markers parsed by suite_probes() in tests/run_tests.py:
//   hash-absurd-keeps-old: PASS|FAIL ...
//   hash-shrink-restore: PASS|FAIL ...
// Exit code 0 iff both cases pass.
//
// Why this probe exists (housekeeping, round-2 Phase 0): the UCI-level fuzz
// case formerly sent `setoption name Hash value 999999999`, which the engine
// clamps to 4096 MB and really allocates (~4 GiB) just to prove the clamp.
// The redesigned UCI case (tests/run_tests.py, "hash-large-1024-responsive")
// uses a survivable Hash 1024 and asserts responsiveness only. The actual
// F12 failure path -- build-then-swap keeps the OLD tt/ttMask when the new
// allocation throws -- is proven here without any large allocation:
// ttResize((size_t)1<<42) asks the allocator for an entry count far beyond
// vector's max_size(); the vector constructor refuses instantly
// (length_error/bad_alloc) and ttResize must leave the previous table, its
// sentinel contents, and ttMask untouched, with search still working.
//
// What is NOT covered here (stated honestly): the UCI-string clamp to
// exactly [1,4096] in src/uci.h (clampOpt(v, 1, 4096) on the Hash
// setoption) is verified by code inspection only -- no test allocates the
// clamped 4096 MB table to observe it. No test in the suite allocates
// more than ~1 GiB (Hash 1024 UCI case is the largest).
#define main gm_engine_main_unused
#include "../gm.cpp"
#undef main

static void resetGlobalsKeepTT() {
    stopFlag = false;
    nodes = 0;
    softMs = hardMs = 1LL << 60;
    nodeLimit = 0;
    t0 = chrono::steady_clock::now();
    memset(killers, 0, sizeof killers);
    memset(history, 0, sizeof history);
    memset(counterMove, 0, sizeof counterMove);
    memset(pvTable, 0, sizeof pvTable);
    memset(pvLen, 0, sizeof pvLen);
    histN = 0;
    // NOTE: tt intentionally NOT cleared -- callers check table contents.
}

static bool ttConsistent() {
    size_t n = tt.size();
    return n >= 1 && (n & (n - 1)) == 0 && ttMask == (U64)(n - 1);
}

// Run a small search from startpos; PASS iff it produces a legal bestmove.
static bool searchOk(const char *label, int depth) {
    Pos root;
    setFen(root, "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1");
    resetGlobalsKeepTT();
    histN = 1; histKeys[0] = root.key;
    nodes = 0;
    int s = search(root, depth, -INF, INF, 0, false);
    int best = pvLen[0] > 0 ? pvTable[0][0] : 0;
    bool legal = false;
    if (best) {
        int mv[MAXGENMOVES], n = genMoves(root, mv, false);
        for (int i = 0; i < n; i++) if (mv[i] == best) { Pos q = root; legal = makeMove(q, mv[i]); break; }
    }
    printf("evidence %s depth=%d score=%d best=%s legal=%d nodes=%lld ttSize=%zu ttMask=%llu\n",
           label, depth, s, best ? moveStr(best).c_str() : "none", legal ? 1 : 0,
           nodes, tt.size(), (unsigned long long)ttMask);
    return legal && nodes > 0 && ttConsistent();
}

int main() {
    initAll();
    for (int d = 1; d < 64; d++)
        for (int m = 1; m < 64; m++)
            lmrT[d][m] = (int)(0.75 + log((double)d) * log((double)m) / 2.25);
    ttResize(128);
    printf("evidence sizeof(TTE)=%zu ttSize128=%zu ttMask128=%llu (128 MiB table)\n",
           sizeof(TTE), tt.size(), (unsigned long long)ttMask);
    bool baselineOk = ttConsistent() && tt.size() * sizeof(TTE) <= (size_t)128 * 1024 * 1024 * 2;
    size_t size128 = tt.size();
    U64 mask128 = ttMask;

    // Sentinel entry in the 128 MiB table: proves keep-old, not just sizes.
    size_t sidx = 12345 % tt.size();
    const U64 SENT_KEY = 0xDEADBEEFCAFEBABEULL;
    uint64_t sentData = packTTData(123456, 777, 9, T_EXACT);
    tt[sidx].keyXor.store(SENT_KEY ^ sentData, memory_order_relaxed);
    tt[sidx].data.store(sentData, memory_order_relaxed);

    // ---- F12 failure path: absurd size, allocator refuses instantly ----
    auto tStart = chrono::steady_clock::now();
    ttResize((size_t)1 << 42); // 4 PiB requested; vector must refuse, no big touch
    long long absurdMs = chrono::duration_cast<chrono::milliseconds>(
        chrono::steady_clock::now() - tStart).count();
    bool sizeSame = tt.size() == size128;
    bool maskSame = ttMask == mask128;
    uint64_t sd = tt[sidx].data.load(memory_order_relaxed);
    uint64_t sk = tt[sidx].keyXor.load(memory_order_relaxed) ^ sd;
    int sm; int16_t ss; int8_t sdep; uint8_t sf;
    unpackTTData(sd, sm, ss, sdep, sf);
    bool sentinelOk = sk == SENT_KEY && sm == 123456 &&
                      ss == 777 && sdep == 9 && sf == T_EXACT;
    bool search1 = searchOk("after-absurd-resize", 3);
    bool absurdPass = baselineOk && sizeSame && maskSame && sentinelOk && search1 &&
                      absurdMs < 10000 && ttConsistent();
    printf("hash-absurd-keeps-old: %s (absurdMs=%lld sizeSame=%d maskSame=%d sentinelKept=%d searchOk=%d ttSize=%zu ttMask=%llu; expected: instant refuse, old 128MiB table+sentinel intact, search legal)\n",
           absurdPass ? "PASS" : "FAIL", absurdMs, sizeSame ? 1 : 0, maskSame ? 1 : 0,
           sentinelOk ? 1 : 0, search1 ? 1 : 0, tt.size(), (unsigned long long)ttMask);

    // ---- Shrink to minimum, then restore ----
    ttResize(1);
    bool shrinkOk = ttConsistent() && tt.size() < size128 &&
                    tt.size() * sizeof(TTE) <= (size_t)1024 * 1024;
    bool search2 = searchOk("after-shrink-1MiB", 2);
    ttResize(128);
    uint64_t rd = tt[sidx].data.load(memory_order_relaxed);
    uint64_t rk = tt[sidx].keyXor.load(memory_order_relaxed) ^ rd;
    int rm; int16_t rs; int8_t rdep; uint8_t rf;
    unpackTTData(rd, rm, rs, rdep, rf);
    bool restoreOk = ttConsistent() && tt.size() == size128 && ttMask == mask128 &&
                     rk == 0 && rm == 0;
    bool search3 = searchOk("after-restore-128", 3);
    bool shrinkPass = shrinkOk && search2 && restoreOk && search3;
    printf("hash-shrink-restore: %s (shrinkOk=%d searchAfterShrink=%d restoreOk=%d searchAfterRestore=%d ttSize=%zu ttMask=%llu; expected: 1MiB minimal table works, 128MiB restored fresh/zeroed, searches legal)\n",
           shrinkPass ? "PASS" : "FAIL", shrinkOk ? 1 : 0, search2 ? 1 : 0, restoreOk ? 1 : 0,
           search3 ? 1 : 0, tt.size(), (unsigned long long)ttMask);

    printf("RESULT %s\n", (absurdPass && shrinkPass) ? "PASS" : "FAIL");
    return (absurdPass && shrinkPass) ? 0 : 1;
}
