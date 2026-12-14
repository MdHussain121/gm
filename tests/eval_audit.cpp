// Section-4 white-box evaluation audit TU for gm.cpp.
// #includes engine with main renamed (same pattern as zobrist_test.cpp).
// Modes: symmetry | orient | phase | audit | eval | timing
#define main gm_engine_main_unused
#include "../gm.cpp"
#undef main

static string fenOf(const Pos &p) {
    string s;
    for (int r = 7; r >= 0; r--) {
        int empty = 0;
        for (int f = 0; f < 8; f++) {
            int pc = p.mb[r * 8 + f];
            if (pc == EMPTY) empty++;
            else { if (empty) { s += char('0' + empty); empty = 0; } s += "PNBRQKpnbrqk"[pc]; }
        }
        if (empty) s += char('0' + empty);
        if (r) s += '/';
    }
    s += (p.side == WHITE ? " w " : " b ");
    string cast;
    if (p.castle & 1) cast += 'K'; if (p.castle & 2) cast += 'Q';
    if (p.castle & 4) cast += 'k'; if (p.castle & 8) cast += 'q';
    s += cast.empty() ? "-" : cast; s += ' ';
    if (p.ep >= 0) { s += char('a' + (p.ep & 7)); s += char('1' + (p.ep >> 3)); } else s += '-';
    s += ' '; s += to_string(p.half); s += " 1";
    return s;
}
static string sqStr(int sq) { string s; s += char('a' + (sq & 7)); s += char('1' + (sq >> 3)); return s; }

// mirror ranks (sq^56), swap colours, swap side to move; castle bits and ep mirrored too
static Pos flipPos(const Pos &p) {
    Pos q; memset(&q, 0, sizeof q);
    for (int i = 0; i < 64; i++) q.mb[i] = EMPTY;
    for (int sq = 0; sq < 64; sq++) {
        int pc = p.mb[sq];
        if (pc == EMPTY) continue;
        int c = pc / 6, pt = pc % 6;
        addPiece(q, (c ^ 1) * 6 + pt, sq ^ 56);
    }
    q.side = p.side ^ 1;
    q.castle = ((p.castle & 1) ? 4 : 0) | ((p.castle & 2) ? 8 : 0) | ((p.castle & 4) ? 1 : 0) | ((p.castle & 8) ? 2 : 0);
    q.ep = p.ep >= 0 ? (p.ep ^ 56) : -1;
    q.half = p.half;
    q.all = q.occ[0] | q.occ[1];
    q.key ^= zCastle[q.castle];
    if (q.ep >= 0) q.key ^= zEp[q.ep & 7];
    if (q.side == BLACK) q.key ^= zSide;
    return q;
}
// white-perspective tapered score (evaluate minus tempo; valid when shortcut does not fire)
static int wpScore(const Pos &p) { int e = evaluate(p); return p.side == WHITE ? e - 10 : -(e - 10); }
static int evalFen(const string &fen) { Pos p; setFen(p, fen); return evaluate(p); }
static int phOf(const Pos &p) {
    static const int phInc[6] = {0, 1, 1, 2, 4, 0};
    int ph = 0;
    for (int pc = 0; pc < 12; pc++) ph += popcnt(p.bb[pc]) * phInc[pc % 6];
    return ph;
}
static void printEval(const char *label, const string &fen) {
    Pos p; setFen(p, fen);
    printf("%-28s eval=%5d wp=%5d ph=%d  %s\n", label, evaluate(p), wpScore(p), phOf(p), fen.c_str());
}

