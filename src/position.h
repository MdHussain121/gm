#pragma once
// Unity-build header (Section 8): included exactly once, in order, by the root
// gm.cpp translation unit. Not for standalone inclusion -- see README.md
// "Architecture" for the trade-off and the migration path to .cpp modules.
// Code in this file is moved VERBATIM from the pre-split single-file gm.cpp
// (backup: tests/gm_pre_s8.cpp); no logic was edited in the split.
// ---------------------------------------------------------------- position
// Tapered material+PST tables (filled by initEvalTables() in eval.h before
// any Pos is parsed; declared here so addPiece/delPiece can maintain the
// incremental sums below). mgNet/egNet = white sum - black sum of mgT/egT
// over all pieces; phase = uncapped sum of phIncTab (evaluate() caps it).
static int mgT[2][6][64], egT[2][6][64];
static const int phIncTab[6] = {0, 1, 1, 2, 4, 0};
struct Pos {
    U64 bb[12], occ[2], all;
    U64 key;
    uint8_t mb[64];
    int32_t mgNet, egNet;
    uint16_t phase;
    uint8_t side, castle, half;
    int8_t ep;
};
static inline void addPiece(Pos &p, int pc, int sq) {
    p.bb[pc] |= bit(sq); p.occ[pc / 6] |= bit(sq); p.mb[sq] = pc; p.key ^= zob[pc][sq];
    int c = pc / 6, pt = pc % 6;
    if (c == WHITE) { p.mgNet += mgT[c][pt][sq]; p.egNet += egT[c][pt][sq]; }
    else { p.mgNet -= mgT[c][pt][sq]; p.egNet -= egT[c][pt][sq]; }
    p.phase += phIncTab[pt];
}
static inline void delPiece(Pos &p, int pc, int sq) {
    p.bb[pc] &= ~bit(sq); p.occ[pc / 6] &= ~bit(sq); p.mb[sq] = EMPTY; p.key ^= zob[pc][sq];
    int c = pc / 6, pt = pc % 6;
    if (c == WHITE) { p.mgNet -= mgT[c][pt][sq]; p.egNet -= egT[c][pt][sq]; }
    else { p.mgNet += mgT[c][pt][sq]; p.egNet += egT[c][pt][sq]; }
    p.phase -= phIncTab[pt];
}
static inline int kingSq(const Pos &p, int c) { return lsb(p.bb[c * 6 + KING]); }

// Attack test on square `sq` by side `by` against arbitrary occupancy `occ`.
// Pre-guards sliding rays with empty-board masks to avoid magic table lookups
// when no enemy slider is aligned with `sq`.
static inline bool attackedOcc(const Pos &p, int sq, int by, U64 occ) {
    if (pawnAtt[by ^ 1][sq] & p.bb[by * 6 + PAWN]) return true;
    if (knightAtt[sq] & p.bb[by * 6 + KNIGHT]) return true;
    if (kingAtt[sq] & p.bb[by * 6 + KING]) return true;
    U64 bq = p.bb[by * 6 + BISHOP] | p.bb[by * 6 + QUEEN];
    if ((pseudoBishopAtt[sq] & bq) && (bishopAtt(sq, occ) & bq)) return true;
    U64 rq = p.bb[by * 6 + ROOK] | p.bb[by * 6 + QUEEN];
    if ((pseudoRookAtt[sq] & rq) && (rookAtt(sq, occ) & rq)) return true;
    return false;
}
static inline bool attacked(const Pos &p, int sq, int by) {
    return attackedOcc(p, sq, by, p.all);
}
static inline bool inCheckP(const Pos &p) { return attacked(p, kingSq(p, p.side), p.side ^ 1); }

// R04 analytic check/pin state for side to move. When `chkKnown == 0`, skips
// pawn/knight checker probes and treats any 1-blocker slider ray as a pin.
struct PinInfo {
    int ksq;
    U64 checkers;
    U64 pinned;
    U64 checkMask;
    bool doubleCheck;
};
static inline void initPinInfo(const Pos &p, PinInfo &pi, int chkKnown = -1) {
    int us = p.side, them = us ^ 1, ksq = kingSq(p, us);
    pi.ksq = ksq;
    pi.pinned = 0;
    U64 rq = p.bb[them * 6 + ROOK] | p.bb[them * 6 + QUEEN];
    U64 bq = p.bb[them * 6 + BISHOP] | p.bb[them * 6 + QUEEN];
    U64 snipers = (pseudoRookAtt[ksq] & rq) | (pseudoBishopAtt[ksq] & bq);
    if (chkKnown == 0) {
        pi.checkers = 0;
        pi.doubleCheck = false;
        pi.checkMask = ~0ULL;
        while (snipers) {
            int s = poplsb(snipers);
            U64 b = betweenBB[ksq][s] & p.all;
            if (b && !(b & (b - 1))) pi.pinned |= b & p.occ[us];
        }
        return;
    }
    U64 checkers = (pawnAtt[us][ksq] & p.bb[them * 6 + PAWN]) | (knightAtt[ksq] & p.bb[them * 6 + KNIGHT]);
    while (snipers) {
        int s = poplsb(snipers);
        U64 b = betweenBB[ksq][s] & p.all;
        if (!b) checkers |= bit(s);
        else if (!(b & (b - 1))) pi.pinned |= b & p.occ[us];
    }
    pi.checkers = checkers;
    if (!checkers) {
        pi.doubleCheck = false;
        pi.checkMask = ~0ULL;
    } else if (checkers & (checkers - 1)) {
        pi.doubleCheck = true;
        pi.checkMask = 0ULL;
    } else {
        pi.doubleCheck = false;
        pi.checkMask = checkers | betweenBB[ksq][lsb(checkers)];
    }
}

