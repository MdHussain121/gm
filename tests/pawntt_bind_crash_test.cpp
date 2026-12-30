// Regression test for B-SB-4 crash (0xC0000005):
// verifiedMateMove() running on a fresh std::thread (before think()) must bind
// gmPawnTTPtr instead of dereferencing nullptr inside evaluate().
#define main gm_engine_main_unused
#include "../gm.cpp"
#undef main

#include <cassert>
#include <thread>

int main() {
    initAll();
    for (int d = 1; d < 64; d++)
        for (int m = 1; m < 64; m++)
            lmrT[d][m] = (int)(0.75 + log((double)d) * log((double)m) / 2.25);
    ttResize(16);

    // Legal position with pawns so evaluate() probes gmPawnTTPtr.
    Pos root;
    bool ok = parseFenStrict(root, "4k3/4p3/4P3/8/8/8/4Q3/4K2R w - - 0 1");
    assert(ok);
    int m0 = parseMove(root, "e2h5");
    Pos p1 = root;
    assert(m0 && makeMove(p1, m0));
    int m1 = parseMove(p1, "e8d8");
    Pos p2 = p1;
    assert(m1 && makeMove(p2, m1));
    int m2 = parseMove(p2, "h5h8");
    assert(m2);

    // Seed winning mate state matching verifiedMateMove() preconditions.
    lastMateRootPos = root;
    lastMateRootKey = root.key;
    lastMatePV[0] = m0;
    lastMatePV[1] = m1;
    lastMatePV[2] = m2;
    lastMatePVLen = 3;
    lastMateScore = MATE - 5; // mate in 3 -> remaining = 3
    lastMateValid = true;
    optInstantVerifyNodes = 200000;
    hardMs = softMs = 5000;
    stopFlag = false;
    ponderRelease = false;

    int mm = 0;
    bool threadBoundOk = false;
    // Run on a brand-new thread where thread_local gmPawnTTPtr starts nullptr.
    std::thread t([&]() {
        assert(gmPawnTTPtr == nullptr);
        (void)verifiedMateMove(p2, mm);
        threadBoundOk = (gmPawnTTPtr == mainTD.pawnTT);
    });
    t.join();

    if (!threadBoundOk) {
        printf("FAIL pawntt-bind-crash: gmPawnTTPtr not bound on fresh thread\n");
        return 1;
    }
    printf("PASS pawntt-bind-crash: verifiedMateMove bound gmPawnTTPtr cleanly (mateMoves=%d)\n", mm);
    return 0;
}