// ---------------------------------------------------------- symmetry
static long long symN = 0, symBad = 0;
static void symCheck(const Pos &p) {
    symN++;
    Pos q = flipPos(p);
    int a = evaluate(p), b = evaluate(q);
    if (a != b) {
        symBad++;
        if (symBad <= 5) printf("MISMATCH eval=%d flipped=%d fen=%s flippedfen=%s\n", a, b, fenOf(p).c_str(), fenOf(q).c_str());
    }
}
static int modeSymmetry(int nEach, unsigned long long seed) {
    mt19937_64 rng(seed);
    vector<string> starts = {
        START,
        "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
        "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1",
        "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1",
        "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8",
        "r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10",
    };
    // (i) random playouts: evaluate every position reached
    int legal[MAXGENMOVES];
    while (symN < nEach) {
        Pos p; setFen(p, starts[rng() % starts.size()]);
        for (int ply = 0; ply < 300 && symN < nEach; ply++) {
            symCheck(p);
            int n = 0, nn = genMoves(p, legal, false);
            for (int i = 0; i < nn; i++) { Pos t = p; if (makeMove(t, legal[i])) legal[n++] = legal[i]; }
            if (!n) break;
            // use a legal move for real (copy-make into p)
            Pos t = p; makeMove(t, legal[rng() % (unsigned)n]); p = t;
        }
    }
    long long playoutN = symN;
    // (ii) random material placements: legal kings (non-adjacent), pawns not on ranks 1/8
    long long target = symN + nEach;
    vector<int> sqs(64);
    while (symN < target) {
        for (int i = 0; i < 64; i++) sqs[i] = i;
        shuffle(sqs.begin(), sqs.end(), rng);
        int idx = 0;
        int wk = sqs[idx++];
        int bk = -1;
        while (idx < 64) { int cand = sqs[idx++]; if (!((kingAtt[wk] & bit(cand)) || cand == wk)) { bk = cand; break; } }
        if (bk < 0) continue;
        Pos p; memset(&p, 0, sizeof p);
        for (int i = 0; i < 64; i++) p.mb[i] = EMPTY;
        addPiece(p, KING, wk); addPiece(p, 6 + KING, bk);
        auto placePawn = [&](int c) {
            int cnt = (int)(rng() % 9);
            for (int k = 0; k < cnt && idx < 64; k++) {
                int s = sqs[idx++];
                int r = s >> 3;
                if (r == 0 || r == 7) { k--; continue; } // retry with next square (still consumes one)
                addPiece(p, c * 6 + PAWN, s);
            }
        };
        placePawn(WHITE); placePawn(BLACK);
        static const int lim[4] = {2, 2, 2, 1}; // N B R Q per colour
        for (int c = 0; c < 2; c++)
            for (int pt = KNIGHT; pt <= QUEEN; pt++) {
                int cnt = (int)(rng() % (unsigned)(lim[pt - 1] + 1));
                for (int k = 0; k < cnt && idx < 64; k++) addPiece(p, c * 6 + pt, sqs[idx++]);
            }
        p.side = (int)(rng() & 1); p.castle = 0; p.ep = -1; p.half = (int)(rng() % 90);
        p.all = p.occ[0] | p.occ[1];
        p.key = 0;
        for (int pc = 0; pc < 12; pc++) { U64 b = p.bb[pc]; while (b) { int s = poplsb(b); p.key ^= zob[pc][s]; } }
        p.key ^= zCastle[0];
        if (p.side == BLACK) p.key ^= zSide;
        symCheck(p);
    }
    printf("symmetry: total=%lld playouts=%lld placements=%lld mismatches=%lld seed=%llu\n",
           symN, playoutN, symN - playoutN, symBad, seed);
    printf("RESULT %s\n", symBad == 0 ? "PASS" : "FAIL");
    return symBad == 0 ? 0 : 1;
}