// Exact legality test for en passant (handles horizontal discovered checks on
// the 5th/4th rank where two adjacent pawns vacate the same ray).
static inline bool epIsLegal(const Pos &p, int ksq, int from, int to) {
    int us = p.side, them = us ^ 1;
    int capSq = to + (us == WHITE ? -8 : 8);
    U64 occ = (p.all ^ bit(from) ^ bit(capSq)) | bit(to);
    if (pawnAtt[us][ksq] & (p.bb[them * 6 + PAWN] ^ bit(capSq))) return false;
    if (knightAtt[ksq] & p.bb[them * 6 + KNIGHT]) return false;
    U64 bq = p.bb[them * 6 + BISHOP] | p.bb[them * 6 + QUEEN];
    if ((pseudoBishopAtt[ksq] & bq) && (bishopAtt(ksq, occ) & bq)) return false;
    U64 rq = p.bb[them * 6 + ROOK] | p.bb[them * 6 + QUEEN];
    if ((pseudoRookAtt[ksq] & rq) && (rookAtt(ksq, occ) & rq)) return false;
    return true;
}

// Analytic legality test for any pseudo-legal move `m` in `p` (equivalent to
// copy-make + `!attacked(q, ksq, them)`, without copying `Pos`). Castling is
// already square-verified in genMoves()/isPseudoLegal().
static inline bool isLegalMove(const Pos &p, int m, const PinInfo &pi) {
    int from = mfrom(m);
    if (__builtin_expect(from == pi.ksq, 0)) {
        if (m & CASF) return true;
        return !attackedOcc(p, mto(m), p.side ^ 1, p.all ^ bit(pi.ksq));
    }
    if (__builtin_expect((m & EPF) != 0, 0)) return !pi.doubleCheck && epIsLegal(p, pi.ksq, from, mto(m));
    if (__builtin_expect(pi.checkers != 0, 0)) {
        return !pi.doubleCheck && !(pi.pinned & bit(from)) && (pi.checkMask & bit(mto(m)));
    }
    return !(pi.pinned & bit(from)) || (lineBB[pi.ksq][from] & bit(mto(m)));
}

// R04 analytic check-giving state against opponent king `eks`.
struct CheckOppInfo {
    int eks;
    U64 checkSq[6];
    U64 dcCandidates;
};
static inline void initCheckOppInfo(const Pos &p, CheckOppInfo &ci) {
    int us = p.side, them = us ^ 1, eks = kingSq(p, them);
    ci.eks = eks;
    ci.checkSq[PAWN] = pawnAtt[them][eks];
    ci.checkSq[KNIGHT] = knightAtt[eks];
    U64 bq = p.bb[us * 6 + BISHOP] | p.bb[us * 6 + QUEEN];
    U64 rq = p.bb[us * 6 + ROOK] | p.bb[us * 6 + QUEEN];
    ci.checkSq[BISHOP] = bq ? bishopAtt(eks, p.all) : 0ULL;
    ci.checkSq[ROOK] = rq ? rookAtt(eks, p.all) : 0ULL;
    ci.checkSq[QUEEN] = ci.checkSq[BISHOP] | ci.checkSq[ROOK];
    ci.checkSq[KING] = 0ULL;
    U64 dc = 0;
    U64 snipers = (pseudoRookAtt[eks] & rq) | (pseudoBishopAtt[eks] & bq);
    while (snipers) {
        int s = poplsb(snipers);
        U64 b = betweenBB[eks][s] & p.all;
        if (b && !(b & (b - 1))) dc |= b & p.occ[us];
    }
    ci.dcCandidates = dc;
}

