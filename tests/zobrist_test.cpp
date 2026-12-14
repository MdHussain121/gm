// Section-2 white-box Zobrist / makeMove consistency test for gm.cpp.
// Strategy: #include the engine TU with main renamed, drive Pos/setFen/genMoves/
// makeMove directly, recompute the key FROM SCRATCH each ply (independent loop
// over piece bitboards + castle/ep/side terms, mirroring the engine's stated
// convention) and compare with the incrementally maintained p.key.
// Also checks copy-make semantics (original Pos unchanged after makeMove on a
// copy), half/castle/ep field updates against independent expectations, and
// FEN serialization round-trip (Pos -> FEN string -> setFen -> same Pos fields+key).
#define main gm_engine_main_unused
#include "../gm.cpp"
#undef main

static U64 recomputeKey(const Pos &p) {
    U64 k = 0;
    for (int pc = 0; pc < 12; pc++) {
        U64 b = p.bb[pc];
        while (b) { int sq = poplsb(b); k ^= zob[pc][sq]; }
    }
    k ^= zCastle[p.castle];
    // F9 convention (mirrors engine): hash EP only if a side-to-move pawn attacks it.
    if (p.ep >= 0 && (pawnAtt[p.side ^ 1][p.ep] & p.bb[p.side * 6 + PAWN])) k ^= zEp[p.ep & 7];
    if (p.side == BLACK) k ^= zSide;
    return k;
}

static bool samePos(const Pos &a, const Pos &b) {
    for (int i = 0; i < 12; i++) if (a.bb[i] != b.bb[i]) return false;
    if (a.occ[0] != b.occ[0] || a.occ[1] != b.occ[1] || a.all != b.all) return false;
    for (int i = 0; i < 64; i++) if (a.mb[i] != b.mb[i]) return false;
    return a.side == b.side && a.castle == b.castle && a.ep == b.ep && a.half == b.half && a.key == b.key;
}

static string fenOf(const Pos &p) {
    string s;
    for (int r = 7; r >= 0; r--) {
        int empty = 0;
        for (int f = 0; f < 8; f++) {
            int pc = p.mb[r * 8 + f];
            if (pc == EMPTY) empty++;
            else {
                if (empty) { s += char('0' + empty); empty = 0; }
                s += "PNBRQKpnbrqk"[pc];
            }
        }
        if (empty) s += char('0' + empty);
        if (r) s += '/';
    }
    s += (p.side == WHITE ? " w " : " b ");
    string cast;
    if (p.castle & 1) cast += 'K';
    if (p.castle & 2) cast += 'Q';
    if (p.castle & 4) cast += 'k';
    if (p.castle & 8) cast += 'q';
    s += cast.empty() ? "-" : cast;
    s += ' ';
    if (p.ep >= 0) { s += char('a' + (p.ep & 7)); s += char('1' + (p.ep >> 3)); }
    else s += '-';
    s += ' ';
    s += to_string(p.half);
    s += " 1";
    return s;
}

static long long nGames = 0, nPlies = 0, nKeyBad = 0, nFieldBad = 0, nCopyBad = 0, nFenBad = 0;
static long long nCaptures = 0, nEpCaptures = 0, nCastles = 0, nPromos = 0, nDoublePush = 0, nDoublePushNoEnemyAdj = 0;
static long long nPseudoRejected = 0;

static bool checkKey(const Pos &p, const string &where, const vector<string> &hist) {
    U64 rk = recomputeKey(p);
    if (rk != p.key) {
        nKeyBad++;
        if (nKeyBad <= 5) {
            string mv;
            for (auto &s : hist) { if (!mv.empty()) mv += ' '; mv += s; }
            fprintf(stderr, "KEY MISMATCH at %s moves=[%s] stored=%llu recomputed=%llu side=%d castle=%d ep=%d half=%d fen=%s\n",
                    where.c_str(), mv.c_str(), (unsigned long long)p.key, (unsigned long long)rk,
                    p.side, p.castle, p.ep, p.half, fenOf(p).c_str());
        }
        return false;
    }
    return true;
}