// ---------------------------------------------------------- orientation
static int modeOrient() {
    // direct table audit: mgT/egT[WHITE][pt][sq] vs [BLACK][pt][sq^56] for all squares
    long long bad = 0;
    for (int pt = 0; pt < 6; pt++) for (int sq = 0; sq < 64; sq++) {
        if (mgT[WHITE][pt][sq] != mgT[BLACK][pt][sq ^ 56]) bad++;
        if (egT[WHITE][pt][sq] != egT[BLACK][pt][sq ^ 56]) bad++;
    }
    printf("table symmetry audit (ll.171-174 construction): mismatches=%lld / %d checks\n", bad, 6 * 64 * 2);
    auto tbl = [&](const char *name, int pt, int sq) {
        printf("  %-10s sq=%s WHITE mg=%d eg=%d | BLACK(mirror sq=%s) mg=%d eg=%d\n", name, sqStr(sq).c_str(),
               mgT[WHITE][pt][sq], egT[WHITE][pt][sq], sqStr(sq ^ 56).c_str(), mgT[BLACK][pt][sq ^ 56], egT[BLACK][pt][sq ^ 56]);
    };
    tbl("pawn a2", PAWN, 8);      // a2 sq=8
    tbl("knight d5", KNIGHT, 35); // d5
    tbl("king e1", KING, 4);      // e1
    tbl("king e4", KING, 28);     // e4
    // evaluate() contribution pairs (neutral e2/e7 pawn pair keeps shortcut off)
    const string base = "4k3/4p3/8/8/8/8/4P3/4K3 w - - 0 1";
    auto contrib = [&](const char *label, const string &testFen) {
        Pos b; setFen(b, base); Pos t; setFen(t, testFen); Pos tf = flipPos(t); Pos bf = flipPos(b);
        int dW = wpScore(t) - wpScore(b);
        int dB = wpScore(tf) - wpScore(bf); // white-perspective contribution of mirrored (black) piece
        printf("%-22s baseWp=%d testWp=%d deltaWhite=%+d | flippedDeltaWhitePersp=%+d | |white|=%d |black|=%d equal=%d\n",
               label, wpScore(b), wpScore(t), dW, dB, abs(dW), abs(dB), abs(dW) == abs(dB) ? 1 : 0);
    };
    contrib("white pawn a2", "4k3/4p3/8/8/8/8/P3P3/4K3 w - - 0 1");
    contrib("white knight d5", "4k3/4p3/8/3N4/8/8/4P3/4K3 w - - 0 1");
    contrib("white bishop c4", "4k3/4p3/8/8/2B5/8/4P3/4K3 w - - 0 1");
    contrib("white rook d4", "4k3/4p3/8/8/3R4/8/4P3/4K3 w - - 0 1");
    contrib("white queen d4", "4k3/4p3/8/8/3Q4/8/4P3/4K3 w - - 0 1");
    // king PST at phase extremes: ph=0 (kings+pawns only) => eg only; compare e1 vs e4
    Pos k1; setFen(k1, base);
    Pos k2; setFen(k2, "4k3/4p3/8/8/4K3/8/4P3/8 w - - 0 1");
    printf("king EG-extreme ph=%d: eval(Ke1)=%d eval(Ke4)=%d delta=%+d | egT king e1=%d e4=%d egDelta=%+d | mgT king e1=%d e4=%d (mg weight 0 at ph=0)\n",
           phOf(k1), evaluate(k1), evaluate(k2), evaluate(k2) - evaluate(k1),
           egT[WHITE][KING][4], egT[WHITE][KING][28], egT[WHITE][KING][28] - egT[WHITE][KING][4],
           mgT[WHITE][KING][4], mgT[WHITE][KING][28]);
    // high-phase king move pair (full material; shield/mobility confounders printed)
    Pos h1; setFen(h1, "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQK1NR w KQkq - 0 1"); // (king e1, knight g1 removed irrelevant)
    Pos h2; setFen(h2, "rnbqkbnr/pppppppp/8/8/4K3/8/PPPPPPPP/RNBQ3R w KQkq - 0 1"); // king e4 instead
    printf("king MG-ish ph=%d/%d eval(Ke1 start-ish)=%d eval(Ke4)=%d delta=%+d | mgT delta=%+d egT delta=%+d | shield e1=%d pawns, e4=%d pawns (x8 mg each)\n",
           phOf(h1), phOf(h2), evaluate(h1), evaluate(h2), evaluate(h2) - evaluate(h1),
           mgT[WHITE][KING][28] - mgT[WHITE][KING][4], egT[WHITE][KING][28] - egT[WHITE][KING][4],
           popcnt(kingAtt[4] & h1.bb[PAWN]), popcnt(kingAtt[28] & h2.bb[PAWN]));
    return bad == 0 ? 0 : 1;
}