// Analytic check test for legal move `m` before making `m` on `p`. Handles
// vacated `from` in promotions/EP/castling where `checkSq` pre-move occupancy
// was occluded by `from` or `capSq`.
static inline bool givesCheckMove(const Pos &p, int m, const CheckOppInfo &ci) {
    int from = mfrom(m), to = mto(m), promo = mpromo(m);
    int us = p.side, them = us ^ 1, eks = ci.eks;
    U64 toBit = bit(to);
    if (__builtin_expect(!(m & (EPF | CASF)) && !promo, 1)) {
        int pt = p.mb[from] - us * 6;
        if (ci.checkSq[pt] & toBit) return true;
        return (ci.dcCandidates & bit(from)) && !(lineBB[eks][from] & toBit);
    }
    if (promo) {
        U64 occAfter = p.all ^ bit(from);
        bool direct = false;
        switch (promo) {
            case KNIGHT: direct = (knightAtt[eks] & toBit) != 0; break;
            case BISHOP: direct = (pseudoBishopAtt[eks] & toBit) && !(betweenBB[eks][to] & occAfter); break;
            case ROOK:   direct = (pseudoRookAtt[eks] & toBit) && !(betweenBB[eks][to] & occAfter); break;
            case QUEEN:  direct = (pseudoQueenAtt[eks] & toBit) && !(betweenBB[eks][to] & occAfter); break;
        }
        if (direct) return true;
        return (ci.dcCandidates & bit(from)) && !(lineBB[eks][from] & toBit);
    }
    if (__builtin_expect((m & EPF) != 0, 0)) {
        int capSq = to + (us == WHITE ? -8 : 8);
        if (pawnAtt[them][eks] & toBit) return true;
        U64 occAfter = (p.all ^ bit(from) ^ bit(capSq)) | toBit;
        U64 bq = p.bb[us * 6 + BISHOP] | p.bb[us * 6 + QUEEN];
        if ((pseudoBishopAtt[eks] & bq) && (bishopAtt(eks, occAfter) & bq)) return true;
        U64 rq = p.bb[us * 6 + ROOK] | p.bb[us * 6 + QUEEN];
        if ((pseudoRookAtt[eks] & rq) && (rookAtt(eks, occAfter) & rq)) return true;
        return false;
    }
    int rt = (from + to) >> 1;
    int rf = (to & 4) ? from + 3 : from - 4;
    return (pseudoRookAtt[eks] & bit(rt)) && !(betweenBB[eks][rt] & ((p.all ^ bit(from) ^ bit(rf)) | toBit));
}
// F9: an EP square counts toward the key only when a pawn of the side to
// move actually attacks it (can capture en passant, pseudo-legally). Squares
// from which a side-to-move pawn attacks p.ep are pawnAtt[p.side^1][p.ep].
static inline bool epPlayable(const Pos &p) {
    return p.ep >= 0 && (pawnAtt[p.side ^ 1][p.ep] & p.bb[p.side * 6 + PAWN]);
}

// Audit A: FIDE dead-position test (no legal sequence can mate), mirroring
// python-chess Board.is_insufficient_material(): no pawns/rooks/queens, and
// either at most one minor piece in total, or no knights and every bishop on
// the same square colour. KNN vs K and KN vs KN are NOT dead (a mating
// position exists with cooperation) and correctly return false.
// Used by gameOver() in uci.h (console play); available to eval/search tracks.
static inline bool insufficientMaterial(const Pos &p) {
    if (p.bb[PAWN] | p.bb[6 + PAWN] | p.bb[ROOK] | p.bb[6 + ROOK] | p.bb[QUEEN] | p.bb[6 + QUEEN]) return false;
    U64 knights = p.bb[KNIGHT] | p.bb[6 + KNIGHT];
    U64 bishops = p.bb[BISHOP] | p.bb[6 + BISHOP];
    if (knights) return popcnt(knights | bishops) <= 1;
    if (popcnt(bishops) <= 1) return true;
    int colour = -1;
    U64 b = bishops;
    while (b) {
        int sq = poplsb(b);
        int c = (((sq >> 3) + (sq & 7)) & 1);
        if (colour < 0) colour = c;
        else if (c != colour) return false;
    }
    return true;
}

// F7: strict FEN validation. Any malformed/illegal FEN degrades the whole
// position to the start position (orchestrator decision; matches the
// invalid-* expectations in tests/run_tests.py: board must show startpos).
// Valid FENs parse byte-identically to the historical setFen (same fields,
// same key terms). Castling rights are NOT cross-checked against king/rook
// home squares here -- that is F4's genMoves concern, and phantom-rights
// FENs must stay parseable so the F4 perft differentials remain meaningful.
static const char *STARTPOS_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";