static void checkFieldsAfterMove(const Pos &before, const Pos &after, int m, const vector<string> &hist) {
    int from = mfrom(m), to = mto(m);
    int pc = before.mb[from];
    bool isPawn = (pc != EMPTY && pc % 6 == PAWN);
    bool isCapture = (before.mb[to] != EMPTY) || (m & EPF);
    int expectHalf = (isPawn || isCapture) ? 0 : before.half + 1;
    int expectCastle = before.castle & castleMask[from] & castleMask[to];
    int expectEp = (m & DPF) ? (from + to) / 2 : -1;
    if (after.half != expectHalf || after.castle != expectCastle || after.ep != expectEp || after.side != (before.side ^ 1)) {
        nFieldBad++;
        if (nFieldBad <= 5) {
            string mv;
            for (auto &s : hist) { if (!mv.empty()) mv += ' '; mv += s; }
            fprintf(stderr, "FIELD MISMATCH move=%s moves=[%s] before(half=%d castle=%d ep=%d) after(half=%d castle=%d ep=%d side=%d) expect(half=%d castle=%d ep=%d)\n",
                    moveStr(m).c_str(), mv.c_str(), before.half, before.castle, before.ep,
                    after.half, after.castle, after.ep, after.side, expectHalf, expectCastle, expectEp);
        }
    }
}

// Apply one move to p (in place, via copy-make exactly like engine search);
// performs copy-safety, field, key checks. Returns makeMove() legality result.
static bool applyChecked(Pos &p, int m, const string &where, vector<string> &hist) {
    Pos orig = p;
    Pos q = p;
    bool legal = makeMove(q, m);
    if (!samePos(orig, p)) {
        nCopyBad++;
        if (nCopyBad <= 3) fprintf(stderr, "COPY-MUTATION: original changed after makeMove on copy at %s move=%s\n", where.c_str(), moveStr(m).c_str());
    }
    int from = mfrom(m), to = mto(m);
    if (orig.mb[to] != EMPTY || (m & EPF)) nCaptures++;
    if (m & EPF) nEpCaptures++;
    if (m & CASF) nCastles++;
    if (mpromo(m)) nPromos++;
    if (m & DPF) {
        nDoublePush++;
        int epSq = (from + to) / 2;
        // enemy pawn adjacent to the jumped-over square (i.e. able to capture e.p.)?
        U64 enemyPawns = orig.bb[(orig.side ^ 1) * 6 + PAWN];
        // a pawn attacks epSq like a capture verdict: pawnAtt[enemy][pawnSq] contains epSq
        // equivalently: pawnAtt[orig.side][epSq]?? use direct: enemy pawns that attack epSq =
        // pawns on squares that pawnAtt[enemy][sq] & bit(epSq). Simpler: squares from which
        // an enemy pawn attacks epSq are pawnAtt[orig.side][epSq] (reverse colour).
        if (!(pawnAtt[orig.side][epSq] & enemyPawns)) nDoublePushNoEnemyAdj++;
    }
    hist.push_back(moveStr(m));
    if (legal) {
        checkFieldsAfterMove(orig, q, m, hist);
        p = q;
        checkKey(p, where, hist);
    } else {
        nPseudoRejected++;
    }
    return legal;
}

static int legalMovesOf(const Pos &p, int *out) {
    int mv[MAXGENMOVES], n = genMoves(p, mv, false), c = 0;
    for (int i = 0; i < n; i++) { Pos q = p; if (makeMove(q, mv[i])) out[c++] = mv[i]; }
    return c;
}

static bool playScripted(const string &label, const string &fen, const vector<string> &ucis) {
    Pos p; setFen(p, fen);
    vector<string> hist;
    bool ok = checkKey(p, label + ":initial", hist);
    for (auto &u : ucis) {
        int m = parseMove(p, u);
        if (!m) { printf("SCRIPTED FAIL %s: move %s not parsed/legal in fen %s\n", label.c_str(), u.c_str(), fenOf(p).c_str()); return false; }
        if (!applyChecked(p, m, label, hist)) { printf("SCRIPTED FAIL %s: move %s rejected by makeMove\n", label.c_str(), u.c_str()); return false; }
    }
    // FEN round-trip at end of scripted line
    Pos r; setFen(r, fenOf(p));
    if (!samePos(p, r)) { nFenBad++; printf("SCRIPTED FAIL %s: FEN round-trip mismatch p=%s r=%s\n", label.c_str(), fenOf(p).c_str(), fenOf(r).c_str()); return false; }
    printf("SCRIPTED PASS %s (final fen %s, key=%llu)\n", label.c_str(), fenOf(p).c_str(), (unsigned long long)p.key);
    return ok;
}