// ---------------------------------------------------------- phase
static int modePhase() {
    struct C { const char *label, *fen; };
    C cases[] = {
        {"startpos", START},
        {"bare kings (shortcut!)", "8/8/4k3/8/8/3K4/8/8 w - - 0 1"},
        {"kings+2pawns ph0", "4k3/4p3/8/8/8/8/4P3/4K3 w - - 0 1"},
        {"6 white queens", "4k3/8/8/8/8/8/8/QQQQQQK1 w - - 0 1"},
        {"7 white queens ph_raw28", "4k3/8/8/8/8/8/8/QQQQQQQK w - - 0 1"},
        {"7Q swap one->R ph26", "4k3/8/8/8/8/8/8/QQQQQQRK w - - 0 1"},
        {"kiwipete", "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"},
    };
    for (auto &c : cases) { Pos p; setFen(p, c.fen); int raw = phOf(p); printf("%-26s ph_raw=%d ph_capped=%d eval=%d wp=%d\n", c.label, raw, min(raw, 24), evaluate(p), wpScore(p)); }
    // ph=0 endpoint: hand-replicate eg-only score for kings+2pawns (pawn eg terms: isolated -14; not passed; not doubled)
    Pos p; setFen(p, "4k3/4p3/8/8/8/8/4P3/4K3 w - - 0 1");
    int egW = egT[WHITE][KING][4] + egT[WHITE][PAWN][12] - 14;   // Ke1 + Pe2 + isolated eg
    int egB = egT[BLACK][KING][60] + egT[BLACK][PAWN][52] - 14; // Ke8 + Pe7 + isolated eg
    printf("ph0 hand-check: expected egDiff=%d (egW=%d egB=%d) actual evaluate-10=%d match=%d (mg incl. king shield x8 must have weight 0)\n",
           egW - egB, egW, egB, evaluate(p) - 10, (egW - egB == evaluate(p) - 10) ? 1 : 0);
    printf("truncation: C++ int division truncates toward zero => (-x)/24 == -(x/24); sign-symmetric, |bias| < 1cp toward zero; colour bias only testable via symmetry mode (see counts there)\n");
    return 0;
}