static bool parseFenStrict(Pos &p, const string &fen) {
    memset(&p, 0, sizeof p);
    for (int i = 0; i < 64; i++) p.mb[i] = EMPTY;
    vector<string> tok;
    { istringstream ss(fen); string t; while (ss >> t) tok.push_back(t); }
    if (tok.size() < 4 || tok.size() > 6) return false; // board/side/castling/ep required
    auto numTok = [](const string &t, int &v) -> bool { // digits only; "-1"/"abc" rejected
        // Audit A: saturate instead of rejecting huge digit strings. Halfmove/
        // fullmove magnitudes are semantically irrelevant beyond the draw
        // threshold (fullmove is unused here; half is clamped below), and
        // python-chess-style parsers accept arbitrary magnitudes. Previously
        // >INT_MAX (or >10 digits) rejected the whole FEN, and exactly
        // INT_MAX halfmove reached makeMove's p.half++ (signed-overflow UB).
        if (t.empty()) return false;
        unsigned long long x = 0;
        for (char c : t) {
            if (!isdigit((unsigned char)c)) return false;
            unsigned d = (unsigned)(c - '0');
            if (x <= (18446744073709551615ULL - d) / 10ULL) x = x * 10ULL + d; // saturate at ULLONG_MAX
        }
        v = x > 2147483647ULL ? 2147483647 : (int)x; return true;
    };
    int hm = 0, fm = 1;
    if (tok.size() >= 5 && !numTok(tok[4], hm)) return false;
    if (tok.size() >= 6 && !numTok(tok[5], fm)) return false;
    (void)fm;
    if (tok[1] != "w" && tok[1] != "b") return false;
    p.side = (tok[1] == "b") ? BLACK : WHITE;
    // board: exactly 8 ranks x 8 files, piece letters pnbrqkPNBRQK, digits 1-8
    int kings[2] = {0, 0}, pawns[2] = {0, 0};
    int r = 7, f = 0;
    for (char ch : tok[0]) {
        if (ch == '/') { if (f != 8 || r == 0) return false; r--; f = 0; }
        else if (isdigit((unsigned char)ch)) {
            if (ch < '1' || ch > '8') return false;
            f += ch - '0'; if (f > 8) return false;
        } else {
            int pt = (int)string("pnbrqk").find((char)tolower((unsigned char)ch));
            if (pt < 0 || f >= 8 || r < 0) return false;
            int c = isupper((unsigned char)ch) ? WHITE : BLACK;
            if (pt == PAWN) { if (r == 0 || r == 7 || ++pawns[c] > 8) return false; }
            if (pt == KING && ++kings[c] > 1) return false;
            addPiece(p, c * 6 + pt, r * 8 + f); f++;
        }
    }
    if (r != 0 || f != 8 || kings[WHITE] != 1 || kings[BLACK] != 1) return false;
    // castling: "-" or unique chars in KQkq order (A-S1-03)
    p.castle = 0;
    if (tok[2] != "-") {
        int lastIdx = -1;
        for (char ch : tok[2]) {
            int idx = -1;
            if (ch == 'K') { idx = 0; p.castle |= 1; }
            else if (ch == 'Q') { idx = 1; p.castle |= 2; }
            else if (ch == 'k') { idx = 2; p.castle |= 4; }
            else if (ch == 'q') { idx = 3; p.castle |= 8; }
            else return false;
            if (idx <= lastIdx) return false; // duplicate or out-of-order
            lastIdx = idx;
        }
    }
    // en passant: "-" or file a-h, rank 6 (white to move) / 3 (black to move),
    // EP square empty, double-pushed pawn present behind it, and pawn origin
    // square empty (A-S1-03).
    p.ep = -1;
    if (tok[3] != "-") {
        if (tok[3].size() != 2) return false;
        int ef = tok[3][0] - 'a';
        char needRank = (p.side == WHITE) ? '6' : '3';
        if (ef < 0 || ef > 7 || tok[3][1] != needRank) return false;
        p.ep = (int8_t)(ef + (needRank - '1') * 8);
        if (p.mb[p.ep] != EMPTY) return false;
        int origin = ef + (p.side == WHITE ? 6 : 1) * 8;
        if (p.mb[origin] != EMPTY) return false;
        int behind = ef + (p.side == WHITE ? 4 : 3) * 8;
        int pushedPc = (p.side == WHITE ? BLACK : WHITE) * 6 + PAWN;
        if (p.mb[behind] != pushedPc) return false;
    }
    // Audit A: clamp halfmove at 1e6. Every value >=100 is draw-equivalent in
    // search/qsearch/gameOver (the half>=100 early return precedes the
    // repetition-window scan that subtracts p.half), real games stay <10000
    // plies, and the clamp keeps makeMove's p.half++ and the search window
    // arithmetic far from signed overflow for adversarial FEN input.
    p.half = (uint8_t)(hm > 200 ? 200 : hm);
    p.all = p.occ[0] | p.occ[1];
    // side-not-to-move king must not be in check (covers king adjacency too)
    if (attacked(p, kingSq(p, p.side ^ 1), p.side)) return false;
    p.key ^= zCastle[p.castle];
    if (epPlayable(p)) p.key ^= zEp[p.ep & 7];
    if (p.side == BLACK) p.key ^= zSide;
    return true;
}

static bool setFen(Pos &p, const string &fen) {
    Pos q;
    if (!parseFenStrict(q, fen)) {
        parseFenStrict(q, STARTPOS_FEN); // cannot fail
        p = q;
        return false;
    }
    p = q;
    return true;
}