// F9 (report §3): the EP square must be hashed only when a pawn of the side
// to move can actually capture en passant. Twin FENs differing only in an
// unplayable EP field must have equal keys; twins with a playable EP field
// must differ. Markers are parsed by the zobrist suite in run_tests.py.
// NOTE: recomputeKey() above still mirrors the engine's current convention
// (EP always hashed); the F9 fixer must update it together with the engine.
static bool epCapturable(const Pos &p) {
    if (p.ep < 0) return false;
    U64 ownPawns = p.bb[p.side * 6 + PAWN];
    return (pawnAtt[p.side ^ 1][p.ep] & ownPawns) != 0;
}

static void checkEpHashConvention() {
    Pos withEp, dash;
    setFen(withEp, "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1");
    setFen(dash, "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1");
    bool unplayFen = (withEp.key == dash.key) && !epCapturable(withEp);
    printf("F9CHECK unplayable-fen capturable=%d equalKeys=%d\n", epCapturable(withEp) ? 1 : 0, withEp.key == dash.key ? 1 : 0);

    Pos start; setFen(start, START);
    Pos afterE4 = start;
    int mE4 = parseMove(start, "e2e4");
    bool okE4 = mE4 && makeMove(afterE4, mE4);
    bool unplayMove = okE4 && (afterE4.key == dash.key) && !epCapturable(afterE4);
    printf("F9CHECK unplayable-makemove e2e4 ok=%d ep=%d capturable=%d equalDashKeys=%d\n",
           okE4 ? 1 : 0, afterE4.ep, epCapturable(afterE4) ? 1 : 0, afterE4.key == dash.key ? 1 : 0);
    printf("ep-unplayable-key-equal: %s (fen=%d makemove=%d)\n",
           (unplayFen && unplayMove) ? "PASS" : "FAIL", unplayFen ? 1 : 0, unplayMove ? 1 : 0);

    Pos playEp, playDash;
    setFen(playEp, "rnbqkbnr/ppp1pppp/8/3pP3/8/8/PPPP1PPP/RNBQKBNR w KQkq d6 0 3");
    setFen(playDash, "rnbqkbnr/ppp1pppp/8/3pP3/8/8/PPPP1PPP/RNBQKBNR w KQkq - 0 3");
    bool playFen = (playEp.key != playDash.key) && epCapturable(playEp);
    printf("F9CHECK playable-fen capturable=%d differKeys=%d\n", epCapturable(playEp) ? 1 : 0, playEp.key != playDash.key ? 1 : 0);

    Pos before; setFen(before, "rnbqkbnr/pppppppp/8/4P3/8/8/PPPP1PPP/RNBQKBNR b KQkq - 0 2");
    Pos afterD5 = before;
    int mD5 = parseMove(before, "d7d5");
    bool okD5 = mD5 && makeMove(afterD5, mD5);
    bool playMove = okD5 && (afterD5.key != playDash.key) && epCapturable(afterD5) && (afterD5.key == playEp.key);
    printf("F9CHECK playable-makemove d7d5 ok=%d ep=%d capturable=%d differDashKeys=%d equalPlayableFenKeys=%d\n",
           okD5 ? 1 : 0, afterD5.ep, epCapturable(afterD5) ? 1 : 0,
           afterD5.key != playDash.key ? 1 : 0, afterD5.key == playEp.key ? 1 : 0);
    printf("ep-playable-key-differ: %s (fen=%d makemove=%d)\n",
           (playFen && playMove) ? "PASS" : "FAIL", playFen ? 1 : 0, playMove ? 1 : 0);
}

