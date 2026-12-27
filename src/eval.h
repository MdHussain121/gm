#pragma once
// Unity-build header (Section 8): included exactly once, in order, by the root
// gm.cpp translation unit. Not for standalone inclusion -- see README.md
// "Architecture" for the trade-off and the migration path to .cpp modules.
// Code in this file is moved VERBATIM from the pre-split single-file gm.cpp
// (backup: tests/gm_pre_s8.cpp); no logic was edited in the split.
// PeSTO tables, written from White's view with a8 = index 0
static const int MGV[6] = {82, 337, 365, 477, 1025, 0}, EGV[6] = {94, 281, 297, 512, 936, 0};
static const int MGP[6][64] = {
{0,0,0,0,0,0,0,0, 98,134,61,95,68,126,34,-11, -6,7,26,31,65,56,25,-20, -14,13,6,21,23,12,17,-23,
 -27,-2,-5,12,17,6,10,-25, -26,-4,-4,-10,3,3,33,-12, -35,-1,-20,-23,-15,24,38,-22, 0,0,0,0,0,0,0,0},
{-167,-89,-34,-49,61,-97,-15,-107, -73,-41,72,36,23,62,7,-17, -47,60,37,65,84,129,73,44, -9,17,19,53,37,69,18,22,
 -13,4,16,13,28,19,21,-8, -23,-9,12,10,19,17,25,-16, -29,-53,-12,-3,-1,18,-14,-19, -105,-21,-58,-33,-17,-28,-19,-23},
{-29,4,-82,-37,-25,-42,7,-8, -26,16,-18,-13,30,59,18,-47, -16,37,43,40,35,50,37,-2, -4,5,19,50,37,37,7,-2,
 -6,13,13,26,34,12,10,4, 0,15,15,15,14,27,18,10, 4,15,16,0,7,21,33,1, -33,-3,-14,-21,-13,-12,-39,-21},
{32,42,32,51,63,9,31,43, 27,32,58,62,80,67,26,44, -5,19,26,36,17,45,61,16, -24,-11,7,26,24,35,-8,-20,
 -36,-26,-12,-1,9,-7,6,-23, -45,-25,-16,-17,3,0,-5,-33, -44,-16,-20,-9,-1,11,-6,-71, -19,-13,1,17,16,7,-37,-26},
{-28,0,29,12,59,44,43,45, -24,-39,-5,1,-16,57,28,54, -13,-17,7,8,29,56,47,57, -27,-27,-16,-16,-1,17,-2,1,
 -9,-26,-9,-10,-2,-4,3,-3, -14,2,-11,-2,-5,2,14,5, -35,-8,11,2,8,15,-3,1, -1,-18,-9,10,-15,-25,-31,-50},
{-65,23,16,-15,-56,-34,2,13, 29,-1,-20,-7,-8,-4,-38,-29, -9,24,2,-16,-20,6,22,-22, -17,-20,-12,-27,-30,-25,-14,-36,
 -49,-1,-27,-39,-46,-44,-33,-51, -14,-14,-22,-46,-44,-30,-15,-27, 1,7,-8,-64,-43,-16,9,8, -15,36,12,-54,8,-28,24,14}};
