// GM-class chess engine in C++17 -- thin unity-build root (Section 8).
// All engine code lives in src/*.h unity headers, included exactly once in
// dependency order below, so this file is a single translation unit exactly
// as the pre-split gm.cpp was (tests/gm_pre_s8.cpp, byte-identical backup).
// White-box tests (#include "../gm.cpp" with main renamed) keep working:
// the include chain is relative to this file's directory.
// To build: see README.md / Makefile / CMakeLists.txt.
#include "src/types.h"
#include "src/bitboards.h"
#include "src/position.h"
#include "src/book.h"
#include "src/syzygy.h"
#include "src/eval.h"
#include "src/search.h"
#include "src/uci.h"

// initAll() wrapper (Section 8 split): calls the two extracted init halves in
// their original order. Name/signature preserved for white-box tests.
static void initAll() {
    initBitboards();
    initEvalTables();
}

int main(int argc, char **argv) {
    initAll();
    for (int d = 1; d < 64; d++) for (int m = 1; m < 64; m++) lmrT[d][m] = (int)(0.75 + log((double)d) * log((double)m) / 2.25);
    ttResize(128);
    // TEST-ONLY (Section 2 harness): "divide <depth> [fen]" prints per-root-move
    // subtree counts + Total, mirroring classic perft divide. No engine logic touched.
    if (argc > 1 && !strcmp(argv[1], "divide")) {
        Pos p; setFen(p, argc > 3 ? argv[3] : START);
        int d = argc > 2 ? atoi(argv[2]) : 5;
        U64 total = 0;
        if (d >= 1) {
            int mv[MAXGENMOVES], n = genMoves(p, mv, false);
            for (int i = 0; i < n; i++) { Pos q = p; if (makeMove(q, mv[i])) { U64 c = perft(q, d - 1); printf("%s %llu\n", moveStr(mv[i]).c_str(), (unsigned long long)c); total += c; } }
        }
        printf("Total %llu\n", (unsigned long long)total);
        return 0;
    }
    // PERF BENCH (Section 5): gm bench [depth=12] [maxpos=0=all]. Fixed 33-position suite,
    // one process (startup incl. magic init amortized), TT+history cleared between positions
    // (ucinewgame-equivalent) so results are order-independent. Signature = FNV-1a64 over
    // (nodes, bestmove) per position; MUST be identical across behaviour-preserving changes.
    // Positions in order: startpos, kiwipete, CPW3, CPW4, CPW5, CPW6 (CPW 1-6 perft set),
    // e4 (after 1.e4), sicilian-najdorf, ruy-lopez, italian(in-check), french, caro-kann,
    // qgd, kings-indian, english, iqp(Isolated QP), hedgehog, fianchetto-kid,
    // kpk, krp-vs-kr, kq-vs-k, kpk-rookpawn, opp-bishops, same-bishops, rook-ending,
    // pawn-ending, kq-vs-kq, passed-pawns, knight-ending, queenless-mid, bishop-pair-end,
    // tactical-cpw-like, endgame-rooks. All legal (kings present); opening FENs reached by
    // standard move sequences from startpos, verified STATUS_VALID via python-chess.
    if (argc > 1 && !strcmp(argv[1], "bench")) {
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
        int depth = argc > 2 ? atoi(argv[2]) : 12;
        int maxpos = argc > 3 ? atoi(argv[3]) : 0;
        int npos = (int)(sizeof(BENCH) / sizeof(BENCH[0]));
        if (maxpos > 0 && maxpos < npos) npos = maxpos;
        U64 hash = 1469598103934665603ULL;
        long long totNodes = 0, totMs = 0;
        maxDepth = depth; softMs = hardMs = 1LL << 30;
        for (int i = 0; i < npos; i++) {
            fill(tt.begin(), tt.end(), TTE{0, 0, 0, 0, 0}); memset(history, 0, sizeof history);
            Pos p; setFen(p, BENCH[i]);
            histN = 1; histKeys[0] = p.key;
            stopFlag = false; // S7: caller clears (see think()); never set under bench limits anyway
            auto bt0 = chrono::steady_clock::now();
            int bm = think(p, true);
            long long ms = (long long)chrono::duration_cast<chrono::milliseconds>(chrono::steady_clock::now() - bt0).count();
            totNodes += nodes; totMs += ms;
            string bms = bm ? moveStr(bm) : string("0000");
            printf("bench %d nodes %lld bestmove %s score %d ms %lld\n", i, nodes, bms.c_str(), thinkScore, ms); fflush(stdout);
            for (int b = 0; b < 8; b++) { hash ^= (U64)(((U64)nodes >> (8 * b)) & 0xff); hash *= 1099511628211ULL; }
            for (char c : bms) { hash ^= (U64)(unsigned char)c; hash *= 1099511628211ULL; }
            hash ^= 0xff; hash *= 1099511628211ULL;
        }
        printf("bench-signature %016llx total-nodes %lld total-ms %lld nps %lld positions %d depth %d\n",
               (unsigned long long)hash, totNodes, totMs, totMs ? totNodes * 1000 / totMs : 0, npos, depth);
        return 0;
    }
    if (argc > 1 && !strcmp(argv[1], "perft")) {
        Pos p; setFen(p, argc > 3 ? argv[3] : START);
        auto t = chrono::steady_clock::now();
        U64 r = perft(p, argc > 2 ? atoi(argv[2]) : 5);
        double s = chrono::duration<double>(chrono::steady_clock::now() - t).count();
        printf("perft = %llu  (%.2fs, %.1f Mnps)\n", (unsigned long long)r, s, r / s / 1e6);
        return 0;
    }
    if (argc > 1 && !strcmp(argv[1], "play")) { playMode(argc, argv); return 0; }
    uciLoop();
    return 0;
}
