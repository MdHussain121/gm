// Track A white-box regression test (correctness & UCI robustness).
// Covers the position.h helpers added/fixed by the audit:
//   - insufficientMaterial(): FIDE dead-position matrix (incl. multi-bishop
//     same-colour cases the eval shortcut does not cover; KNN/KNvKN not dead).
//   - parseFenStrict(): halfmove/fullmove huge-digit saturation + clamp
//     (Audit A UB fixes) -- intended board kept, p.half clamped to 1e6,
//     non-digit tokens still rejected.
//   - gameOver() (uci.h): insufficient-material draw declared in console play,
//     does not fire for KNN vs K (mate exists with cooperation).
// Build: same as zobrist_test.cpp (g++ -O2 -std=c++17 tests/audit_position_test.cpp tbprobe.o)
// Exit code 0 iff all checks PASS. Prints one PASS/FAIL line per check.
#define main gm_engine_main_unused
#include "../gm.cpp"
#undef main

static int failures = 0;
static void check(const char *cid, bool ok, const std::string &detail = "") {
    printf("[%s] %s %s\n", ok ? "PASS" : "FAIL", cid, detail.c_str());
    if (!ok) failures++;
}

int main() {
    initAll();

    struct Case { const char *cid; const char *fen; bool dead; };
    const Case cases[] = {
        {"KvK", "8/8/4k3/8/8/3K4/8/8 w - - 0 1", true},
        {"KBvK", "8/8/4k3/8/8/3KB3/8/8 w - - 0 1", true},
        {"KNvK", "8/8/4k3/8/8/3KN3/8/8 w - - 0 1", true},
        {"KBvKBsame1v1", "3b3k/8/8/8/8/8/8/2B1K3 w - - 0 1", true},
        {"KBBsamevK", "8/8/4k3/8/8/4B3/8/2B1K3 w - - 0 1", true},
        {"KBvKBBsame", "3b3k/8/8/8/8/4B3/8/2B1K3 w - - 0 1", true},
        {"KBBBsamevKBBsame", "3b3k/8/5b2/6B1/8/4B3/8/2B1K3 w - - 0 1", true}, // all bishops dark squares
        {"KNNvK", "8/8/4k3/8/8/3KNN2/8/8 w - - 0 1", false},
        {"KNvKN", "8/8/4k3/8/8/3KN3/8/4n3 w - - 0 1", false},
        {"KBvKN", "8/8/4k3/8/8/3KB3/8/4n3 w - - 0 1", false},
        {"KBvKBopp", "2b4k/8/8/8/8/8/8/2B1K3 w - - 0 1", false},
        {"KBBoppvK", "8/8/4k3/8/8/5B2/8/2B1K3 w - - 0 1", false}, // Bc1 dark + Bf3 light
        {"KBvKP", "8/8/4k3/8/8/3KBP2/8/8 w - - 0 1", false},
        {"KvKR", "8/8/4k3/8/8/3K4/8/7r w - - 0 1", false},
    };
    for (auto &c : cases) {
        Pos p;
        bool ok = parseFenStrict(p, c.fen);
        bool got = ok && insufficientMaterial(p);
        check(c.cid, ok && got == c.dead,
              string("fen=") + c.fen + " parsed=" + (ok ? "1" : "0") +
              " dead=" + (got ? "1" : "0") + " expected=" + (c.dead ? "1" : "0"));
    }

    // Halfmove/fullmove magnitude saturation + clamp (Audit A UB fixes).
    {
        Pos p;
        bool ok = parseFenStrict(p, "8/8/4k3/8/8/3K4/8/3Q4 w - - 2147483647 1");
        check("halfmove-intmax-clamped", ok && p.half == 1000000 && p.mb[3] == WHITE * 6 + QUEEN,
              "ok=" + to_string(ok) + " half=" + to_string(p.half));
        Pos p2;
        bool ok2 = parseFenStrict(p2, "8/8/4k3/8/8/3K4/8/3Q4 w - - 9999999999 1");
        check("halfmove-huge-clamped", ok2 && p2.half == 1000000 && p2.mb[3] == WHITE * 6 + QUEEN,
              "ok=" + to_string(ok2) + " half=" + to_string(p2.half));
        Pos p3;
        bool ok3 = parseFenStrict(p3, "8/8/4k3/8/8/3K4/8/3Q4 w - - 0 9999999999");
        check("fullmove-huge-accepted", ok3 && p3.mb[3] == WHITE * 6 + QUEEN,
              "ok=" + to_string(ok3));
        Pos p4;
        bool ok4 = parseFenStrict(p4, "8/8/4k3/8/8/3K4/8/3Q4 w - - abc def");
        check("halfmove-alpha-rejected", !ok4, "ok=" + to_string(ok4));
        Pos p5;
        bool ok5 = parseFenStrict(p5, "8/8/4k3/8/8/3K4/8/3Q4 w - - 37 42");
        check("halfmove-normal-preserved", ok5 && p5.half == 37, "half=" + to_string(p5.half));
    }

    // gameOver(): console-play adjudication (prints the draw line).
    {
        setFen(gamePos, "8/8/4k3/8/8/4B3/8/2B1K3 w - - 0 1"); // KBBsame vs K: dead
        resetHist();
        check("gameOver-insufficient", gameOver(gamePos), "");
        setFen(gamePos, "8/8/4k3/8/8/3KNN2/8/8 w - - 0 1"); // KNN vs K: not dead, moves exist
        resetHist();
        check("gameOver-knn-notdraw", !gameOver(gamePos), "");
    }

    printf("RESULT %s (%d failures)\n", failures ? "FAIL" : "PASS", failures);
    return failures ? 1 : 0;
}