// Applies a known-legal move to `p` without post-move self-check validation.
static inline void addNetDelta(Pos &p, int c, int dmg, int deg) {
    if (c == WHITE) { p.mgNet += dmg; p.egNet += deg; }
    else            { p.mgNet -= dmg; p.egNet -= deg; }
}
static inline void makeMoveLegal(Pos &p, int m) {
    int from = mfrom(m), to = mto(m), promo = mpromo(m), us = p.side, them = us ^ 1;
    int pc = p.mb[from], pt = pc - us * 6, cap = p.mb[to];
    if (__builtin_expect(p.ep >= 0, 0) && (pawnAtt[them][p.ep] & p.bb[us * 6 + PAWN])) p.key ^= zEp[p.ep & 7];
    if (p.half < 255) p.half++;
    if (__builtin_expect((m & EPF) != 0, 0)) {
        int cs = to + (us == WHITE ? -8 : 8);
        int capPc = them * 6 + PAWN;
        p.bb[capPc] ^= bit(cs); p.occ[them] ^= bit(cs); p.mb[cs] = EMPTY;
        p.key ^= zob[capPc][cs];
        addNetDelta(p, them, -mgT[them][PAWN][cs], -egT[them][PAWN][cs]);
        p.half = 0;
    } else if (cap != EMPTY) {
        int capPt = cap - them * 6;
        p.bb[cap] ^= bit(to); p.occ[them] ^= bit(to);
        p.key ^= zob[cap][to];
        addNetDelta(p, them, -mgT[them][capPt][to], -egT[them][capPt][to]);
        p.phase -= phIncTab[capPt];
        p.half = 0;
    }
    U64 fromTo = bit(from) | bit(to);
    p.occ[us] ^= fromTo;
    p.mb[from] = EMPTY;
    if (__builtin_expect(!promo, 1)) {
        p.bb[pc] ^= fromTo;
        p.mb[to] = pc;
        p.key ^= zob[pc][from] ^ zob[pc][to];
        addNetDelta(p, us, mgT[us][pt][to] - mgT[us][pt][from], egT[us][pt][to] - egT[us][pt][from]);
        if (pt == PAWN) p.half = 0;
    } else {
        int newPc = us * 6 + promo;
        p.bb[pc] ^= bit(from);
        p.bb[newPc] |= bit(to);
        p.mb[to] = newPc;
        p.key ^= zob[pc][from] ^ zob[newPc][to];
        addNetDelta(p, us, mgT[us][promo][to] - mgT[us][PAWN][from], egT[us][promo][to] - egT[us][PAWN][from]);
        p.phase += phIncTab[promo];
        p.half = 0;
    }
    if (__builtin_expect((m & CASF) != 0, 0)) {
        int rf = (to & 4) ? from + 3 : from - 4;
        int rt = (from + to) >> 1;
        int rPc = us * 6 + ROOK;
        U64 rFromTo = bit(rf) | bit(rt);
        p.bb[rPc] ^= rFromTo; p.occ[us] ^= rFromTo;
        p.mb[rf] = EMPTY; p.mb[rt] = rPc;
        p.key ^= zob[rPc][rf] ^ zob[rPc][rt];
        addNetDelta(p, us, mgT[us][ROOK][rt] - mgT[us][ROOK][rf], egT[us][ROOK][rt] - egT[us][ROOK][rf]);
    }
    if (__builtin_expect((m & DPF) != 0, 0)) {
        p.ep = (int8_t)((from + to) >> 1);
        if (pawnAtt[us][p.ep] & p.bb[them * 6 + PAWN]) p.key ^= zEp[p.ep & 7];
    } else {
        p.ep = -1;
    }
    if (p.castle) {
        int newCastle = p.castle & castleMask[from] & castleMask[to];
        if (newCastle != p.castle) {
            p.key ^= zCastle[p.castle] ^ zCastle[newCastle];
            p.castle = newCastle;
        }
    }
    p.side = them;
    p.key ^= zSide;
    p.all = p.occ[0] | p.occ[1];
}

// pseudo-legal make; returns false if mover's king is left in check
static bool makeMove(Pos &p, int m) {
    int us = p.side, them = us ^ 1;
    makeMoveLegal(p, m);
    return !attacked(p, kingSq(p, us), them);
}

// B2 (FINDINGS §1): capacity of every genMoves destination buffer.
// All callers allocate MAXGENMOVES slots (audit: parseMove here, book.h,
// syzygy.h tbMatchMove, search.h qsearch/search/think incl. derivative
// sc/seeA/cap/quiet/bad/legal lists, uci.h perft/countLegal/instant probes,
// gm.cpp divide, tests/*_probe.cpp). Exceptions staying at 256 are safe by
// construction, not by genMoves count: syzygy TB filter lists (bounded by
// Fathom's 193-move cap) and search()'s quietList[64] (insertion-capped).
// Bound proof for parser-valid positions (exactly 1 king/side, <=8 pawns/
// side, side-not-to-move king not in check -- parseFenStrict): with s own
// sliders (B/R/Q), k knights, p pawns and T=63-p-s-k non-own squares, pseudo
// moves total <= min(27s,8T) [<=27/slider; <=2 sliders per target per line,
// 4 lines per target] + min(8k,8T) [<=8/knight; <=8 knight-sources/target]
// + 12p [promo pawn max: 2 capture targets x4 + push x4; other pawns <=4]
// + 10 [king <=8 + castling <=2]. If s>=8: <=8T+8k+12p+10 = 514+4p-8s <=482.
// If s<=7: <=27s+4(k+T)+12p+10 = 262+23s+8p <=487. So <=487 < 512 always:
// the per-write guard below never truncates a parser-valid position, and
// caps any other Pos at the buffer size instead of overflowing it. (The
// often-claimed <=249/256 ceilings are false for parser-valid FENs: the
// 265-move MONSTER_FEN in tests/study_b2_gen220_test.py is accepted by
// parseFenStrict; the old n>=220 guard truncated the repro at 225/233.)
static constexpr int MAXGENMOVES = 512;