static const int EGP[6][64] = {
{0,0,0,0,0,0,0,0, 178,173,158,134,147,132,165,187, 94,100,85,67,56,53,82,84, 32,24,13,5,-2,4,17,17,
 13,9,-3,-7,-7,-8,3,-1, 4,7,-6,1,0,-5,-1,-8, 13,8,8,10,13,0,2,-7, 0,0,0,0,0,0,0,0},
{-58,-38,-13,-28,-31,-27,-63,-99, -25,-8,-25,-2,-9,-25,-24,-52, -24,-20,10,9,-1,-9,-19,-41, -17,3,22,22,22,11,8,-18,
 -18,-6,16,25,16,17,4,-18, -23,-3,-1,15,10,-3,-20,-22, -42,-20,-10,-5,-2,-20,-23,-44, -29,-51,-23,-15,-22,-18,-50,-64},
{-14,-21,-11,-8,-7,-9,-17,-24, -8,-4,7,-12,-3,-13,-4,-14, 2,-8,0,-1,-2,6,0,4, -3,9,12,9,14,10,3,2,
 -6,3,13,19,7,10,-3,-9, -12,-3,8,10,13,3,-7,-15, -14,-18,-7,-1,4,-9,-15,-27, -23,-9,-23,-5,-9,-16,-5,-17},
{13,10,18,15,12,12,8,5, 11,13,13,11,-3,3,8,3, 7,7,7,5,4,-3,-5,-3, 4,3,13,1,2,1,-1,2,
 3,5,8,4,-5,-6,-8,-11, -4,0,-5,-1,-7,-12,-8,-16, -6,-6,0,2,-9,-9,-11,-3, -9,2,3,-1,-5,-13,4,-20},
{-9,22,22,27,27,19,10,20, -17,20,32,41,58,25,30,0, -20,6,9,49,47,35,19,9, 3,22,24,45,57,40,57,36,
 -18,28,19,47,31,34,39,23, -16,-27,15,6,9,17,10,5, -22,-23,-30,-16,-16,-23,-36,-32, -33,-28,-22,-43,-5,-32,-20,-41},
{-74,-35,-18,-18,-11,15,4,-17, -12,17,14,17,17,38,23,11, 10,17,23,15,20,45,44,13, -8,22,24,27,26,33,26,3,
 -18,-4,21,24,27,23,9,-11, -19,-3,11,21,23,16,7,-9, -27,-11,4,13,14,4,-5,-17, -53,-34,-21,-11,-28,-14,-24,-43}};
// mgT/egT are declared in position.h (addPiece/delPiece maintain Pos sums from them).

// initAll() evaluation-table portion, extracted verbatim (body unchanged).
static void initEvalTables() {
    for (int pt = 0; pt < 6; pt++) for (int sq = 0; sq < 64; sq++) {
        mgT[WHITE][pt][sq] = MGV[pt] + MGP[pt][sq ^ 56]; egT[WHITE][pt][sq] = EGV[pt] + EGP[pt][sq ^ 56];
        mgT[BLACK][pt][sq] = MGV[pt] + MGP[pt][sq];      egT[BLACK][pt][sq] = EGV[pt] + EGP[pt][sq];
    }
}
// ---------------------------------------------------------------- evaluation
// Section-6 runtime UCI spin options. Defaults are exactly the former literals, so
// bench/play behaviour at defaults is unchanged (bench signature preserved).
// Ranges enforced in the setoption parser (below).
static int optAspirationDelta = 20;
static int optRfpMargin = 85;
static int optNullRBase = 3;
static int optNullRDepthDiv = 4;
static int optNullEvalDiv = 200;
static int optFutilityBase = 100;
static int optFutilitySlope = 110;
static int optLmpBase = 3;
static int optDeltaMargin = 200;
static int optTempo = 10;
static int optThreatScale = 100; // percent; multiplies GM_EVAL2 pawn-threat penalties
static int optPasserTune = 1;  // E03: blocked passer scaling, rook behind passer, rule of the square
static int optMoveOverhead = 10; // ms reserved for GUI/network latency (Section 7); 10 = former hardcoded margin
// EvalSplit (Round-2 Phase 1 Task 1a): runtime split of the GM_EVAL2 pack into
// two independently gated groups. Time-box Step 1: EvalPositional OFF by
// default (0) -- measured -8.7 Elo @400g in audit, retest after Texel.
// EvalEndgame stays ON (1). (Historical 1/1 reproduced legacy GM_EVAL2=1
// arithmetic exactly, bench signature preserved at the time.)
static int optEvalEndgame = 1;    // GM_EVAL2 correctness/endgame terms: KPK corner/front scaling, opposite-colour bishop drawishness, same-colour bishop scaling
static int optEvalPositional = 0; // GM_EVAL2 positional terms: pawn threats, knight outposts, rook-on-7th (+per-pawn), connected pawns
// Track-F per-term ablations of the EvalPositional bundle (bundle proven harmful
// as a whole: -8.7 Elo @400g; Texel-scaled variant -45 @202g, DECISIONS.md).
// Each gate ANDs with optEvalPositional; all default 1 so EvalPositional=1
// reproduces the shipped bundle arithmetic exactly (bench OFF unaffected).
static int optPosThreat = 1;    // pawn-threat penalty on pieces en prise to a pawn (ThreatScale %)
static int optPosOutpost = 1;   // knight outpost bonus (pawn-supported, relRank>=3)
static int optPosRook7 = 1;     // rook on relative 7th: base + per enemy pawn on that rank
static int optPosConnected = 1; // connected-pawn bonus (inside pawnTT; included in its tag)
// Section-4 flagged eval pack (-DGM_EVAL2; 0 => pristine eval). Master compile-time
// flag: GM_EVAL2=0 disables BOTH groups below regardless of the runtime spins;
// GM_EVAL2=1 lets optEvalEndgame/optEvalPositional gate their groups at runtime.
// Every term remains colour-relative, so evaluate(flip(p)) == evaluate(p) holds
// for all four spin combinations. Exact rules are at each #if GM_EVAL2 site.
#ifndef GM_EVAL2
#define GM_EVAL2 1
#endif
struct PawnEntry {
    U64 wp, bp;
    U64 passed;
    int16_t mgDiff, egDiff;
    uint8_t pawnFiles[2];
    uint8_t tag;
};
static constexpr int PAWN_TT_SIZE = 16384;
static constexpr int PAWN_TT_MASK = PAWN_TT_SIZE - 1;
static thread_local PawnEntry *gmPawnTTPtr = nullptr;
static inline void bindPawnTT(PawnEntry *ptr) { gmPawnTTPtr = ptr; }