// ---------------------------------------------------------- per-term audit
static void pawnCond(const Pos &p, int c, int sq) {
    U64 ownP = p.bb[c * 6 + PAWN], oppP = p.bb[(c ^ 1) * 6 + PAWN];
    int f = sq & 7;
    bool c1 = !(passedMask[c][sq] & oppP);
    bool ownAhead = (fileMask[f] & ownP & passedMask[c][sq]) != 0;
    int rank = c == WHITE ? (sq >> 3) : 7 - (sq >> 3);
    printf("  pawn %s %s: clause1(no enemy ahead in passedMask)=%d clause2(no own ahead same file)=%d => passedBonus=%d (rankRel=%d) doubled=%d isolated=%d\n",
           c == WHITE ? "W" : "B", sqStr(sq).c_str(), c1 ? 1 : 0, ownAhead ? 0 : 1, (c1 && !ownAhead) ? 1 : 0, rank,
           popcnt(fileMask[f] & ownP) > 1 ? 1 : 0, !(adjFiles[f] & ownP) ? 1 : 0);
}
static int modeAudit() {
    // mobility: knight c5, black pawn d7 attacks e6 (a knight destination); cnt must exclude it
    { Pos p; setFen(p, "4k3/3p4/8/2N5/8/8/8/4K3 w - - 0 1");
      U64 bp = p.bb[6 + PAWN]; U64 bpAtt = ((bp & ~FILE_A) >> 9) | ((bp & ~FILE_H) >> 7);
      int sq = 34; // c5 = rank5(4)*8+2
      U64 raw = attacksOf(KNIGHT, sq, p.all);
      U64 cntB = raw & ~p.occ[WHITE] & ~bpAtt;
      printf("mobility: Nc5 rawAttacks=%d mobilityCnt(excl own occ & enemy-pawn-att)=%d enemyPawnAttDestBits=", popcnt(raw), popcnt(cntB));
      U64 excl = raw & bpAtt; while (excl) printf("%s ", sqStr(poplsb(excl)).c_str()); printf("\n"); }
    // rook open/semi-open (ll.332-336)
    auto rookCase = [&](const char *label, const string &fen, int sq) {
        Pos p; setFen(p, fen); U64 ownP = p.bb[PAWN], oppP = p.bb[6 + PAWN];
        int f = sq & 7; bool open = !(fileMask[f] & ownP) && !(fileMask[f] & oppP); bool semi = !(fileMask[f] & ownP) && (fileMask[f] & oppP) != 0;
        printf("rookfile %-22s open(mg+25/eg+10)=%d semi(mg+10/eg+5)=%d ownPOnFile=%d oppPOnFile=%d eval=%d\n",
               label, open ? 1 : 0, semi ? 1 : 0, popcnt(fileMask[f] & ownP), popcnt(fileMask[f] & oppP), evaluate(p));
    };
    rookCase("Ra1 open (no pawns a)", "4k3/5p1p/8/8/8/8/5P1P/R3K3 w - - 0 1", 0);
    rookCase("Ra1 semi (BP a7)", "4k3/p4p1p/8/8/8/8/5P1P/R3K3 w - - 0 1", 0);
    rookCase("Ra1 blocked (WP a2)", "4k3/5p1p/8/8/8/8/P4P1P/R3K3 w - - 0 1", 0);
    // passed-pawn clause2 cases (black pawn h7 keeps shortcut off, outside files a/b)
    auto passedCase = [&](const char *label, const string &fen) {
        Pos p; setFen(p, fen); printf("passed %s eval=%d fen=%s\n", label, evaluate(p), fen.c_str());
        U64 b = p.bb[PAWN]; while (b) pawnCond(p, WHITE, poplsb(b));
    };
    passedCase("Wa4 alone (BP h7)", "4k3/7p/8/8/P7/8/8/4K3 w - - 0 1");
    passedCase("Wa2+Wa4 no enemy ahead", "4k3/7p/8/8/P7/8/P7/4K3 w - - 0 1");
    passedCase("Wa2+Wb3 own adj ahead", "4k3/7p/8/8/8/1P6/P7/4K3 w - - 0 1");
    passedCase("Wa2 + BP a7 enemy ahead", "4k3/p7/8/8/8/8/P7/4K3 w - - 0 1");
    // doubled tripled + isolated gap
    { Pos p; setFen(p, "4k3/7p/8/8/P7/P7/P7/4K3 w - - 0 1"); printf("doubled/tripled Wa2,Wa3,Wa4 eval=%d\n", evaluate(p));
      U64 b = p.bb[PAWN]; while (b) pawnCond(p, WHITE, poplsb(b)); }
    { Pos p; setFen(p, "4k3/7p/8/8/8/8/P1P5/4K3 w - - 0 1"); printf("isolated-gap Wa2,Wc2 (b-file empty) eval=%d\n", evaluate(p));
      U64 b = p.bb[PAWN]; while (b) pawnCond(p, WHITE, poplsb(b)); }
    // king shield startpos
    { Pos p; setFen(p, START); printf("shield startpos: WK e1 attacks own pawns=%d => mg+%d ; BK e8 attacks own pawns=%d => mg+%d (cancels)\n",
        popcnt(kingAtt[4] & p.bb[PAWN]), 8 * popcnt(kingAtt[4] & p.bb[PAWN]),
        popcnt(kingAtt[60] & p.bb[6 + PAWN]), 8 * popcnt(kingAtt[60] & p.bb[6 + PAWN])); }
    // insufficient-material shortcut coverage (all side=w; raw evaluate printed)
    printf("insufficient-material shortcut l.313 (no pawns, no R/Q, minors total <=1 -> literal 0, tempo NOT added):\n");
    printEval("KvK", "8/8/4k3/8/8/3K4/8/8 w - - 0 1");
    printEval("KBvK", "8/8/4k3/8/8/3KB3/8/8 w - - 0 1");
    printEval("KNvK", "8/8/4k3/8/8/3KN3/8/8 w - - 0 1");
    printEval("KNNvK (2 minors)", "8/8/4k3/8/8/3KNN2/8/8 w - - 0 1");
    printEval("KBNvK (2 minors)", "8/8/4k3/8/8/3KBN2/8/8 w - - 0 1");
    printEval("KBvKB same-colour Bd8/Bc1", "3b3k/8/8/8/8/8/8/2B1K3 w - - 0 1");
    printEval("KBvKB opposite Bc8/Bc1", "2b4k/8/8/8/8/8/8/2B1K3 w - - 0 1");
    printEval("KBvKB same + pawns", "3b3k/4p3/8/8/8/8/4P3/2B1K3 w - - 0 1");
    printEval("KBPvK", "8/8/4k3/8/8/3KBP2/8/8 w - - 0 1");
    return 0;
}