template<int Pt, bool Caps, typename Emit>
static inline bool genPseudoPiece(const Pos &p, U64 opp, U64 targets, Emit &&emit) {
    int us = p.side;
    U64 b = p.bb[us * 6 + Pt];
    while (b) {
        int from = poplsb(b);
        U64 a;
        if constexpr (Pt == KNIGHT) a = knightAtt[from] & targets;
        else if constexpr (Pt == BISHOP) {
            if (Caps && !(pseudoBishopAtt[from] & opp)) continue;
            a = bishopAtt(from, p.all) & targets;
        } else if constexpr (Pt == ROOK) {
            if (Caps && !(pseudoRookAtt[from] & opp)) continue;
            a = rookAtt(from, p.all) & targets;
        } else if constexpr (Pt == QUEEN) {
            if constexpr (Caps) {
                a = 0;
                if (pseudoBishopAtt[from] & opp) a |= bishopAtt(from, p.all);
                if (pseudoRookAtt[from] & opp) a |= rookAtt(from, p.all);
                a &= opp;
            } else {
                a = (bishopAtt(from, p.all) | rookAtt(from, p.all)) & targets;
            }
        } else {
            a = kingAtt[from] & targets;
        }
        while (a) { if (!emit(from | (poplsb(a) << 6))) return false; }
    }
    return true;
}

template<typename Emit>
static inline bool emitPromos(int from, int to, Emit &&emit) {
    if (!emit(from | (to << 6) | (QUEEN << 12))) return false;
    if (!emit(from | (to << 6) | (ROOK << 12))) return false;
    if (!emit(from | (to << 6) | (BISHOP << 12))) return false;
    return emit(from | (to << 6) | (KNIGHT << 12));
}

template<bool Caps>
static int genMovesImpl(const Pos &p, int *mv, int chkKnown) {
    int n = 0, us = p.side, them = us ^ 1;
    U64 own = p.occ[us], opp = p.occ[them], all = p.all;
    U64 targets = Caps ? opp : ~own;
    auto emit = [&](int m) -> bool { if (__builtin_expect(n >= MAXGENMOVES, 0)) return false; mv[n++] = m; return true; }; // B2 per-write guard (see MAXGENMOVES proof above)
    if (!genPseudoPiece<KNIGHT, Caps>(p, opp, targets, emit)) return n;
    if (!genPseudoPiece<BISHOP, Caps>(p, opp, targets, emit)) return n;
    if (!genPseudoPiece<ROOK, Caps>(p, opp, targets, emit)) return n;
    if (!genPseudoPiece<QUEEN, Caps>(p, opp, targets, emit)) return n;
    if (!genPseudoPiece<KING, Caps>(p, opp, targets, emit)) return n;
    U64 pawns = p.bb[us * 6 + PAWN];
    if (pawns) {
        int up = us == WHITE ? 8 : -8, promoR = us == WHITE ? 6 : 1, startR = us == WHITE ? 1 : 6;
        U64 epBit = p.ep >= 0 ? bit(p.ep) : 0ULL;
        while (pawns) {
            int from = poplsb(pawns), r = from >> 3;
            U64 a = pawnAtt[us][from] & opp;
            while (a) {
                int to = poplsb(a);
                if (r == promoR) { if (!emitPromos(from, to, emit)) return n; } // F10: underpromotions in caps mode too
                else if (!emit(from | (to << 6))) return n;
            }
            if (epBit && (pawnAtt[us][from] & epBit)) { if (!emit(from | (p.ep << 6) | EPF)) return n; }
            if (!Caps || r == promoR) {
                int to = from + up;
                if (!(all & bit(to))) {
                    if (r == promoR) { if (!emitPromos(from, to, emit)) return n; }
                    else if constexpr (!Caps) {
                        if (!emit(from | (to << 6))) return n;
                        if (r == startR && !(all & bit(to + up))) { if (!emit(from | ((to + up) << 6) | DPF)) return n; }
                    }
                }
            }
        }
    }
    if (!Caps && p.castle && chkKnown != 1) {
        if (us == WHITE) {
            if ((p.castle & 1) && p.mb[4] == WHITE * 6 + KING && p.mb[7] == WHITE * 6 + ROOK && !(all & (bit(5) | bit(6))) && (chkKnown == 0 || !attacked(p, 4, BLACK)) && !attacked(p, 5, BLACK) && !attacked(p, 6, BLACK)) if (!emit(4 | (6 << 6) | CASF)) return n;
            if ((p.castle & 2) && p.mb[4] == WHITE * 6 + KING && p.mb[0] == WHITE * 6 + ROOK && !(all & (bit(1) | bit(2) | bit(3))) && (chkKnown == 0 || !attacked(p, 4, BLACK)) && !attacked(p, 3, BLACK) && !attacked(p, 2, BLACK)) if (!emit(4 | (2 << 6) | CASF)) return n;
        } else {
            if ((p.castle & 4) && p.mb[60] == BLACK * 6 + KING && p.mb[63] == BLACK * 6 + ROOK && !(all & (bit(61) | bit(62))) && (chkKnown == 0 || !attacked(p, 60, WHITE)) && !attacked(p, 61, WHITE) && !attacked(p, 62, WHITE)) if (!emit(60 | (62 << 6) | CASF)) return n;
            if ((p.castle & 8) && p.mb[60] == BLACK * 6 + KING && p.mb[56] == BLACK * 6 + ROOK && !(all & (bit(57) | bit(58) | bit(59))) && (chkKnown == 0 || !attacked(p, 60, WHITE)) && !attacked(p, 59, WHITE) && !attacked(p, 58, WHITE)) if (!emit(60 | (58 << 6) | CASF)) return n;
        }
    }
    return n;
}
static int genMoves(const Pos &p, int *mv, bool caps, int chkKnown = -1) {
    return caps ? genMovesImpl<true>(p, mv, chkKnown) : genMovesImpl<false>(p, mv, chkKnown);
}