#ifdef GM_STATS
// Lightweight thread-local pointer hooks bound by search.h ThreadData::stats.
// Compiled out completely when GM_STATS is undefined (zero overhead).
static thread_local long long *gmPawnTTProbesPtr = nullptr;
static thread_local long long *gmPawnTTHitsPtr = nullptr;
static thread_local long long *gmPawnTTMissesPtr = nullptr;
#endif

static int evaluate(const Pos &p) {
    U64 wp = p.bb[PAWN], bp = p.bb[6 + PAWN];
    U64 pawnsAll = wp | bp;
    U64 heavy = p.bb[ROOK] | p.bb[6 + ROOK] | p.bb[QUEEN] | p.bb[6 + QUEEN];
    U64 minors = p.bb[KNIGHT] | p.bb[BISHOP] | p.bb[6 + KNIGHT] | p.bb[6 + BISHOP];
    if (!pawnsAll && !heavy && !(minors & (minors - 1))) return 0;
    static const int mobBase[6] = {0, 4, 6, 7, 13, 0}, mobMg[6] = {0, 4, 5, 2, 1, 0}, mobEg[6] = {0, 4, 5, 4, 2, 0};
    static const int passMg[8] = {0, 2, 5, 12, 30, 60, 100, 0}, passEg[8] = {0, 8, 16, 32, 64, 110, 170, 0};
    static const int atkW[6] = {0, 2, 2, 3, 5, 0};
#if GM_EVAL2
    static const int outMg[8] = {0, 0, 0, 12, 22, 32, 42, 0}, outEg[8] = {0, 0, 0, 6, 11, 16, 21, 0};
    static const int thrMg[6] = {0, 14, 14, 22, 35, 0}, thrEg[6] = {0, 12, 12, 18, 28, 0};
    static const int connMg[8] = {0, 0, 2, 4, 7, 11, 15, 0}, connEg[8] = {0, 0, 2, 5, 9, 13, 17, 0};
#endif
    int mg[2] = {p.mgNet, 0}, eg[2] = {p.egNet, 0}, ph = p.phase; // base sums maintained incrementally in addPiece/delPiece
    uint8_t pawnFiles[2] = {0, 0};
    U64 passedPawns = 0;
    if (pawnsAll) {
        U64 pk = wp * 0x9E3779B97F4A7C15ULL ^ bp * 0xBF58476D1CE4E5B9ULL;
        pk ^= pk >> 32;
#ifdef GM_STATS
        if (gmPawnTTProbesPtr) (*gmPawnTTProbesPtr)++;
#endif
        PawnEntry &pe = gmPawnTTPtr[pk & PAWN_TT_MASK];
        uint8_t tag = (uint8_t)((optEvalPositional && optPosConnected) ? 2 : 1);
        if (pe.wp != wp || pe.bp != bp || pe.tag != tag) {
#ifdef GM_STATS
            if (gmPawnTTMissesPtr) (*gmPawnTTMissesPtr)++;
#endif
            int pmg[2] = {0, 0}, peg[2] = {0, 0};
            uint8_t pf[2] = {0, 0};
            U64 pbb = 0;
            for (int c = 0; c < 2; c++) {
                U64 ownP = p.bb[c * 6 + PAWN], oppP = p.bb[(c ^ 1) * 6 + PAWN];
                U64 b = ownP;
                while (b) {
                    int sq = poplsb(b), f = sq & 7;
                    pf[c] |= (uint8_t)(1u << f);
                    if (!(passedMask[c][sq] & oppP) && !(fileMask[f] & ownP & passedMask[c][sq])) {
                        int rank = c == WHITE ? (sq >> 3) : 7 - (sq >> 3);
                        pmg[c] += passMg[rank]; peg[c] += passEg[rank];
                        pbb |= bit(sq);
                    }
#if GM_EVAL2
                    // EvalSplit/Positional: connected pawns.
                    if (__builtin_expect(optEvalPositional && optPosConnected, 0)) { // Connected pawn: own pawn diagonally behind (relRank>=1 guards the shift).
                        int relRank = c == WHITE ? (sq >> 3) : 7 - (sq >> 3);
                        bool conn = false;
                        if (relRank >= 1) {
                            if (c == WHITE) conn = ((f > 0 && (ownP & bit(sq - 9))) || (f < 7 && (ownP & bit(sq - 7))));
                            else conn = ((f > 0 && (ownP & bit(sq + 7))) || (f < 7 && (ownP & bit(sq + 9))));
                        }
                        if (conn) { pmg[c] += connMg[relRank]; peg[c] += connEg[relRank]; }
                    } // EvalSplit/Positional
#endif
                    U64 fp = fileMask[f] & ownP;
                    if (fp & (fp - 1)) { pmg[c] -= 6; peg[c] -= 12; }
                    if (!(adjFiles[f] & ownP)) { pmg[c] -= 10; peg[c] -= 14; }
                }
            }
            pe.wp = wp; pe.bp = bp; pe.passed = pbb;
            pe.mgDiff = (int16_t)(pmg[0] - pmg[1]);
            pe.egDiff = (int16_t)(peg[0] - peg[1]);
            pe.pawnFiles[0] = pf[0]; pe.pawnFiles[1] = pf[1];
            pe.tag = tag;
        }
#ifdef GM_STATS
        else if (gmPawnTTHitsPtr) (*gmPawnTTHitsPtr)++;
#endif
        mg[0] += pe.mgDiff; eg[0] += pe.egDiff;
        pawnFiles[0] = pe.pawnFiles[0]; pawnFiles[1] = pe.pawnFiles[1];
        passedPawns = pe.passed;
    }
    int ksq[2] = {p.bb[KING] ? lsb(p.bb[KING]) : -1, p.bb[6 + KING] ? lsb(p.bb[6 + KING]) : -1};
    U64 kz[2] = {0, 0};
    if (ksq[WHITE] >= 0) kz[WHITE] = kingAtt[ksq[WHITE]] | bit(ksq[WHITE]) | (kingAtt[ksq[WHITE]] << 8);
    if (ksq[BLACK] >= 0) kz[BLACK] = kingAtt[ksq[BLACK]] | bit(ksq[BLACK]) | (kingAtt[ksq[BLACK]] >> 8);
    int kingAtkCnt[2] = {0, 0}, kingAtkW[2] = {0, 0};
    U64 wpAtt = ((wp & ~FILE_A) << 7) | ((wp & ~FILE_H) << 9);
    U64 bpAtt = ((bp & ~FILE_A) >> 9) | ((bp & ~FILE_H) >> 7);
    U64 enemyPawnAtt[2] = {bpAtt, wpAtt};
    for (int c = 0; c < 2; c++) {
        U64 ownP = p.bb[c * 6 + PAWN], oppP = p.bb[(c ^ 1) * 6 + PAWN];
        U64 mobMask = ~(p.occ[c] | enemyPawnAtt[c]);
        for (int pt = KNIGHT; pt <= QUEEN; pt++) {
            U64 b = p.bb[c * 6 + pt];
            while (b) {
                int sq = poplsb(b), f = sq & 7;
                {
                    U64 att = attacksOf(pt, sq, p.all);
                    int cnt = popcnt(att & mobMask);
                    mg[c] += (cnt - mobBase[pt]) * mobMg[pt]; eg[c] += (cnt - mobBase[pt]) * mobEg[pt];
                    if (att & kz[c ^ 1]) {
                        kingAtkCnt[c ^ 1]++;
                        kingAtkW[c ^ 1] += atkW[pt];
                    }
#if GM_EVAL2
                    // EvalSplit/Positional: pawn-threat + knight outpost (see optEvalPositional).
                    if (__builtin_expect(optEvalPositional, 0)) {
                    // Pawn-threat: piece itself en prise to a pawn (mobility above only discounts destinations).
                    if (optPosThreat && (enemyPawnAtt[c] & bit(sq))) { mg[c] -= thrMg[pt] * optThreatScale / 100; eg[c] -= thrEg[pt] * optThreatScale / 100; }
                    if (optPosOutpost && pt == KNIGHT) {
                        // Knight outpost: own-pawn-supported, not pawn-attacked, relRank >= 3.
                        // pawnAtt[c^1][sq] = squares an enemy pawn on sq would attack = own supporters.
                        int relRank = c == WHITE ? (sq >> 3) : 7 - (sq >> 3);
                        if (relRank >= 3 && !(enemyPawnAtt[c] & bit(sq)) && (pawnAtt[c ^ 1][sq] & ownP)) { mg[c] += outMg[relRank]; eg[c] += outEg[relRank]; }
                    }
                    } // EvalSplit/Positional
#endif
                    if (pt == ROOK) {
                        if (!((pawnFiles[c] >> f) & 1)) {
                            if (!((pawnFiles[c ^ 1] >> f) & 1)) { mg[c] += 25; eg[c] += 10; } else { mg[c] += 10; eg[c] += 5; }
                        }
#if GM_EVAL2
                        // EvalSplit/Positional: rook on relative 7th rank.
                        if (__builtin_expect(optEvalPositional && optPosRook7, 0)) { // Rook on relative 7th rank: base + per enemy pawn sitting on that rank.
                            int relRank = c == WHITE ? (sq >> 3) : 7 - (sq >> 3);
                            if (relRank == 6) {
                                int cnt7 = 0; U64 ep7 = oppP;
                                while (ep7) { int s7 = poplsb(ep7); if ((s7 >> 3) == (sq >> 3)) cnt7++; }
                                mg[c] += 20 + 8 * cnt7; eg[c] += 12 + 6 * cnt7;
                            }
                        } // EvalSplit/Positional
#endif
                    }
                }
            }
        }
        { // King adjacency term (formerly the pt==KING arm of the loop above):
          // iterate every king bit so illegal multi-king Pos sums are preserved.
            U64 kb = p.bb[c * 6 + KING];
            while (kb) { int ks = poplsb(kb); mg[c] += 8 * popcnt(kingAtt[ks] & ownP); }
        }
        if (ksq[c] >= 0) {
            int kf = ksq[c] & 7, kr = c == WHITE ? (ksq[c] >> 3) : 7 - (ksq[c] >> 3);
            if (kr <= 2) {
                int fLo = kf > 0 ? kf - 1 : 0, fHi = kf < 7 ? kf + 1 : 7;
                for (int ff = fLo; ff <= fHi; ff++) {
                    if (!((pawnFiles[c] >> ff) & 1)) {
                        if (!((pawnFiles[c ^ 1] >> ff) & 1)) mg[c] -= (ff == kf ? 20 : 12);
                        else mg[c] -= (ff == kf ? 10 : 6);
                    }
                }
            }
        }
        if (passedPawns) {
            U64 pb = passedPawns & ownP;
            while (pb) {
                int sq = poplsb(pb);
                int rank = c == WHITE ? (sq >> 3) : 7 - (sq >> 3);
                int stopSq = sq + (c == WHITE ? 8 : -8);
                int f = sq & 7;
                bool enemyBlocked = false;
                if (stopSq >= 0 && stopSq < 64) {
                    if (p.occ[c ^ 1] & bit(stopSq)) {
                        enemyBlocked = true;
                        mg[c] -= passMg[rank] / 3;
                        eg[c] -= optPasserTune ? passEg[rank] / 2 : passEg[rank] / 3;
                    }
                    else if (p.occ[c] & bit(stopSq)) { eg[c] -= passEg[rank] / 6; }
                    if (rank >= 3 && ksq[0] >= 0 && ksq[1] >= 0) {
                        int dOwn = max(abs((ksq[c] & 7) - (stopSq & 7)), abs((ksq[c] >> 3) - (stopSq >> 3)));
                        int dOpp = max(abs((ksq[c ^ 1] & 7) - (stopSq & 7)), abs((ksq[c ^ 1] >> 3) - (stopSq >> 3)));
                        int kBonus = (dOpp * 5 - dOwn * 3) * (rank - 2);
                        eg[c] += (optPasserTune && enemyBlocked && kBonus > 0) ? (kBonus / 2) : kBonus;
                    }
                }
                if (pawnAtt[c ^ 1][sq] & ownP) { mg[c] += rank * 2; eg[c] += rank * 4; }
                if (optPasserTune) {
                    U64 behindFile = fileMask[f] & passedMask[c ^ 1][sq];
                    if ((p.bb[c * 6 + ROOK] | p.bb[(c ^ 1) * 6 + ROOK]) & behindFile) {
                        U64 rAtt = rookAtt(sq, p.all) & behindFile;
                        if (rAtt & p.bb[c * 6 + ROOK]) { mg[c] += 8 + rank * 2; eg[c] += 14 + rank * 4; }
                        if (rAtt & p.bb[(c ^ 1) * 6 + ROOK]) { mg[c] -= 8 + rank * 2; eg[c] -= 14 + rank * 4; }
                    }
                    if (!heavy && !minors && ksq[0] >= 0 && ksq[1] >= 0) {
                        U64 frontFile = fileMask[f] & passedMask[c][sq];
                        if (!(p.occ[c] & frontFile)) {
                            int promoSq = (c == WHITE) ? (56 + f) : f;
                            int promoSteps = (rank == 1) ? 5 : (7 - rank);
                            int kDist = max(abs((ksq[c ^ 1] & 7) - f), abs((ksq[c ^ 1] >> 3) - (promoSq >> 3)));
                            int tempo = (p.side != c) ? 1 : 0;
                            if (kDist > promoSteps + tempo) eg[c] += 350 + rank * 35;
                        }
                    }
                }
            }
        }
        U64 bish = p.bb[c * 6 + BISHOP];
        if ((bish & 0x55AA55AA55AA55AAULL) && (bish & 0xAA55AA55AA55AA55ULL)) { mg[c] += 28; eg[c] += 50; }
    }
    for (int c = 0; c < 2; c++) {
        if (ksq[c] >= 0 && kingAtkCnt[c] >= 2) mg[c] -= min(kingAtkW[c] * kingAtkW[c] * 3 / 4, 250);
    }
    if (ph > 24) ph = 24;
    int score = ((mg[0] - mg[1]) * ph + (eg[0] - eg[1]) * (24 - ph)) / 24;
#if GM_EVAL2
    // EvalSplit/Endgame: correctness/endgame knowledge on the white-perspective
    // tapered score (mirror-symmetric by construction); gated by optEvalEndgame.
    // Gate: both rules need few pieces; popcnt(p.all) is mirror-invariant.
    if (optEvalEndgame && popcnt(p.all) <= 20) {
        // (c) Bishops are the only non-king pieces besides possibly pawns (no N/R/Q):
        //     no pawns + every bishop on one square colour (ANY counts, either side
        //     may have zero) => dead draw, score := 0 (FIDE insufficient material:
        //     no mating net exists on one colour). Track-A handoff: the former
        //     exactly-1v1 restriction scored KBBsame-vK cp734 / KBsame-vKBBsame cp443.
        //     Exactly 1v1 opposite-colour + equal pawn counts => score *= 3/5 (drawish).
        if (!(p.bb[KNIGHT] | p.bb[6 + KNIGHT] | p.bb[ROOK] | p.bb[6 + ROOK] | p.bb[QUEEN] | p.bb[6 + QUEEN])) {
            U64 wB = p.bb[BISHOP], bB = p.bb[6 + BISHOP], allB = wB | bB;
            bool sameColAll = allB && (!(allB & 0x55AA55AA55AA55AAULL) || !(allB & 0xAA55AA55AA55AA55ULL));
            if (!pawnsAll && allB && sameColAll) return 0;
            else if (wB && !(wB & (wB - 1)) && bB && !(bB & (bB - 1)) && !sameColAll && popcnt(wp) == popcnt(bp)) score = score * 3 / 5;
        }
        // (a) KPK: exactly K+P vs K (3 pieces, 1 pawn, both kings present).
        //     Corner rule: rook-file pawn and defender king on its promotion square => score := 0.
        //     Front rule: defender king ahead of the pawn (same/adjacent file, pawn relRank <= 4) => score *= 3/10.
        if (pawnsAll && !(pawnsAll & (pawnsAll - 1)) && popcnt(p.all) == 3 &&
            p.bb[KING] && !(p.bb[KING] & (p.bb[KING] - 1)) &&
            p.bb[6 + KING] && !(p.bb[6 + KING] & (p.bb[6 + KING] - 1))) {
            if (wp) {
                int ps = lsb(wp), f = ps & 7, bk = kingSq(p, BLACK);
                bool corner = (f == 0 || f == 7) && bk == (56 + f);
                bool inFront = (bk >> 3) > (ps >> 3) && (ps >> 3) <= 4 && (abs((bk & 7) - f) <= 1);
                if (corner) return 0; else if (inFront) score = score * 3 / 10;
            } else {
                int ps = lsb(bp), f = ps & 7, wk = kingSq(p, WHITE);
                bool corner = (f == 0 || f == 7) && wk == f;
                bool inFront = (wk >> 3) < (ps >> 3) && (7 - (ps >> 3)) <= 4 && (abs((wk & 7) - f) <= 1);
                if (corner) return 0; else if (inFront) score = score * 3 / 10;
            }
        }
    } // EvalSplit/Endgame
#endif
    return (p.side == WHITE ? score : -score) + optTempo;
}