int main(int argc, char **argv) {
    initAll();
    int games = argc > 1 ? atoi(argv[1]) : 20000;
    unsigned long long seed = argc > 2 ? strtoull(argv[2], nullptr, 10) : 20261209ULL;
    int maxPlies = argc > 3 ? atoi(argv[3]) : 400;
    mt19937_64 rng(seed);
    printf("zobrist_test seed=%llu games=%d maxPlies=%d\n", seed, games, maxPlies);
    checkEpHashConvention();

    vector<string> starts = {
        START,
        "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
        "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1",
        "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1",
        "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8",
        "r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10",
        "8/P7/8/8/8/8/k6K/8 w - - 0 1",
        "1r6/P7/8/8/8/8/k6K/8 w - - 0 1",
        "r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1",
        "8/8/8/3Pp3/8/8/8/K6k w - e6 0 1",
    };

    int scriptedOk = 0, scriptedTot = 0;
    auto scripted = [&](const string &label, const string &fen, const vector<string> &ucis) {
        scriptedTot++;
        if (playScripted(label, fen, ucis)) scriptedOk++;
    };
    scripted("castling-line", START, {"e2e4","e7e5","g1f3","b8c6","f1c4","f8c5","e1g1","g8f6"});
    scripted("enpassant-line", START, {"e2e4","a7a6","e4e5","d7d5","e5d6"});
    scripted("promotion-queen", "8/P7/8/8/8/8/k6K/8 w - - 0 1", {"a7a8q"});
    scripted("promotion-knight-capture", "1r6/P7/8/8/8/8/k6K/8 w - - 0 1", {"a7b8n"});
    scripted("fools-mate-line", START, {"f2f3","e7e5","g2g4","d8h4"});

    auto t0 = chrono::steady_clock::now();
    int legal[MAXGENMOVES];
    for (int g = 0; g < games; g++) {
        const string &fen = starts[g % (int)starts.size()];
        Pos p; setFen(p, fen);
        vector<string> hist;
        checkKey(p, "random-initial", hist);
        for (int ply = 0; ply < maxPlies; ply++) {
            int n = legalMovesOf(p, legal);
            if (!n) break; // checkmate or stalemate
            int m = legal[rng() % (unsigned)n];
            bool ok = applyChecked(p, m, "random", hist);
            if (!ok) { fprintf(stderr, "LEGAL move rejected by applyChecked game=%d ply=%d\n", g, ply); break; }
            nPlies++;
        }
        nGames++;
        // Re-derive by replaying move integers from the start FEN (independent setFen+makeMove path)
        Pos r; setFen(r, fen);
        for (auto &u : hist) {
            int m = parseMove(r, u);
            if (!m || !makeMove(r, m)) { fprintf(stderr, "REPLAY FAIL game=%d move=%s\n", g, u.c_str()); nFenBad++; break; }
        }
        if (!samePos(p, r)) {
            nFenBad++;
            if (nFenBad <= 3) fprintf(stderr, "REPLAY MISMATCH game=%d fen=%s\n direct=%s replay=%s\n", g, fen.c_str(), fenOf(p).c_str(), fenOf(r).c_str());
        }
        // FEN serialization round-trip at game end (sampled: every game is cheap relative to playout)
        Pos s; setFen(s, fenOf(p));
        if (!samePos(p, s)) {
            nFenBad++;
            if (nFenBad <= 3) fprintf(stderr, "FEN-SERIALIZE MISMATCH game=%d direct=%s roundtrip=%s\n", g, fenOf(p).c_str(), fenOf(s).c_str());
        }
    }
    double secs = chrono::duration<double>(chrono::steady_clock::now() - t0).count();
    printf("random: games=%lld plies=%lld (%.1fs, %.0f plies/s)\n", nGames, nPlies, secs, secs > 0 ? nPlies / secs : 0);
    printf("counters: captures=%lld epCaptures=%lld castles=%lld promotions=%lld doublePushes=%lld doublePushNoAdjacentEnemyPawn=%lld pseudoRejectedInLegalFilter=%lld\n",
           nCaptures, nEpCaptures, nCastles, nPromos, nDoublePush, nDoublePushNoEnemyAdj, nPseudoRejected);
    printf("scripted: %d/%d passed\n", scriptedOk, scriptedTot);
    printf("mismatches: key=%lld fields=%lld copyMutation=%lld fenOrReplay=%lld\n", nKeyBad, nFieldBad, nCopyBad, nFenBad);
    bool pass = (nKeyBad == 0 && nFieldBad == 0 && nCopyBad == 0 && nFenBad == 0 && scriptedOk == scriptedTot);
    printf("RESULT %s\n", pass ? "PASS" : "FAIL");
    return pass ? 0 : 1;
}