template<int Pt, bool InCheck, typename Emit>
static inline bool genLegalPiece(const Pos &p, const PinInfo &pi, U64 targets, Emit &&emit) {
    int us = p.side;
    U64 b = p.bb[us * 6 + Pt];
    if constexpr (InCheck || Pt == KNIGHT) b &= ~pi.pinned;
    while (b) {
        int from = poplsb(b);
        U64 a;
        if constexpr (Pt == KNIGHT) a = knightAtt[from];
        else if constexpr (Pt == BISHOP) a = bishopAtt(from, p.all);
        else if constexpr (Pt == ROOK) a = rookAtt(from, p.all);
        else a = bishopAtt(from, p.all) | rookAtt(from, p.all);
        a &= targets;
        if constexpr (!InCheck && Pt != KNIGHT) {
            if (pi.pinned & bit(from)) a &= lineBB[pi.ksq][from];
        }
        while (a) { if (!emit(from | (poplsb(a) << 6))) return false; }
    }
    return true;
}

// Generates legal moves in exact pseudo-legal emission order using `pi`. Used by
// perft, root single-move detection, and terminal 50-move scans.
static int genLegalMoves(const Pos &p, int *mv, bool caps, const PinInfo &pi) {
    int n = 0, us = p.side, them = us ^ 1, ksq = pi.ksq;
    U64 own = p.occ[us], opp = p.occ[them], all = p.all;
    U64 targets = caps ? opp : ~own;
    auto emit = [&](int m) -> bool { if (__builtin_expect(n >= MAXGENMOVES, 0)) return false; mv[n++] = m; return true; };
    auto emitKing = [&]() -> bool {
        U64 occNoK = all ^ bit(ksq);
        for (U64 a = kingAtt[ksq] & targets; a;) {
            int to = poplsb(a);
            if (!attackedOcc(p, to, them, occNoK) && !emit(ksq | (to << 6))) return false;
        }
        return true;
    };
    if (pi.doubleCheck) { emitKing(); return n; }
    if (pi.checkers) {
        U64 tMask = targets & pi.checkMask;
        if (!genLegalPiece<KNIGHT, true>(p, pi, tMask, emit)) return n;
        if (!genLegalPiece<BISHOP, true>(p, pi, tMask, emit)) return n;
        if (!genLegalPiece<ROOK, true>(p, pi, tMask, emit)) return n;
        if (!genLegalPiece<QUEEN, true>(p, pi, tMask, emit)) return n;
        if (!emitKing()) return n;
        U64 pawns = p.bb[us * 6 + PAWN] & ~pi.pinned;
        if (pawns) {
            int up = us == WHITE ? 8 : -8, promoR = us == WHITE ? 6 : 1, startR = us == WHITE ? 1 : 6;
            U64 epBit = p.ep >= 0 ? bit(p.ep) : 0ULL;
            while (pawns) {
                int from = poplsb(pawns), r = from >> 3;
                U64 a = pawnAtt[us][from] & opp & pi.checkMask;
                while (a) {
                    int to = poplsb(a);
                    if (r == promoR) { if (!emitPromos(from, to, emit)) return n; }
                    else if (!emit(from | (to << 6))) return n;
                }
                if (epBit && (pawnAtt[us][from] & epBit) && epIsLegal(p, ksq, from, p.ep)) {
                    if (!emit(from | (p.ep << 6) | EPF)) return n;
                }
                if (!caps || r == promoR) {
                    int to = from + up;
                    if (!(all & bit(to))) {
                        if (r == promoR) {
                            if ((pi.checkMask & bit(to)) && !emitPromos(from, to, emit)) return n;
                        } else {
                            if ((pi.checkMask & bit(to)) && !emit(from | (to << 6))) return n;
                            if (r == startR && !(all & bit(to + up)) && (pi.checkMask & bit(to + up))) {
                                if (!emit(from | ((to + up) << 6) | DPF)) return n;
                            }
                        }
                    }
                }
            }
        }
        return n;
    }
    if (!genLegalPiece<KNIGHT, false>(p, pi, targets, emit)) return n;
    if (!genLegalPiece<BISHOP, false>(p, pi, targets, emit)) return n;
    if (!genLegalPiece<ROOK, false>(p, pi, targets, emit)) return n;
    if (!genLegalPiece<QUEEN, false>(p, pi, targets, emit)) return n;
    if (!emitKing()) return n;
    U64 pawns = p.bb[us * 6 + PAWN];
    if (pawns) {
        int up = us == WHITE ? 8 : -8, promoR = us == WHITE ? 6 : 1, startR = us == WHITE ? 1 : 6;
        U64 epBit = p.ep >= 0 ? bit(p.ep) : 0ULL;
        while (pawns) {
            int from = poplsb(pawns), r = from >> 3;
            U64 pinLine = (pi.pinned & bit(from)) ? lineBB[ksq][from] : ~0ULL;
            U64 a = pawnAtt[us][from] & opp & pinLine;
            while (a) {
                int to = poplsb(a);
                if (r == promoR) { if (!emitPromos(from, to, emit)) return n; }
                else if (!emit(from | (to << 6))) return n;
            }
            if (epBit && (pawnAtt[us][from] & epBit) && epIsLegal(p, ksq, from, p.ep)) {
                if (!emit(from | (p.ep << 6) | EPF)) return n;
            }
            if (!caps || r == promoR) {
                int to = from + up;
                if (!(all & bit(to)) && (pinLine & bit(to))) {
                    if (r == promoR) { if (!emitPromos(from, to, emit)) return n; }
                    else {
                        if (!emit(from | (to << 6))) return n;
                        if (r == startR && !(all & bit(to + up)) && (pinLine & bit(to + up))) {
                            if (!emit(from | ((to + up) << 6) | DPF)) return n;
                        }
                    }
                }
            }
        }
    }
    if (!caps && p.castle) {
        if (us == WHITE) {
            if ((p.castle & 1) && ksq == 4 && p.mb[7] == WHITE * 6 + ROOK && !(all & (bit(5) | bit(6))) && !attacked(p, 5, BLACK) && !attacked(p, 6, BLACK)) if (!emit(4 | (6 << 6) | CASF)) return n;
            if ((p.castle & 2) && ksq == 4 && p.mb[0] == WHITE * 6 + ROOK && !(all & (bit(1) | bit(2) | bit(3))) && !attacked(p, 3, BLACK) && !attacked(p, 2, BLACK)) if (!emit(4 | (2 << 6) | CASF)) return n;
        } else {
            if ((p.castle & 4) && ksq == 60 && p.mb[63] == BLACK * 6 + ROOK && !(all & (bit(61) | bit(62))) && !attacked(p, 61, WHITE) && !attacked(p, 62, WHITE)) if (!emit(60 | (62 << 6) | CASF)) return n;
            if ((p.castle & 8) && ksq == 60 && p.mb[56] == BLACK * 6 + ROOK && !(all & (bit(57) | bit(58) | bit(59))) && !attacked(p, 59, WHITE) && !attacked(p, 58, WHITE)) if (!emit(60 | (58 << 6) | CASF)) return n;
        }
    }
    return n;
}