// ---------------------------------------------------------- targeted eval list
static int modeEval() {
    struct C { const char *label, *fen; };
    C cases[] = {
        {"startpos", START},
        {"kiwipete", "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"},
        {"outpost Nd5 sup Pc4", "3qk3/8/8/3N4/2P5/8/8/3QK3 w - - 0 1"},
        {"outpost ctrl unsupported", "3qk3/8/8/3N4/8/8/P7/3QK3 w - - 0 1"},
        {"outpost ctrl attacked Pe6", "3qk3/8/4p3/3N4/2P5/8/8/3QK3 w - - 0 1"},
        {"rook7 Ra7 2 pawns", "3qk3/R1pp4/8/8/8/8/8/3QK3 w - - 0 1"},
        {"rook6 ctrl Ra6", "3qk3/2pp4/R7/8/8/8/8/3QK3 w - - 0 1"},
        {"connected Pe5 Pd4", "3qk3/8/8/4P3/3P4/8/8/3QK3 w - - 0 1"},
        {"threat Nd5 attacked Pe6", "3qk3/8/4p3/3N4/8/8/8/3QK3 w - - 0 1"},
        {"KPK corner rook-pawn a7/a8", "k7/P7/8/8/8/8/8/4K3 w - - 0 1"},
        {"KPK king-front e5/e6", "8/8/4k3/4P3/8/8/8/4K3 w - - 0 1"},
        {"KPK won-ish Ke6 far", "8/8/8/4P3/8/8/4k3/4K3 w - - 0 1"},
        {"opp bishops only-minors", "b6k1/4p3/8/8/3B4/8/4P3/4K3 w - - 0 1"},
        {"KBvKB same-colour dead", "3b4k/8/8/8/8/8/8/2B1K3 w - - 0 1"},
        {"KBvKB opposite", "2b4k/8/8/8/8/8/8/2B1K3 w - - 0 1"},
    };
    for (auto &c : cases) printEval(c.label, c.fen);
    return 0;
}

// ---------------------------------------------------------- timing (evaluate-only)
static int modeTiming(int n) {
    Pos a, b; setFen(a, "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1");
    setFen(b, START);
    long long sink = 0;
    auto t0 = chrono::steady_clock::now();
    for (int i = 0; i < n; i++) sink += evaluate((i & 1) ? a : b);
    double s = chrono::duration<double>(chrono::steady_clock::now() - t0).count();
    printf("timing: %d evaluate() calls in %.3fs = %.0f evals/s sink=%lld\n", n, s, n / s, sink);
    return 0;
}

int main(int argc, char **argv) {
    initAll();
    string mode = argc > 1 ? argv[1] : "symmetry";
    if (mode == "symmetry") return modeSymmetry(argc > 2 ? atoi(argv[2]) : 6000, argc > 3 ? strtoull(argv[3], nullptr, 10) : 20261209ULL);
    if (mode == "orient") return modeOrient();
    if (mode == "phase") return modePhase();
    if (mode == "audit") return modeAudit();
    if (mode == "eval") return modeEval();
    if (mode == "timing") return modeTiming(argc > 2 ? atoi(argv[2]) : 300000);
    printf("unknown mode %s\n", mode.c_str());
    return 2;
}