static string moveStr(int m) {
    string s; s += char('a' + (mfrom(m) & 7)); s += char('1' + (mfrom(m) >> 3));
    s += char('a' + (mto(m) & 7)); s += char('1' + (mto(m) >> 3));
    if (mpromo(m)) s += "pnbrqk"[mpromo(m)];
    return s;
}
static int parseMove(const Pos &p, string_view s) {
    if (s.size() < 4 || s.size() > 5) return 0;
    if (s[0] < 'a' || s[0] > 'h' || s[1] < '1' || s[1] > '8' ||
        s[2] < 'a' || s[2] > 'h' || s[3] < '1' || s[3] > '8') return 0;
    int from = (s[0] - 'a') | ((s[1] - '1') << 3);
    int to = (s[2] - 'a') | ((s[3] - '1') << 3);
    int promo = 0;
    if (s.size() == 5) {
        switch (s[4]) {
            case 'n': promo = KNIGHT; break;
            case 'b': promo = BISHOP; break;
            case 'r': promo = ROOK; break;
            case 'q': promo = QUEEN; break;
            default: return 0;
        }
    }
    int mv[MAXGENMOVES], n = genMoves(p, mv, false);
    for (int i = 0; i < n; i++) {
        if (mfrom(mv[i]) == from && mto(mv[i]) == to && mpromo(mv[i]) == promo) {
            Pos q = p;
            if (makeMove(q, mv[i])) return mv[i];
        }
    }
    return 0;
}
