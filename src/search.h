#pragma once
// Unity-build header (Section 8): included exactly once, in order, by the root
// gm.cpp translation unit. Not for standalone inclusion -- see README.md
// "Architecture" for the trade-off and the migration path to .cpp modules.
// Code in this file is moved VERBATIM from the pre-split single-file gm.cpp
// (backup: tests/gm_pre_s8.cpp); no logic was edited in the split.
// ---------------------------------------------------------------- search
struct TTE {
    atomic<uint64_t> keyXor;
    atomic<uint64_t> data;
};
static_assert(sizeof(TTE) == 16, "TTE must be 16 bytes");
static_assert(atomic<uint64_t>::is_always_lock_free, "TTE atomics must be lock-free");
enum { T_EXACT = 1, T_LOWER = 2, T_UPPER = 3 };
static inline uint64_t packTTData(int move, int16_t score, int8_t depth, uint8_t flag) {
    return (uint64_t)(uint32_t)move
         | ((uint64_t)(uint16_t)score << 32)
         | ((uint64_t)(uint8_t)depth << 48)
         | ((uint64_t)flag << 56);
}
static inline void unpackTTData(uint64_t d, int &move, int16_t &score, int8_t &depth, uint8_t &flag) {
    move  = (int)(uint32_t)d;
    score = (int16_t)(uint16_t)(d >> 32);
    depth = (int8_t)(uint8_t)(d >> 48);
    flag  = (uint8_t)(d >> 56);
}
static vector<TTE> tt; static TTE *ttPtr = nullptr; static U64 ttMask = 0;
static size_t ttSizeMB = 0;
static bool ttDirty = false;
static void ttClear() {
    if (!ttPtr) return;
    memset(static_cast<void *>(ttPtr), 0, tt.size() * sizeof(TTE));
    ttDirty = false;
}
static void ttResize(size_t mb) {
    if (ttPtr && mb == ttSizeMB) return;
    size_t n = 1; while (n * 2 * sizeof(TTE) <= mb * 1024 * 1024) n *= 2;
    // F12: build the new table first and swap only on success. On allocation
    // failure (bad_alloc/length_error, e.g. Hash 4096 = 4 GiB on a small-RAM
    // host) keep the OLD tt and ttMask fully consistent and stay silent:
    // a failed UCI `setoption Hash` resize is silent-keep-old and the engine
    // must still answer readyok afterwards (previously uncaught -> terminate).
    try {
        vector<TTE> fresh(n);
        tt.swap(fresh); ttPtr = tt.data(); ttMask = n - 1;
        ttSizeMB = mb;
        ttDirty = false;
    } catch (...) {
        // Keep-old path: tt and ttMask untouched (see above).
    }
}
// B-S9-A4: standard UCI hashfull estimate (permille 0..1000) over the first 1000 TT slots.
static int ttHashfull() {
    if (!ttPtr) return 0;
    size_t cap = (size_t)ttMask + 1;
    size_t sample = cap < 1000 ? cap : 1000;
    int used = 0;
    for (size_t i = 0; i < sample; i++) {
        uint64_t d = ttPtr[i].data.load(memory_order_relaxed);
        if ((uint8_t)(d >> 56) != 0) used++;
    }
    return sample ? (int)(used * 1000 / sample) : 0;
}
static inline int toTT(int s, int ply) { return s > TB_SCORE_BASE - MAXPLY ? s + ply : (s < -TB_SCORE_BASE + MAXPLY ? s - ply : s); }
static inline int fromTT(int s, int ply) { return s > TB_SCORE_BASE - MAXPLY ? s - ply : (s < -TB_SCORE_BASE + MAXPLY ? s + ply : s); }

#ifdef GM_STATS
// B-S6-P5: compile-time-gated search/eval/TT instrumentation. Zero overhead when GM_STATS is undefined.
struct GMStats {
    // Eval calls by site
    long long evalSearch = 0;
    long long evalQsStandPat = 0;
    long long evalQsOther = 0;
    long long evalMaxPlySearch = 0;
    long long evalMaxPlyQs = 0;
    // Main search() staticEval TT/PV diagnostics
    long long staticEvalSites = 0;
    long long staticEvalPV = 0;
    long long staticEvalTTHitAny = 0;
    long long staticEvalTTExactTB = 0;
    long long staticEvalTTExactMate = 0;
    // Staged Stage-1 picked captures legality (lazy PinInfo check under GM_STATS only)
    long long stage1PickedCaps = 0;
    long long stage1IllegalCaps = 0;
    // Null-move
    long long nullAttempts = 0;
    long long nullCutoffs = 0;
    // PawnTT (bound via thread_local pointers in eval.h)
    long long pawnTTProbes = 0;
    long long pawnTTHits = 0;
    long long pawnTTMisses = 0;
    // Move generation / staging
    long long genQuietCalls = 0;
    long long stage4Entries = 0;
    long long stage4WithQuiets = 0;
    // Search heuristics
    long long singularCalls = 0;
    long long razorQsCalls = 0;
    long long lmrAttempts = 0;
    long long lmrResearches = 0;
    // Qsearch
    long long qsNodes = 0;
    long long qsStandPatFailHigh = 0;
    long long qsFailLow = 0;
    long long qsTTProbes = 0;
    long long qsTTHits = 0;
    long long qsTTHitExact = 0;
    long long qsTTHitLower = 0;
    long long qsTTHitUpper = 0;
    long long qsTTHitDepthPos = 0;
    long long qsTTStores = 0;
    // SEE
    long long seeCalls = 0;
    long long seeDepthSum = 0;
    long long seeDepth0 = 0;
    long long seeDepth1 = 0;
    long long seeDepth2p = 0;
    // Repetition scan
    long long repScanCalls = 0;
    long long repScanCompares = 0;
    // Main TT
    long long ttProbes = 0;
    long long ttHits = 0;
    long long ttCutoffs = 0;
    long long ttStores = 0;
    long long ttOverwriteSameKey = 0;
    long long ttEvictDiffKey = 0;
    long long ttDowngrade = 0;
};
static thread_local GMStats *gmStatsPtr = nullptr;
#endif

struct alignas(64) ThreadData {
    int threadId = 0;
    long long nodes = 0;
    atomic<long long> reportedNodes{0};
    U64 histKeys[8192] = {};
    int histN = 0; // Section 7: enlarged + applyMove() headroom guard (see there)
    int killers[MAXPLY + 2][2] = {};
    int history[2][64][64] = {};
    int pvTable[MAXPLY + 2][MAXPLY + 2] = {};
    int pvLen[MAXPLY + 2] = {};
    int counterMove[2][64][64] = {};
    long long rootShareAcc[4096] = {}; // R26: per-iteration nodes by root move bucket
    long long seeEligibleCap = 0, seePrunedCap = 0, seeEligibleQuiet = 0, seePrunedQuiet = 0;
    PawnEntry pawnTT[PAWN_TT_SIZE] = {};
#ifdef GM_STATS
    GMStats stats;
#endif
};
#ifdef GM_STATS
static inline void bindGMStats(ThreadData &td) {
    gmStatsPtr = &td.stats;
    gmPawnTTProbesPtr = &td.stats.pawnTTProbes;
    gmPawnTTHitsPtr = &td.stats.pawnTTHits;
    gmPawnTTMissesPtr = &td.stats.pawnTTMisses;
}
#endif
static ThreadData mainTD;
static vector<unique_ptr<ThreadData>> helperTDs;
static int optThreads = 1;
static struct MainPawnTTBinder {
    MainPawnTTBinder() { bindPawnTT(mainTD.pawnTT); }
} mainPawnTTBinder;

static U64 (&histKeys)[8192] = mainTD.histKeys;
static int &histN = mainTD.histN;
static int (&killers)[MAXPLY + 2][2] = mainTD.killers;
static int (&history)[2][64][64] = mainTD.history;
static int (&pvTable)[MAXPLY + 2][MAXPLY + 2] = mainTD.pvTable;
static int (&pvLen)[MAXPLY + 2] = mainTD.pvLen;
static int (&counterMove)[2][64][64] = mainTD.counterMove;
// Section 3 flagged techniques (compile-time -DGM_SEE/-DGM_CM/-DGM_IIR; all 0 => pristine search behaviour).
#ifndef GM_SEE
#define GM_SEE 1
#endif
#ifndef GM_CM
#define GM_CM 0 // D4: harmless legacy define kept for -D compatibility; CM paths below are runtime-gated by optCounterMove and no longer consult GM_CM (former absolute-700k tier removed).
#endif
#ifndef GM_IIR
#define GM_IIR 0 // D4: harmless legacy define kept for -D compatibility; IIR below is runtime-gated by optIIR/optIIRDepth (R12 corrected PV tier; optIIRNonPV deprecated-inert) and no longer consults GM_IIR.
#endif
static int lmrT[64][64];
static atomic<bool> stopFlag(false);
static atomic<bool> ponderActive(false);
static atomic<bool> ponderHitFlag(false);
static atomic<long long> ponderHitTimeNs(0);
static long long savedPonderSoft = 1LL << 40, savedPonderHard = 1LL << 40;
static bool savedPonderTsEligible = false;
static int optPonder = 0;
static long long &nodes = mainTD.nodes;
static long long softMs = 1 << 30, hardMs = 1 << 30; static int maxDepth = 64;
static inline long long totalNodes() {
    long long tot = mainTD.reportedNodes.load(memory_order_relaxed);
    for (const auto &h : helperTDs) tot += h->reportedNodes.load(memory_order_relaxed);
    return tot;
}
static long long nodeLimit = 0; // Section 7: UCI `go nodes` (0 = unlimited; bench/play leave 0)
static inline bool shouldPollNodes(long long n) {
    return (nodeLimit > 0 && nodeLimit < 100000) ? ((n & 255) == 0) : ((n & 2047) == 0);
}
static int thinkScore = 0; // Section-5 bench: last completed iteration score from think()
static int optTimeMgmt = 1; // D3/S7 pair ON by default (T31): 0 = plain soft-deadline stop (+ mate exit below, ungated); 1 = S7 stable-bestmove early stop + score-drop extension. Gates ONLY those two sites (extension + stable-stop break in think()).
static int optIterGuard = 1; // pre-iteration guard (ST-1): clock mode only (soft<hard, finite); don't start next iteration past 2/3*softEff if predicted finish exceeds softEff; 0 = old post-iteration-only stop. Movetime/depth/nodes/infinite/bench have soft==hard, hence inert.
static int optTimeDiv = 30; // increment moves-to-go horizon: soft = usable/TimeDiv + 3/4*inc (capped usable/3); UCI clamp 10..100.
static int optTimeDivSD = 40; // T31: sudden-death (inc==0) base moves-to-go divisor. UCI clamp 10..100.
static int optPhaseTime = 1; // T31: 1 = phase-based moves-left estimate + sudden-death hard-limit tightening; 0 = legacy flat TimeDiv + 4x/40% hardMs.
// R26 TimeShare (SPECS/08): root node-share x stability x score-drop product-form
// soft scaling. Master default 1 => supersedes the legacy S7 pair (§5 step 5);
// factors apply only on eligible UCI clock go (tsClockEligible). Setting 0
// restores the legacy S7 pair.
// Defaults are §6 starts in permille (1000 = x1.0), except the share variant:
// §6 lists S+ as start but §7 delegates the sign to the clock simulator, which
// selected S- (R26 report: AUC 0.673, early-stop precision S- >> S+), hence
// variant default 1 = S- (grows with 1-share; 0 = S+ grows with share).
// TimeShareTrace only tallies + prints info strings.
static int optTimeShare = 1, optTimeShareVariant = 1, optTimeShareA = 550, optTimeShareB = 900;
static int optTimeShareLo = 500, optTimeShareHi = 1600;
static int optTimeShareStab0 = 1150, optTimeShareStab1 = 1050, optTimeShareStab2 = 1000, optTimeShareStab3 = 900;
static int optTimeShareDrop = 20; // percent per 100 cp score drop
static int optTimeShareOverallLo = 400, optTimeShareOverallHi = 2500;
static int optTimeShareTrace = 0;
static bool tsClockEligible = false; // set ONLY by the UCI clock-allocation branch (nodes/mate caps excluded)
static bool tsTally = false; // refreshed at think() entry: optTimeShare || optTimeShareTrace
static long long (&rootShareAcc)[4096] = mainTD.rootShareAcc; // R26: per-iteration nodes by root move bucket (from*64+to; promo variants share a bucket)
static int optCounterMove = 1; // T22: 1 = countermove quiet gets history+optCounterMoveBonus (retuned with HistoryTune)
static int optCounterMoveBonus = 4096; // T22: history-relative add-on (0..200000). Quarter of 16384 history scale.
static int optHistoryTune = 1; // T22: 1 = scaled history bonus min(16*d*d, 2048) with 16384 gravity; 0 = legacy min(d*d, 400)
static int optOrderTune = 1; // T22: 1 = Queen promo VAL[QUEEN]*16 + SEE-primary bad capture ordering; 0 = legacy
static int optIIR = 1; // R12: 1 = corrected PV-tier IIR (below); MERGED DEFAULT ON (study combination +25.2 [1.2,49.3] @400g); 0 = inert
static int optIIRDepth = 6; // R12: PV-tier minimum depth for IIR (UCI clamp 2..10); spec05 gm start 6 (sweep 3..8). Was 3 under the rejected collapsed variant.
static int optIIRNonPV = 0; // R12: DEPRECATED, kept registered for UCI compatibility only -- search no longer reads it (was 1 = all-node collapsed variant, the rejected form). No spin combination restores non-PV IIR; a future cut tier would need its own gate (spec05 5B.2 phase 2, deferred).
static int optStagedPick = 1; // R1.2: 1 = staged/lazy move picker (TT-first + lazy SEE + lazy quiet scoring); 0 = original
static int optQsearchTT = 1; // R02: 1 = qsearch TT probe/store (bound-only, depth 0); MERGED DEFAULT ON (study combination, see DECISIONS)
static int optQsearchTTUpper = 0; // R02 mode B: 1 = also store UPPER on qsearch fail-low (only effective when optQsearchTT=1); default mode A = LOWER-only
static int optTTScoreEval = 1; // T15: 1 = refine static eval with TT score when TT bound is tighter (default ON)
// R15 SEE pruning (SPECS/07 part B, depth-scaled; fixed retry of failed A8 flat SEE<0):
// B1 captures active under master SeePrune; B2 quiets behind separate SeePruneQuiet (default 0).
static int optSeePrune = 1; // master gate; MERGED DEFAULT ON at slope 180 (study sweep choice); 0 = inert
static int optSeeCapSlope = 180; // cp/depth (spec07 start 70, sweep range 30-180; merged default = sweep-top 180)
static int optSeeCapDepth = 3; // B1: prune only when depth <= this (spec07 start 3, sweep {2,3,4})
static int optSeePruneQuiet = 0; // B2 toggle (requires master); spec07: separate toggle, test after B1
static int optSeeQuietSlope = 20; // cp/depth^2 (spec07 start 20, sweep range 0-60)
static int optSeeQuietDepth = 3; // B2: prune only when depth < this (spec07 start 3, sweep {2,3,4})
static const int SEE_HINT_UNKNOWN = 1 << 29; // tryMove hint sentinel: no cached SEE available
static long long &seeEligibleCap = mainTD.seeEligibleCap, &seePrunedCap = mainTD.seePrunedCap, &seeEligibleQuiet = mainTD.seeEligibleQuiet, &seePrunedQuiet = mainTD.seePrunedQuiet; // R15 counters, touched only when optSeePrune
static inline int seeCapMargin(int depth, int slope) { return slope * depth; }
static inline bool seeCapPrune(int seeVal, int depth, int slope, int depthCap) { return depth <= depthCap && seeVal < -seeCapMargin(depth, slope); }
static inline int seeQuietMargin(int depth, int slope) { return slope * depth * depth; }
static inline bool seeQuietPrune(int seeVal, int depth, int slope, int depthCap) { return depth < depthCap && seeVal < -seeQuietMargin(depth, slope); }
// Phase 3 instant-moves: runtime options (UCI-registered in uci.h). Defaults ON
// for InstantMoves, but bench/play never activate the stage (see below).
static int optInstantMoves = 1; // 1 = pre-search instant stages in UCI timed `go` only
static int optInstantVerifyNodes = 200000; // stage-6 verification node cap (0 = verification disabled)
// Set ONLY by the UCI timed-go thread (normalTimedGo && optInstantMoves) around
// think(); false everywhere else (bench/play/non-timed go) so the stage-7 mate
// exit in think() cannot fire there and bench stays signature-identical.
static bool instantStageActive = false;
// Stage-6 verified-mate state, captured at the end of think() from the last
// COMPLETED iteration's snapshot (not live pvTable, which a stopped partial
// iteration may have overwritten). Valid only for a winning mate score.
static Pos lastMateRootPos;
static U64 lastMateRootKey = 0;
static int lastMatePV[MAXPLY + 2];
static int lastMatePVLen = 0;
static int lastMateScore = 0;
static bool lastMateValid = false;
static int lastCompletedPV[MAXPLY + 2];
static int lastCompletedPVLen = 0;
static inline int matePliesOf(int s) { return MATE - abs(s); } // plies to mate; valid when abs(s) > MATE-MAXPLY
static chrono::steady_clock::time_point t0;
static inline long long elapsedMs() { return chrono::duration_cast<chrono::milliseconds>(chrono::steady_clock::now() - t0).count(); }
static const int VAL[7] = {100, 320, 330, 500, 900, 20000, 0};

#if GM_SEE
static inline U64 attackersOfSq(const Pos &p, int sq, U64 occ, int side) {
    U64 a = pawnAtt[side ^ 1][sq] & p.bb[side * 6 + PAWN];
    a |= knightAtt[sq] & p.bb[side * 6 + KNIGHT];
    a |= kingAtt[sq] & p.bb[side * 6 + KING];
    U64 bq = p.bb[side * 6 + BISHOP] | p.bb[side * 6 + QUEEN];
    if (pseudoBishopAtt[sq] & bq) a |= bishopAtt(sq, occ) & bq;
    U64 rq = p.bb[side * 6 + ROOK] | p.bb[side * 6 + QUEEN];
    if (pseudoRookAtt[sq] & rq) a |= rookAtt(sq, occ) & rq;
    return a & occ;
}
// Static exchange evaluation (swap-off) of capture/promotion-capture m. King captures are
// disallowed mid-swap when the other side would still attack the square after the king moves.
static int seeMove(const Pos &p, int m) {
    int from = mfrom(m), to = mto(m), promo = mpromo(m), us = p.side;
    int victimPt = (m & EPF) ? PAWN : (p.mb[to] == EMPTY ? -1 : p.mb[to] % 6);
    if (victimPt < 0 && !promo) {
#ifdef GM_STATS
        if (gmStatsPtr) { gmStatsPtr->seeCalls++; gmStatsPtr->seeDepth0++; }
#endif
        return 0;
    }
    int gain[32], d = 0;
    gain[0] = (victimPt >= 0 ? VAL[victimPt] : 0) + (promo ? VAL[promo] - VAL[PAWN] : 0);
    int prevVal = promo ? VAL[promo] : VAL[p.mb[from] % 6];
    U64 occ = (p.all & ~bit(from)) | bit(to);
    if (m & EPF) occ &= ~bit(to + (us == WHITE ? -8 : 8));
    int curSide = us ^ 1;
    while (d < 31) {
        int attSq = -1, attPt = -1;
        int base = curSide * 6;
        U64 a = pawnAtt[curSide ^ 1][to] & p.bb[base + PAWN] & occ;
        if (a) { attSq = lsb(a); attPt = PAWN; }
        else if ((a = knightAtt[to] & p.bb[base + KNIGHT] & occ)) { attSq = lsb(a); attPt = KNIGHT; }
        else {
            U64 bAtt = 0, rAtt = 0;
            U64 bish = p.bb[base + BISHOP] & occ;
            U64 rook = p.bb[base + ROOK] & occ;
            U64 queen = p.bb[base + QUEEN] & occ;
            if ((pseudoBishopAtt[to] & (bish | queen))) bAtt = bishopAtt(to, occ);
            if ((pseudoRookAtt[to] & (rook | queen))) rAtt = rookAtt(to, occ);
            if ((a = bAtt & bish)) { attSq = lsb(a); attPt = BISHOP; }
            else if ((a = rAtt & rook)) { attSq = lsb(a); attPt = ROOK; }
            else if ((a = (bAtt | rAtt) & queen)) { attSq = lsb(a); attPt = QUEEN; }
            else if ((a = kingAtt[to] & p.bb[base + KING] & occ)) { attSq = lsb(a); attPt = KING; }
        }
        if (attPt < 0) break;
        if (attPt == KING && attackersOfSq(p, to, occ & ~bit(attSq), curSide ^ 1)) break; // king may not capture into attack
        d++;
        gain[d] = prevVal - gain[d - 1];
        prevVal = VAL[attPt];
        occ &= ~bit(attSq);
        curSide ^= 1;
    }
#ifdef GM_STATS
    if (gmStatsPtr) {
        gmStatsPtr->seeCalls++;
        gmStatsPtr->seeDepthSum += d;
        if (d == 0) gmStatsPtr->seeDepth0++;
        else if (d == 1) gmStatsPtr->seeDepth1++;
        else gmStatsPtr->seeDepth2p++;
    }
#endif
    while (d > 0) { gain[d - 1] = -max(-gain[d - 1], gain[d]); d--; }
    return gain[0];
}
// R15 B2 only: swap-off for a QUIET move. seeMove above returns 0 for any
// non-capture (empty victim), which cannot price a piece moved onto an
// attacked square. Here gain[0]=0 (nothing captured) and the moved piece
// is the first victim the opponent may take on `to`; recaptures follow
// the same minimax fold. Used only when optSeePruneQuiet is on.
static int seeQuietMove(const Pos &p, int m) {
    int from = mfrom(m), to = mto(m), us = p.side;
    int gain[32], d = 0;
    gain[0] = 0;
    int prevVal = VAL[p.mb[from] % 6];
    U64 occ = (p.all & ~bit(from)) | bit(to);
    int curSide = us ^ 1;
    while (d < 31) {
        int attSq = -1, attPt = -1;
        U64 bAtt = bishopAtt(to, occ), rAtt = rookAtt(to, occ);
        for (int pt = PAWN; pt <= KING && attPt < 0; pt++) {
            U64 a = 0;
            if (pt == PAWN) a = pawnAtt[curSide ^ 1][to] & p.bb[curSide * 6 + PAWN];
            else if (pt == KNIGHT) a = knightAtt[to] & p.bb[curSide * 6 + KNIGHT];
            else if (pt == BISHOP) a = bAtt & p.bb[curSide * 6 + BISHOP];
            else if (pt == ROOK) a = rAtt & p.bb[curSide * 6 + ROOK];
            else if (pt == QUEEN) a = (bAtt | rAtt) & p.bb[curSide * 6 + QUEEN];
            else a = kingAtt[to] & p.bb[curSide * 6 + KING];
            a &= occ;
            if (a) { attSq = lsb(a); attPt = pt; }
        }
        if (attPt < 0) break;
        if (attPt == KING && attackersOfSq(p, to, occ & ~bit(attSq), curSide ^ 1)) break;
        d++;
        gain[d] = prevVal - gain[d - 1];
        prevVal = VAL[attPt];
        occ &= ~bit(attSq);
        curSide ^= 1;
    }
#ifdef GM_STATS
    if (gmStatsPtr) {
        gmStatsPtr->seeCalls++;
        gmStatsPtr->seeDepthSum += d;
        if (d == 0) gmStatsPtr->seeDepth0++;
        else if (d == 1) gmStatsPtr->seeDepth1++;
        else gmStatsPtr->seeDepth2p++;
    }
#endif
    while (d > 0) { gain[d - 1] = -max(-gain[d - 1], gain[d]); d--; }
    return gain[0];
}
#endif

static int scoreMove(const Pos &p, int m, int ttm, int ply, int prevMove = 0, int *seeOut = nullptr, const ThreadData &td = mainTD) {
    if (m == ttm) return 10000000;
    int from = mfrom(m), to = mto(m), promo = mpromo(m);
    int victim = (m & EPF) ? PAWN : (p.mb[to] == EMPTY ? -1 : p.mb[to] % 6);
#if GM_SEE
    if (victim >= 0) {
        int s = seeMove(p, m); if (seeOut) *seeOut = s;
        int base = VAL[victim] * 16 - VAL[p.mb[from] % 6] / 16 + VAL[promo];
        if (s >= 0) return 1000000 + base + min(s, 900);
        return 500000 + (optOrderTune ? (s * 16 + base / 16) : (base + max(s, -1600) / 8));
    }
    if (promo) return 1000000 + ((optOrderTune && promo == QUEEN) ? VAL[QUEEN] * 16 : VAL[promo]);
#else
    if (victim >= 0 || promo) return 1000000 + (victim >= 0 ? VAL[victim] * 16 - VAL[p.mb[from] % 6] / 16 : 0) + VAL[promo];
#endif
    if (m == td.killers[ply][0]) return 900000;
    if (m == td.killers[ply][1]) return 800000;
    // D4 countermove retune: history-relative bonus, NOT a tier -- captures
    // (returned above) and killers stay above; optCounterMove=0 is inert.
    if (optCounterMove && prevMove && m == td.counterMove[p.side][mfrom(prevMove)][mto(prevMove)])
        return td.history[p.side][from][to] + optCounterMoveBonus;
    return td.history[p.side][from][to];
}

static bool isPseudoLegal(const Pos &p, int m) {
    if (m == 0 || (m & ~((1 << 18) - 1))) return false;
    int from = mfrom(m), to = mto(m), promo = mpromo(m);
    if (from == to) return false;
    if (promo && (promo < KNIGHT || promo > QUEEN)) return false;
    int us = p.side, them = us ^ 1;
    int pc = p.mb[from];
    if (pc == EMPTY || pc / 6 != us) return false;
    int pt = pc % 6;
    int cap = p.mb[to];
    if (cap != EMPTY && (cap / 6 == us || cap % 6 == KING)) return false;
    int flags = m & (EPF | CASF | DPF);
    if (flags == CASF) {
        if (pt != KING || promo || cap != EMPTY) return false;
        if (us == WHITE) {
            if (from == 4 && to == 6) return (p.castle & 1) && p.mb[7] == WHITE * 6 + ROOK && !(p.all & (bit(5) | bit(6))) && !attacked(p, 4, BLACK) && !attacked(p, 5, BLACK) && !attacked(p, 6, BLACK);
            if (from == 4 && to == 2) return (p.castle & 2) && p.mb[0] == WHITE * 6 + ROOK && !(p.all & (bit(1) | bit(2) | bit(3))) && !attacked(p, 4, BLACK) && !attacked(p, 3, BLACK) && !attacked(p, 2, BLACK);
        } else {
            if (from == 60 && to == 62) return (p.castle & 4) && p.mb[63] == BLACK * 6 + ROOK && !(p.all & (bit(61) | bit(62))) && !attacked(p, 60, WHITE) && !attacked(p, 61, WHITE) && !attacked(p, 62, WHITE);
            if (from == 60 && to == 58) return (p.castle & 8) && p.mb[56] == BLACK * 6 + ROOK && !(p.all & (bit(57) | bit(58) | bit(59))) && !attacked(p, 60, WHITE) && !attacked(p, 59, WHITE) && !attacked(p, 58, WHITE);
        }
        return false;
    }
    if (flags == EPF) {
        if (pt != PAWN || promo || cap != EMPTY || p.ep < 0 || to != p.ep) return false;
        if (!(pawnAtt[us][from] & bit(to))) return false;
        return p.mb[to + (us == WHITE ? -8 : 8)] == them * 6 + PAWN;
    }
    if (flags == DPF) {
        int up = us == WHITE ? 8 : -8, startR = us == WHITE ? 1 : 6;
        if (pt != PAWN || promo || cap != EMPTY || (from >> 3) != startR || to != from + 2 * up) return false;
        return !(p.all & (bit(from + up) | bit(to)));
    }
    if (flags != 0) return false;
    if (pt == PAWN) {
        int up = us == WHITE ? 8 : -8, promoR = us == WHITE ? 6 : 1;
        if ((from >> 3) == promoR) { if (!promo) return false; }
        else { if (promo) return false; }
        if (cap != EMPTY) return (pawnAtt[us][from] & bit(to)) != 0;
        return to == from + up;
    }
    if (promo) return false;
    switch (pt) {
        case KNIGHT: return (knightAtt[from] & bit(to)) != 0;
        case BISHOP: return (pseudoBishopAtt[from] & bit(to)) && !(betweenBB[from][to] & p.all);
        case ROOK:   return (pseudoRookAtt[from] & bit(to)) && !(betweenBB[from][to] & p.all);
        case QUEEN:  return (pseudoQueenAtt[from] & bit(to)) && !(betweenBB[from][to] & p.all);
        case KING:   return (kingAtt[from] & bit(to)) != 0;
        default:     return false;
    }
}

// R02 qsearch TT store (spec 09): bound-only at depth 0, never EXACT, never
// mate-range (ply-relative; non-mate scores are ply-invariant so stored raw),
// move=0 (no usable move from qsearch). Slot protection: may replace only an
// empty (flag==0) or depth-0 QS slot, never a depth>0 main/TB entry. Fail-high
// -> LOWER; fail-low (vs ORIGINAL alpha) -> UPPER only in mode B
// (optQsearchTTUpper); in-window results are not stored. Master-gated by
// optQsearchTT, so optQsearchTT=0 is fully inert (no TT writes).
static void qsTTStoreBound(const Pos &p, int best, int origAlpha, int beta) {
    if (!optQsearchTT || !ttPtr) return;
    if (isDecisiveScore(best)) return;
    uint8_t flag;
    if (best >= beta) flag = T_LOWER;
    else if (best <= origAlpha) {
        if (!optQsearchTTUpper) return;
        flag = T_UPPER;
    } else return;
    TTE &e = ttPtr[p.key & ttMask];
    uint64_t od = e.data.load(memory_order_relaxed);
    int om; int16_t os; int8_t odepth; uint8_t oflag;
    unpackTTData(od, om, os, odepth, oflag);
    if (oflag != 0 && odepth > 0) return; // never evict a main-search entry
    uint64_t nd = packTTData(0, (int16_t)best, 0, flag);
    e.keyXor.store(p.key ^ nd, memory_order_relaxed);
    e.data.store(nd, memory_order_relaxed);
    if (!ttDirty) ttDirty = true;
#ifdef GM_STATS
    if (gmStatsPtr) gmStatsPtr->qsTTStores++;
#endif
}

template<int Pt, bool CapsOnly, typename EmitCap, typename EmitQuiet>
#if defined(__GNUC__) || defined(__clang__)
__attribute__((always_inline))
#endif
static inline bool genStagedPiece(const Pos &p, U64 opp, U64 targets, EmitCap &&emitCap, EmitQuiet &&emitQuiet,
                                  U64 *bCache = nullptr, U64 *rCache = nullptr, U64 *bValid = nullptr, U64 *rValid = nullptr) {
    int us = p.side, them = us ^ 1;
    const int attPen = VAL[0] - VAL[Pt] / 16;
    for (U64 b = p.bb[us * 6 + Pt]; b;) {
        int from = poplsb(b);
        U64 a;
        if constexpr (Pt == KNIGHT) a = knightAtt[from] & targets;
        else if constexpr (Pt == BISHOP) {
            if (CapsOnly && !(pseudoBishopAtt[from] & opp)) continue;
            U64 ba = bishopAtt(from, p.all);
            if (bCache) { bCache[from] = ba; *bValid |= bit(from); }
            a = ba & targets;
        } else if constexpr (Pt == ROOK) {
            if (CapsOnly && !(pseudoRookAtt[from] & opp)) continue;
            U64 ra = rookAtt(from, p.all);
            if (rCache) { rCache[from] = ra; *rValid |= bit(from); }
            a = ra & targets;
        } else if constexpr (Pt == QUEEN) {
            if constexpr (CapsOnly) {
                a = 0;
                if (pseudoBishopAtt[from] & opp) {
                    U64 ba = bishopAtt(from, p.all);
                    if (bCache) { bCache[from] = ba; *bValid |= bit(from); }
                    a |= ba;
                }
                if (pseudoRookAtt[from] & opp) {
                    U64 ra = rookAtt(from, p.all);
                    if (rCache) { rCache[from] = ra; *rValid |= bit(from); }
                    a |= ra;
                }
                a &= opp;
            } else {
                U64 ba = bishopAtt(from, p.all);
                U64 ra = rookAtt(from, p.all);
                if (bCache) { bCache[from] = ba; *bValid |= bit(from); }
                if (rCache) { rCache[from] = ra; *rValid |= bit(from); }
                a = (ba | ra) & targets;
            }
        } else {
            a = kingAtt[from] & targets;
        }
        for (U64 c = a & opp; c;) {
            int to = poplsb(c);
            if (!emitCap(from | (to << 6), VAL[p.mb[to] - them * 6] * 16 + attPen)) return false;
        }
        if constexpr (!CapsOnly) {
            for (U64 q = a & ~opp; q;) { if (!emitQuiet(from | (poplsb(q) << 6))) return false; }
        }
    }
    return true;
}

// Generates pseudo-legal moves directly into MVV-LVA-scored capture/promotion
// and quiet lists in exact genMoves() relative order, skipping `searchedTT`.
template<bool CapsOnly, int CapBase>
static void genStagedMoves(const Pos &p, int searchedTT, bool chk, int *capMv, int *capSc, int &nCap, int *quietMv, int &nQuiet,
                           U64 *bCache = nullptr, U64 *rCache = nullptr, U64 *bValid = nullptr, U64 *rValid = nullptr) {
    nCap = 0; nQuiet = 0;
    int us = p.side, them = us ^ 1;
    U64 own = p.occ[us], opp = p.occ[them], all = p.all;
    U64 targets = CapsOnly ? opp : ~own;
    int total = 0;
    auto emitCap = [&](int m, int sc) __attribute__((always_inline)) -> bool {
        if (__builtin_expect(total >= MAXGENMOVES, 0)) return false;
        total++;
        if (m != searchedTT) { capMv[nCap] = m; capSc[nCap] = CapBase + sc; nCap++; }
        return true;
    };
    auto emitQuiet = [&](int m) __attribute__((always_inline)) -> bool {
        if constexpr (CapsOnly) return true;
        if (__builtin_expect(total >= MAXGENMOVES, 0)) return false;
        total++;
        if (m != searchedTT) quietMv[nQuiet++] = m;
        return true;
    };
    if (!genStagedPiece<KNIGHT, CapsOnly>(p, opp, targets, emitCap, emitQuiet)) return;
    if (!genStagedPiece<BISHOP, CapsOnly>(p, opp, targets, emitCap, emitQuiet, bCache, rCache, bValid, rValid)) return;
    if (!genStagedPiece<ROOK, CapsOnly>(p, opp, targets, emitCap, emitQuiet, bCache, rCache, bValid, rValid)) return;
    if (!genStagedPiece<QUEEN, CapsOnly>(p, opp, targets, emitCap, emitQuiet, bCache, rCache, bValid, rValid)) return;
    if (!genStagedPiece<KING, CapsOnly>(p, opp, targets, emitCap, emitQuiet)) return;
    U64 pawns = p.bb[us * 6 + PAWN];
    if (pawns) {
        int up = us == WHITE ? 8 : -8, promoR = us == WHITE ? 6 : 1, startR = us == WHITE ? 1 : 6;
        U64 epBit = p.ep >= 0 ? bit(p.ep) : 0ULL;
        const int pawnAttPen = VAL[0] - VAL[PAWN] / 16;
        while (pawns) {
            int from = poplsb(pawns), r = from >> 3;
            U64 a = pawnAtt[us][from] & opp;
            while (a) {
                int to = poplsb(a);
                int baseV = VAL[p.mb[to] - them * 6] * 16 - VAL[PAWN] / 16;
                if (r == promoR) {
                    if (!emitCap(from | (to << 6) | (QUEEN << 12), baseV + VAL[QUEEN])) return;
                    if (!emitCap(from | (to << 6) | (ROOK << 12), baseV + VAL[ROOK])) return;
                    if (!emitCap(from | (to << 6) | (BISHOP << 12), baseV + VAL[BISHOP])) return;
                    if (!emitCap(from | (to << 6) | (KNIGHT << 12), baseV + VAL[KNIGHT])) return;
                } else {
                    if (!emitCap(from | (to << 6), baseV + VAL[0])) return;
                }
            }
            if (epBit && (pawnAtt[us][from] & epBit)) {
                if (!emitCap(from | (p.ep << 6) | EPF, VAL[PAWN] * 16 + pawnAttPen)) return;
            }
            if (!CapsOnly || r == promoR) {
                int to = from + up;
                if (!(all & bit(to))) {
                    if (r == promoR) {
                        if (!emitCap(from | (to << 6) | (QUEEN << 12), optOrderTune ? VAL[QUEEN] * 16 : VAL[QUEEN])) return;
                        if (!emitCap(from | (to << 6) | (ROOK << 12), VAL[ROOK])) return;
                        if (!emitCap(from | (to << 6) | (BISHOP << 12), VAL[BISHOP])) return;
                        if (!emitCap(from | (to << 6) | (KNIGHT << 12), VAL[KNIGHT])) return;
                    } else if constexpr (!CapsOnly) {
                        if (!emitQuiet(from | (to << 6))) return;
                        if (r == startR && !(all & bit(to + up))) {
                            if (!emitQuiet(from | ((to + up) << 6) | DPF)) return;
                        }
                    }
                }
            }
        }
    }
    if (!CapsOnly && p.castle && !chk) {
        if (us == WHITE) {
            if ((p.castle & 1) && p.mb[4] == WHITE * 6 + KING && p.mb[7] == WHITE * 6 + ROOK && !(all & (bit(5) | bit(6))) && !attacked(p, 5, BLACK) && !attacked(p, 6, BLACK)) if (!emitQuiet(4 | (6 << 6) | CASF)) return;
            if ((p.castle & 2) && p.mb[4] == WHITE * 6 + KING && p.mb[0] == WHITE * 6 + ROOK && !(all & (bit(1) | bit(2) | bit(3))) && !attacked(p, 3, BLACK) && !attacked(p, 2, BLACK)) if (!emitQuiet(4 | (2 << 6) | CASF)) return;
        } else {
            if ((p.castle & 4) && p.mb[60] == BLACK * 6 + KING && p.mb[63] == BLACK * 6 + ROOK && !(all & (bit(61) | bit(62))) && !attacked(p, 61, WHITE) && !attacked(p, 62, WHITE)) if (!emitQuiet(60 | (62 << 6) | CASF)) return;
            if ((p.castle & 8) && p.mb[60] == BLACK * 6 + KING && p.mb[56] == BLACK * 6 + ROOK && !(all & (bit(57) | bit(58) | bit(59))) && !attacked(p, 59, WHITE) && !attacked(p, 58, WHITE)) if (!emitQuiet(60 | (58 << 6) | CASF)) return;
        }
    }
}

static void genQuietMoves(const Pos &p, int searchedTT, bool chk, int *quietMv, int &nQuiet, int maxTotal,
                          const U64 *bCache = nullptr, const U64 *rCache = nullptr, U64 bValid = 0, U64 rValid = 0) {
    nQuiet = 0;
    int us = p.side;
    U64 all = p.all, empty = ~all;
    int total = 0;
    auto emitQuiet = [&](int m) __attribute__((always_inline)) -> bool {
        if (__builtin_expect(total >= maxTotal, 0)) return false;
        total++;
        if (m != searchedTT) quietMv[nQuiet++] = m;
        return true;
    };
    for (U64 b = p.bb[us * 6 + KNIGHT]; b;) {
        int from = poplsb(b);
        for (U64 q = knightAtt[from] & empty; q;) { if (!emitQuiet(from | (poplsb(q) << 6))) return; }
    }
    for (U64 b = p.bb[us * 6 + BISHOP]; b;) {
        int from = poplsb(b);
        U64 ba = (bCache && (bValid & bit(from))) ? bCache[from] : bishopAtt(from, all);
        for (U64 q = ba & empty; q;) { if (!emitQuiet(from | (poplsb(q) << 6))) return; }
    }
    for (U64 b = p.bb[us * 6 + ROOK]; b;) {
        int from = poplsb(b);
        U64 ra = (rCache && (rValid & bit(from))) ? rCache[from] : rookAtt(from, all);
        for (U64 q = ra & empty; q;) { if (!emitQuiet(from | (poplsb(q) << 6))) return; }
    }
    for (U64 b = p.bb[us * 6 + QUEEN]; b;) {
        int from = poplsb(b);
        U64 ba = (bCache && (bValid & bit(from))) ? bCache[from] : bishopAtt(from, all);
        U64 ra = (rCache && (rValid & bit(from))) ? rCache[from] : rookAtt(from, all);
        for (U64 q = (ba | ra) & empty; q;) { if (!emitQuiet(from | (poplsb(q) << 6))) return; }
    }
    for (U64 b = p.bb[us * 6 + KING]; b;) {
        int from = poplsb(b);
        for (U64 q = kingAtt[from] & empty; q;) { if (!emitQuiet(from | (poplsb(q) << 6))) return; }
    }
    U64 pawns = p.bb[us * 6 + PAWN];
    if (pawns) {
        int up = us == WHITE ? 8 : -8, promoR = us == WHITE ? 6 : 1, startR = us == WHITE ? 1 : 6;
        while (pawns) {
            int from = poplsb(pawns), r = from >> 3;
            if (r != promoR) {
                int to = from + up;
                if (!(all & bit(to))) {
                    if (!emitQuiet(from | (to << 6))) return;
                    if (r == startR && !(all & bit(to + up))) {
                        if (!emitQuiet(from | ((to + up) << 6) | DPF)) return;
                    }
                }
            }
        }
    }
    if (p.castle && !chk) {
        if (us == WHITE) {
            if ((p.castle & 1) && p.mb[4] == WHITE * 6 + KING && p.mb[7] == WHITE * 6 + ROOK && !(all & (bit(5) | bit(6))) && !attacked(p, 5, BLACK) && !attacked(p, 6, BLACK)) if (!emitQuiet(4 | (6 << 6) | CASF)) return;
            if ((p.castle & 2) && p.mb[4] == WHITE * 6 + KING && p.mb[0] == WHITE * 6 + ROOK && !(all & (bit(1) | bit(2) | bit(3))) && !attacked(p, 3, BLACK) && !attacked(p, 2, BLACK)) if (!emitQuiet(4 | (2 << 6) | CASF)) return;
        } else {
            if ((p.castle & 4) && p.mb[60] == BLACK * 6 + KING && p.mb[63] == BLACK * 6 + ROOK && !(all & (bit(61) | bit(62))) && !attacked(p, 61, WHITE) && !attacked(p, 62, WHITE)) if (!emitQuiet(60 | (62 << 6) | CASF)) return;
            if ((p.castle & 8) && p.mb[60] == BLACK * 6 + KING && p.mb[56] == BLACK * 6 + ROOK && !(all & (bit(57) | bit(58) | bit(59))) && !attacked(p, 59, WHITE) && !attacked(p, 58, WHITE)) if (!emitQuiet(60 | (58 << 6) | CASF)) return;
        }
    }
}

static int qsearch(Pos &p, int alpha, int beta, int ply, int chkArg = -1, int pvQSArg = -1, ThreadData &td = mainTD);
// sp3 noinline extraction of qsearch's unstaged (!optStagedPick) picker loop,
// adapted to the sp2 analytic legality form (isLegalMove/makeMoveLegal and a
// local lazy PinInfo, exactly as the inlined loop did). mv is mutated in place
// by the selection swaps; the caller does not reuse it afterwards.
#if defined(__GNUC__) || defined(__clang__)
__attribute__((noinline))
#endif
static int qsearchUnstaged(Pos &p, int alpha, int beta, int ply, bool chk, int stand, int *mv, int n, int &legalOut, ThreadData &td) {
    int sc[MAXGENMOVES], seeA[MAXGENMOVES];
    for (int i = 0; i < n; i++) { seeA[i] = 0; sc[i] = scoreMove(p, mv[i], 0, ply, 0, &seeA[i], td); }
    PinInfo pi; bool piInit = false;
    CheckOppInfo co; bool coInit = false;
    int best = chk ? -INF : stand, legal = 0;
    for (int i = 0; i < n; i++) {
        int bi = i; for (int j = i + 1; j < n; j++) if (sc[j] > sc[bi]) bi = j;
        swap(sc[i], sc[bi]); swap(mv[i], mv[bi]); swap(seeA[i], seeA[bi]);
        int m = mv[i];
        if (!chk && !mpromo(m)) {
            int victim = (m & EPF) ? PAWN : p.mb[mto(m)] % 6;
            if (stand + VAL[victim] + optDeltaMargin < alpha) continue; // delta pruning
#if GM_SEE
            if (seeA[i] < 0) continue; // losing capture: skip in qsearch (SEE cached by scoreMove)
#endif
        }
        if (!piInit) { initPinInfo(p, pi, chk ? 1 : 0); piInit = true; }
        if (!isLegalMove(p, m, pi)) continue;
        if (!coInit) { initCheckOppInfo(p, co); coInit = true; }
        int childChk = givesCheckMove(p, m, co) ? 1 : 0;
        Pos q = p; makeMoveLegal(q, m);
#if defined(__GNUC__) || defined(__clang__)
        if (optQsearchTT && ttPtr) __builtin_prefetch(&ttPtr[q.key & ttMask]);
#endif
        legal++;
        int s = -qsearch(q, -beta, -alpha, ply + 1, childChk, (beta - alpha > 1) ? 1 : 0, td);
        if (stopFlag) return 0;
        if (s > best) { best = s; if (s > alpha) { alpha = s; if (s >= beta) break; } }
    }
    legalOut = legal;
    return best;
}

static int qsearch(Pos &p, int alpha, int beta, int ply, int chkArg, int pvQSArg, ThreadData &td) {
    td.nodes++;
#ifdef GM_STATS
    td.stats.qsNodes++;
#endif
    if (shouldPollNodes(td.nodes)) {
        td.reportedNodes.store(td.nodes, memory_order_relaxed);
        if (td.threadId == 0) {
            bool timeUp = elapsedMs() > hardMs;
            if (!timeUp && ponderHitFlag.load(memory_order_acquire)) {
                long long nowNs = chrono::duration_cast<chrono::nanoseconds>(chrono::steady_clock::now().time_since_epoch()).count();
                long long hitMs = (nowNs - ponderHitTimeNs.load(memory_order_relaxed)) / 1000000LL;
                if (hitMs > savedPonderHard || hitMs > savedPonderSoft) timeUp = true;
            }
            if (timeUp || (nodeLimit && totalNodes() >= nodeLimit)) stopFlag = true;
        } else if (nodeLimit && totalNodes() >= nodeLimit) {
            stopFlag = true;
        }
    }
    if (stopFlag) return 0;
    if (ply >= MAXPLY - 1) {
#ifdef GM_STATS
        td.stats.evalMaxPlyQs++;
#endif
        return evaluate(p);
    }
    bool chk = chkArg >= 0 ? (bool)chkArg : inCheckP(p); // search() already computed it
    if (p.half >= 100) {
        // F2: same rule as F1 -- mate at half>=100 stays mate, else draw 0.
        // Not in check: immediate draw. In check: legal-move scan first
        // (blind return 0 would mis-score a mated-at-100 position).
        // Only paid when half>=100; normal qsearch nodes add one branch.
        if (!chk) return 0;
        PinInfo piH; initPinInfo(p, piH, 1);
        int mvH[MAXGENMOVES], nH = genLegalMoves(p, mvH, false, piH);
        return nH ? 0 : -MATE + ply;
    }
    int origAlpha = alpha;
    bool pvQS = pvQSArg >= 0 ? (bool)pvQSArg : (beta - alpha > 1);
    // R02 probe (spec 09): after half>=100, before stand-pat; only !chk && !pvQS;
    // bound-fit returns only (LOWER>=beta, UPPER<=alpha); EXACT never returned.
    if (optQsearchTT && !chk && !pvQS && ttPtr) {
#ifdef GM_STATS
        td.stats.qsTTProbes++;
#endif
        const TTE &e = ttPtr[p.key & ttMask];
        uint64_t d = e.data.load(memory_order_relaxed);
        uint64_t k = e.keyXor.load(memory_order_relaxed) ^ d;
        if (k == p.key) {
            int tm; int16_t ts; int8_t td_; uint8_t tf;
            unpackTTData(d, tm, ts, td_, tf);
#ifdef GM_STATS
            if (tf != 0) {
                td.stats.qsTTHits++;
                if (tf == T_EXACT) td.stats.qsTTHitExact++;
                else if (tf == T_LOWER) td.stats.qsTTHitLower++;
                else if (tf == T_UPPER) td.stats.qsTTHitUpper++;
                if (td_ > 0) td.stats.qsTTHitDepthPos++;
            }
#endif
            if (tf != 0 && tf != T_EXACT) {
                int s = fromTT(ts, ply);
                if ((tf == T_LOWER && s >= beta) || (tf == T_UPPER && s <= alpha)) return s;
            }
        }
    }
    int stand = -INF;
    if (!chk) {
#ifdef GM_STATS
        td.stats.evalQsStandPat++;
#endif
        stand = evaluate(p);
        if (stand >= beta) {
#ifdef GM_STATS
            td.stats.qsStandPatFailHigh++;
#endif
            return stand;
        }
        if (stand > alpha) alpha = stand;
    }
    PinInfo pi; bool piInit = false;
    CheckOppInfo coqs; bool coqsInit = false;
    int best = chk ? -INF : stand, legal = 0;
    if (!optStagedPick) {
        int mv[MAXGENMOVES], n = genMoves(p, mv, !chk, chk ? 1 : 0);
        best = qsearchUnstaged(p, alpha, beta, ply, chk, stand, mv, n, legal, td);
        if (stopFlag) return 0;
    } else {
        int mv[MAXGENMOVES], sc[MAXGENMOVES], n;
        if (!chk) {
            int dummyQ = 0;
            genStagedMoves<true, 1000000>(p, 0, false, mv, sc, n, nullptr, dummyQ);
        } else {
            n = genMoves(p, mv, false, 1);
            for (int i = 0; i < n; i++) {
                int m = mv[i], from = mfrom(m), to = mto(m), promo = mpromo(m);
                int victim = (m & EPF) ? PAWN : (p.mb[to] == EMPTY ? -1 : p.mb[to] % 6);
                if (victim >= 0) sc[i] = 1000000 + VAL[victim] * 16 - VAL[p.mb[from] % 6] / 16 + VAL[promo];
                else if (promo) sc[i] = 1000000 + VAL[promo];
                else if (m == td.killers[ply][0]) sc[i] = 900000;
                else if (m == td.killers[ply][1]) sc[i] = 800000;
                else sc[i] = td.history[p.side][from][to];
            }
        }
        for (int i = 0; i < n; i++) {
            int bi = i; for (int j = i + 1; j < n; j++) if (sc[j] > sc[bi]) bi = j;
            swap(sc[i], sc[bi]); swap(mv[i], mv[bi]);
            int m = mv[i];
            if (!chk && !mpromo(m)) {
                int victim = (m & EPF) ? PAWN : p.mb[mto(m)] % 6;
                if (stand + VAL[victim] + optDeltaMargin < alpha) continue; // delta pruning before SEE
                if (!piInit) { initPinInfo(p, pi, chk ? 1 : 0); piInit = true; }
                if (!isLegalMove(p, m, pi)) continue;
#if GM_SEE
                if (seeMove(p, m) < 0) continue; // lazy SEE
#endif
            } else {
                if (!piInit) { initPinInfo(p, pi, chk ? 1 : 0); piInit = true; }
                if (!isLegalMove(p, m, pi)) continue;
            }
            if (!coqsInit) { initCheckOppInfo(p, coqs); coqsInit = true; }
            int childChk = givesCheckMove(p, m, coqs) ? 1 : 0;
            Pos q = p; makeMoveLegal(q, m);
#if defined(__GNUC__) || defined(__clang__)
            if (optQsearchTT && ttPtr) __builtin_prefetch(&ttPtr[q.key & ttMask]);
#endif
            legal++;
            int s = -qsearch(q, -beta, -alpha, ply + 1, childChk, (beta - alpha > 1) ? 1 : 0, td);
            if (stopFlag) return 0;
            if (s > best) { best = s; if (s > alpha) { alpha = s; if (s >= beta) break; } }
        }
    }
    if (chk && legal == 0) return -MATE + ply;
#ifdef GM_STATS
    if (!chk && best <= origAlpha) td.stats.qsFailLow++;
#endif
    if (!chk) qsTTStoreBound(p, best, origAlpha, beta); // R02 exit store (helper gates bound/mode/protection)
    return best;
}

// R12 corrected IIR predicate (spec05 5B.1 PV tier + 5B.3 exclusions), pure for
// white-box testing: fires iff enabled, gm-PV window (beta-alpha>1, passed in),
// no TT move from the probe, not in check, ply>0 (root excluded, 5B.3), and
// depth >= minDepth. stopFlag excluded structurally (search returns before the
// gate when stopped); singular-exclusion/verification-root exclusions are moot
// until R13/R14 land (no such flag exists yet).
static inline bool iirEligible(bool enabled, bool pv, int ttMove, bool chk, int depth, int ply, int minDepth, bool cutNode = false, int excludedMove = 0) {
    return enabled && (pv || cutNode) && !excludedMove && ttMove == 0 && !chk && ply > 0 && depth >= minDepth;
}

#if defined(__GNUC__) || defined(__clang__)
__attribute__((noinline))
#endif
static void recordQuietCutoff(ThreadData &td, int us, int m, int prevMove, int depth, int ply, const int *quietList, int nq) {
    if (optCounterMove && prevMove) td.counterMove[us][mfrom(prevMove)][mto(prevMove)] = m;
    if (td.killers[ply][0] != m) { td.killers[ply][1] = td.killers[ply][0]; td.killers[ply][0] = m; }
    int bonus = optHistoryTune ? min(16 * depth * depth, 2048) : min(depth * depth, 400);
    bool recorded = false;
    for (int k = 0; k < nq; k++) {
        int qm = quietList[k]; int &h = td.history[us][mfrom(qm)][mto(qm)];
        int b = (qm == m) ? bonus : -bonus;
        if (qm == m) recorded = true;
        h += b - h * abs(b) / 16384;
    }
    if (!recorded) { int &h = td.history[us][mfrom(m)][mto(m)]; h += bonus - h * bonus / 16384; }
}

static int search(Pos &p, int depth, int alpha, int beta, int ply, bool nullOk, int prevMove = 0, int chkArg = -1, bool cutNode = false, int excludedMove = 0, ThreadData &td = mainTD, int pliesFromNull = 100) {
    if (!excludedMove) td.pvLen[ply] = ply;
    bool pv = beta - alpha > 1;
    if (ply > 0) {
        if (p.half >= 100) {
            // F1: mate/stalemate on the 100th halfmove beats the 50-move draw
            // (legal-move test before halfmove test, as in gameOver()). Scan
            // for any legal move only on this rare path; normal nodes unchanged.
            PinInfo piH; initPinInfo(p, piH, chkArg);
            int mvH[MAXGENMOVES], nH = genLegalMoves(p, mvH, false, piH);
            if (!nH) return piH.checkers ? -MATE + ply : 0;
            return 0;
        }
        int repLim = min((int)p.half, pliesFromNull);
        if (repLim >= 4) {
#ifdef GM_STATS
            td.stats.repScanCalls++;
#endif
            for (int i = td.histN - 3; i >= 0 && i >= td.histN - 1 - repLim; i -= 2) {
#ifdef GM_STATS
                td.stats.repScanCompares++;
#endif
                if (td.histKeys[i] == p.key) return 0;
            }
        }
        alpha = max(alpha, -MATE + ply); beta = min(beta, MATE - ply - 1);
        if (alpha >= beta) return alpha;
    }
    bool chk = chkArg >= 0 ? (bool)chkArg : inCheckP(p);
    if (chk && !excludedMove && ply + depth < MAXPLY - 1) depth++;
    if (depth <= 0) return qsearch(p, alpha, beta, ply, chk ? 1 : 0, (beta - alpha > 1) ? 1 : 0, td);
    td.nodes++;
    if (shouldPollNodes(td.nodes)) {
        td.reportedNodes.store(td.nodes, memory_order_relaxed);
        if (td.threadId == 0) {
            bool timeUp = elapsedMs() > hardMs;
            if (!timeUp && ponderHitFlag.load(memory_order_acquire)) {
                long long nowNs = chrono::duration_cast<chrono::nanoseconds>(chrono::steady_clock::now().time_since_epoch()).count();
                long long hitMs = (nowNs - ponderHitTimeNs.load(memory_order_relaxed)) / 1000000LL;
                if (hitMs > savedPonderHard || hitMs > savedPonderSoft) timeUp = true;
            }
            if (timeUp || (nodeLimit && totalNodes() >= nodeLimit)) stopFlag = true;
        } else if (nodeLimit && totalNodes() >= nodeLimit) {
            stopFlag = true;
        }
    }
    if (stopFlag) return 0;
    if (ply >= MAXPLY - 1) {
#ifdef GM_STATS
        td.stats.evalMaxPlySearch++;
#endif
        return evaluate(p);
    }

    TTE *ePtr = ttPtr ? &ttPtr[p.key & ttMask] : nullptr;
    int ttMove = 0;
    bool ttHit = false;
    int ttScore = 0;
    int ttDepth = 0;
    uint8_t ttFlag = 0;
    if (!excludedMove && ePtr) {
#ifdef GM_STATS
        td.stats.ttProbes++;
#endif
        uint64_t d = ePtr->data.load(memory_order_relaxed);
        uint64_t k = ePtr->keyXor.load(memory_order_relaxed) ^ d;
        int tm; int16_t ts; int8_t td_; uint8_t tf;
        unpackTTData(d, tm, ts, td_, tf);
        if (k == p.key && tf != 0) {
#ifdef GM_STATS
            td.stats.ttHits++;
#endif
            ttHit = true;
            ttMove = tm;
            ttScore = fromTT(ts, ply);
            ttDepth = td_;
            ttFlag = tf;
            if (!pv && ply > 0 && ttDepth >= depth) {
                if (ttFlag == T_EXACT || (ttFlag == T_LOWER && ttScore >= beta) || (ttFlag == T_UPPER && ttScore <= alpha)) {
#ifdef GM_STATS
                    td.stats.ttCutoffs++;
#endif
                    return ttScore;
                }
            }
        }
    }
    // Syzygy in-search WDL probe (B01): ply>0 only (root handled by DTZ
    // probe in the UCI go path; probing ply0 would return a score with no PV
    // move and break think()). Fires at remaining depth >=
    // optSyzygyProbeDepth (when >0), castle==0, half==0 (Fathom's wdl wrapper
    // rejects rule50!=0 -- cursed/blessed ambiguity is a root-DTZ concern),
    // pieces <= limit; qsearch never probes (this site is after depth<=0).
    // Adjusts win/loss by ply so search prefers faster TB conversions and
    // stores ply-normalized exact TT entry via toTT().
    // Inert when TB off (tbEnabled/optSyzygyProbeLimit gates inside).
    // A-S8-02: return TB WDL score directly without writing halfmove-blind
    // depth-100 T_EXACT entries to the shared TT (which could break 50-move
    // draws on half>0 transpositions).
    if (!excludedMove && tbEnabled && ply > 0 && optSyzygyProbeDepth > 0 && depth >= optSyzygyProbeDepth) {
        int tbScore;
        if (tbProbeWdl(p, tbScore)) {
            if (tbScore > 0) tbScore -= ply;
            else if (tbScore < 0) tbScore += ply;
            return tbScore;
        }
    }
    int us = p.side;
    // R12 corrected IIR: optIIR=0 inert. Fires on PV nodes (minDepth = optIIRDepth)
    // and cut nodes (minDepth = 4) via iirEligible(). Site kept after TT/TB probe
    // and before static eval/RFP/null; depth-- feeds the RFP margin and null
    // reduction below (known interaction, logged in reports/r12-iir.md).
    // optIIRNonPV is deprecated/inert (kept registered for UCI compatibility).
    if (iirEligible(optIIR, pv, ttMove, chk, depth, ply, optIIRDepth, cutNode, excludedMove)) depth--; // internal iterative reduction (PV + cut-node)
#ifdef GM_STATS
    if (!chk) {
        td.stats.evalSearch++;
        td.stats.staticEvalSites++;
        if (pv) td.stats.staticEvalPV++;
        if (ttHit) {
            td.stats.staticEvalTTHitAny++;
            if (ttFlag == T_EXACT) {
                if (abs(ttScore) < TB_SCORE_BASE - MAXPLY) td.stats.staticEvalTTExactTB++;
                if (abs(ttScore) < MATE - MAXPLY) td.stats.staticEvalTTExactMate++;
            }
        }
    }
#endif
    int staticEval = chk ? -INF : evaluate(p); // (S5(d) lazy-PV eval tried & reverted: paired A/B slower)
    int eval = staticEval;
    if (optTTScoreEval && !chk && ttHit && isNormalScore(ttScore)) {
        if (ttFlag == T_EXACT || (ttFlag == T_LOWER && ttScore > eval) || (ttFlag == T_UPPER && ttScore < eval)) {
            eval = ttScore;
        }
    }
    if (!pv && !chk && ply > 0 && !excludedMove && isNormalScore(beta)) {
        if (depth <= 6 && eval - optRfpMargin * depth >= beta) return eval; // reverse futility
        if (depth <= 3 && isNormalScore(alpha) && eval + 300 + 200 * depth < alpha) { // razoring
#ifdef GM_STATS
            td.stats.razorQsCalls++;
#endif
            int v = qsearch(p, alpha, alpha + 1, ply, 0, 0, td);
            if (stopFlag) return 0;
            if (v <= alpha) return v;
        }
        if (nullOk && depth >= 3 && eval >= beta && (p.occ[us] & ~(p.bb[us * 6 + PAWN] | p.bb[us * 6 + KING]))) {
#ifdef GM_STATS
            td.stats.nullAttempts++;
#endif
            Pos q = p;
            if (q.ep >= 0) { if (epPlayable(q)) q.key ^= zEp[q.ep & 7]; q.ep = -1; } // F9: clear EP key term only if hashed
            q.side ^= 1; q.key ^= zSide; // A-S2-02: do not increment halfmove on null move
#if defined(__GNUC__) || defined(__clang__)
            if (ttPtr) __builtin_prefetch(&ttPtr[q.key & ttMask]);
#endif
            int R = optNullRBase + depth / optNullRDepthDiv + min((eval - beta) / optNullEvalDiv, 3);
            td.histKeys[td.histN++] = q.key;
            int s = -search(q, depth - 1 - R, -beta, -beta + 1, ply + 1, false, 0, 0, !cutNode, 0, td, 0);
            td.histN--;
            if (stopFlag) return 0;
            if (s >= beta) {
#ifdef GM_STATS
                td.stats.nullCutoffs++;
#endif
                return s >= TB_SCORE_BASE - MAXPLY ? beta : s;
            }
        }
    }
    int best = -INF, bestMove = 0, legal = 0, quiets = 0, origAlpha = alpha, multiCutVal = 0;
    int quietList[64], nq = 0; // F5 variant: penalty list stays capped at 64 (see cutoff block)
    enum { TM_CONT = 0, TM_BETA = 1, TM_STOP = 2, TM_MULTICUT = 3 };
    PinInfo pi; bool piInit = false;
    CheckOppInfo co; bool coInit = false;
    bool tally = (td.threadId == 0) && tsTally;
    auto tryMove = [&](int m, int seeHint) -> int {
        // R26 root-share tally: snapshot only at ply 0 when tallying (off => one
        // predictable branch, no node/search effect). Pre-recursion exits spend
        // 0 nodes, so accumulators are added only on the post-search exits below.
        long long tsBefore = (ply == 0 && tally) ? td.nodes : 0;
        int tsIdx = (ply == 0 && tally) ? (mfrom(m) * 64 + mto(m)) : 0;
        // Syzygy root filter (tbProbeRoot DRAW/cursed/blessed): ply0 only,
        // rootFilterN==0 (bench/perft/TB-off) => branch never skips a move.
        if (ply == 0 && rootFilterN > 0) {
            bool inFilter = false;
            for (int k = 0; k < rootFilterN; k++) if (rootFilterMoves[k] == m) { inFilter = true; break; }
            if (!inFilter) return TM_CONT;
        }
        if (m == excludedMove) return TM_CONT;
        if (!piInit) { initPinInfo(p, pi, chk ? 1 : 0); piInit = true; }
        if (!isLegalMove(p, m, pi)) return TM_CONT;
        legal++;
        bool capture = (m & EPF) || p.mb[mto(m)] != EMPTY;
        bool quiet = !capture && !mpromo(m);
        int moveGivesCheck = -1;
        auto getGivesCheck = [&]() -> bool {
            if (moveGivesCheck < 0) {
                if (!coInit) { initCheckOppInfo(p, co); coInit = true; }
                moveGivesCheck = givesCheckMove(p, m, co) ? 1 : 0;
            }
            return moveGivesCheck != 0;
        };
        // R15 SEE pruning (SPECS/07 part B): after legality, before futility/LMP
        // and recursion. Never prune first legal move, PV node, in-check node,
        // checking move, TT move, or when best is mate-lost. Pruned moves are
        // not searched and not recorded in quietList (return precedes both).
#if GM_SEE
        if (optSeePrune && legal > 1 && !pv && !chk && best > -(TB_SCORE_BASE - MAXPLY) && m != ttMove) {
            if (capture && !mpromo(m) && depth <= optSeeCapDepth && !getGivesCheck()) { // B1 captures
                td.seeEligibleCap++; // eligible = all gates above + margin comparison below
                int sv = (seeHint != SEE_HINT_UNKNOWN) ? seeHint : seeMove(p, m); // cached by picker where computed
                if (seeCapPrune(sv, depth, optSeeCapSlope, optSeeCapDepth)) { td.seePrunedCap++; return TM_CONT; }
            } else if (optSeePruneQuiet && quiet && !(m & CASF) && depth < optSeeQuietDepth && !getGivesCheck()) { // B2 quiets (skip this move only)
                td.seeEligibleQuiet++;
                int sv = seeQuietMove(p, m); // computed here: only cost when B2 on
                if (seeQuietPrune(sv, depth, optSeeQuietSlope, optSeeQuietDepth)) { td.seePrunedQuiet++; return TM_CONT; }
            }
        }
#endif
        if (quiet && !pv && ply > 0 && !chk && best > -(TB_SCORE_BASE - MAXPLY) && legal > 1) {
            if ((depth <= 4 && quiets >= optLmpBase + depth * depth) ||
                (depth <= 3 && eval + optFutilityBase + optFutilitySlope * depth <= alpha)) {
                if (!getGivesCheck()) return TM_CONT;
            }
        }
        int extension = 0;
        if (ply > 0 && m == ttMove && !excludedMove && depth >= 8 && ttHit &&
            ttDepth >= depth - 3 && ttFlag != T_UPPER && isNormalScore(ttScore)) {
#ifdef GM_STATS
            td.stats.singularCalls++;
#endif
            int singularBeta = max(ttScore - 2 * depth, -MATE + MAXPLY);
            int singularDepth = (depth - 1) / 2;
            int seScore = search(p, singularDepth, singularBeta - 1, singularBeta, ply, false, prevMove, chk ? 1 : 0, cutNode, m, td, pliesFromNull);
            if (stopFlag) return TM_STOP;
            if (seScore < singularBeta) {
                extension = (ply + depth < MAXPLY - 1) ? 1 : 0;
            } else if (!pv && singularBeta >= beta) {
                multiCutVal = singularBeta;
                return TM_MULTICUT;
            } else if (!pv && ttScore >= beta) {
                extension = -1;
            }
        }
        int newDepth = depth - 1 + extension;
        if (quiet) { quiets++; if (nq < 64) quietList[nq++] = m; }
        Pos q = p;
        makeMoveLegal(q, m);
#if defined(__GNUC__) || defined(__clang__)
        if (ttPtr) __builtin_prefetch(&ttPtr[q.key & ttMask]);
#endif
        td.histKeys[td.histN++] = q.key;
        int childChk = getGivesCheck() ? 1 : 0;
        bool givesCheck = quiet && childChk;
        int s;
        if (legal == 1) s = -search(q, newDepth, -beta, -alpha, ply + 1, true, m, childChk, pv ? false : !cutNode, 0, td, pliesFromNull + 1);
        else {
            int r = 0;
            if (depth >= 3 && quiet && !chk) {
                r = lmrT[min(depth, 63)][min(legal, 63)];
                if (pv) r--;
                if (givesCheck) r--;
                if (m == td.killers[ply][0] || m == td.killers[ply][1]) r--;
                r = max(0, min(r, max(0, newDepth - 1)));
            }
#ifdef GM_STATS
            if (r > 0) td.stats.lmrAttempts++;
#endif
            s = -search(q, newDepth - r, -alpha - 1, -alpha, ply + 1, true, m, childChk, true, 0, td, pliesFromNull + 1);
            if (s > alpha && r > 0) {
#ifdef GM_STATS
                td.stats.lmrResearches++;
#endif
                s = -search(q, newDepth, -alpha - 1, -alpha, ply + 1, true, m, childChk, !cutNode, 0, td, pliesFromNull + 1);
            }
            if (s > alpha && s < beta) s = -search(q, newDepth, -beta, -alpha, ply + 1, true, m, childChk, false, 0, td, pliesFromNull + 1);
        }
        td.histN--;
        if (stopFlag) { if (ply == 0 && tally) td.rootShareAcc[tsIdx] += td.nodes - tsBefore; return TM_STOP; }
        if (s > best) {
            best = s; bestMove = m;
            if (s > alpha) {
                alpha = s;
                if (!excludedMove) {
                    td.pvTable[ply][ply] = m;
                    for (int k = ply + 1; k < td.pvLen[ply + 1]; k++) td.pvTable[ply][k] = td.pvTable[ply + 1][k];
                    td.pvLen[ply] = max(td.pvLen[ply + 1], ply + 1);
                }
                if (s >= beta) {
                    if (quiet) recordQuietCutoff(td, us, m, prevMove, depth, ply, quietList, nq);
                    if (ply == 0 && tally) td.rootShareAcc[tsIdx] += td.nodes - tsBefore; // R26 tally (beta exit)
                    return TM_BETA;
                }
            }
        }
        if (ply == 0 && tally) td.rootShareAcc[tsIdx] += td.nodes - tsBefore; // R26 tally (fallthrough exit)
        return TM_CONT;
    };

    auto storeMultiCutTT = [&]() {
        if (!excludedMove && ePtr && !(ply == 0 && rootFilterN > 0)) {
            int writerDepth = min(depth, 100);
            uint64_t nd = packTTData(ttMove, (int16_t)toTT(multiCutVal, ply), (int8_t)writerDepth, T_LOWER);
            ePtr->keyXor.store(p.key ^ nd, memory_order_relaxed);
            ePtr->data.store(nd, memory_order_relaxed);
            if (!ttDirty) ttDirty = true;
        }
    };
    int mv[MAXGENMOVES], mvSc[MAXGENMOVES], mvSee[MAXGENMOVES];
    if (!optStagedPick) {
        int n = genMoves(p, mv, false, chk ? 1 : 0);
        for (int i = 0; i < n; i++) { mvSee[i] = SEE_HINT_UNKNOWN; mvSc[i] = scoreMove(p, mv[i], ttMove, ply, prevMove, &mvSee[i], td); } // scoreMove caches capture SEE (R15)
        for (int i = 0; i < n; i++) {
            int bi = i; for (int j = i + 1; j < n; j++) if (mvSc[j] > mvSc[bi]) bi = j;
            swap(mvSc[i], mvSc[bi]); swap(mv[i], mv[bi]); swap(mvSee[i], mvSee[bi]);
            int res = tryMove(mv[i], mvSee[i]);
            if (res == TM_STOP) return 0;
            if (res == TM_MULTICUT) { storeMultiCutTT(); return multiCutVal; }
            if (res == TM_BETA) break;
        }
    } else {
        // Stage 0: TT move before genMoves/scoreMove/SEE.
        int searchedTT = 0;
        if (ttMove && isPseudoLegal(p, ttMove)) {
            searchedTT = ttMove;
            int res = tryMove(ttMove, SEE_HINT_UNKNOWN); // TT move: exempt inside tryMove by m != ttMove
            if (res == TM_STOP) return 0;
            if (res == TM_MULTICUT) { storeMultiCutTT(); return multiCutVal; }
            if (res == TM_BETA) goto done_moves;
        }
        {
            int capMv[MAXGENMOVES], nCap, nQuiet = 0;
            U64 bCache[64], rCache[64], bValid = 0, rValid = 0;
            // Quiets land in mv[0..nQuiet), capture scores in mvSc, capture SEE
            // hints in mvSee (sp3 in-place reuse: bad captures compact into the
            // front slots of capMv/mvSc/mvSee, stage-4 quiet scores reuse mvSc).
            genStagedMoves<true, 0>(p, searchedTT, chk, capMv, mvSc, nCap, nullptr, nQuiet, bCache, rCache, &bValid, &rValid);
            // Stage 1: Good captures (lazy SEE >= 0) & promotions; bad captures
            // compact in-place (nBad <= i always).
            int nBad = 0;
            for (int i = 0; i < nCap; i++) {
                int bi = i; for (int j = i + 1; j < nCap; j++) if (mvSc[j] > mvSc[bi]) bi = j;
                swap(mvSc[i], mvSc[bi]); swap(capMv[i], capMv[bi]);
                int m = capMv[i];
                int curSc = mvSc[i];
                if (!piInit) { initPinInfo(p, pi, chk ? 1 : 0); piInit = true; }
                if (!isLegalMove(p, m, pi)) {
#ifdef GM_STATS
                    td.stats.stage1PickedCaps++;
                    td.stats.stage1IllegalCaps++;
#endif
                    continue;
                }
#ifdef GM_STATS
                td.stats.stage1PickedCaps++;
#endif
                bool isCap = (m & EPF) || p.mb[mto(m)] != EMPTY || mpromo(m);
                int seeHint = SEE_HINT_UNKNOWN;
#if GM_SEE
                if (isCap) {
                    int s = seeMove(p, m);
                    seeHint = s; // cache for tryMove: never recompute in the pruning site
                    if (s < 0) {
                        capMv[nBad] = m; mvSc[nBad] = optOrderTune ? (s * 16 + curSc / 16) : (curSc + max(s, -1600) / 8); mvSee[nBad] = s; nBad++;
                        continue;
                    }
                }
#endif
                int res = tryMove(m, seeHint);
                if (res == TM_STOP) return 0;
                if (res == TM_MULTICUT) { storeMultiCutTT(); return multiCutVal; }
                if (res == TM_BETA) goto done_moves;
            }
            // Generate quiets lazily only if Stage 1 did not cause a beta cutoff.
#ifdef GM_STATS
            td.stats.genQuietCalls++;
#endif
            genQuietMoves(p, searchedTT, chk, mv, nQuiet, MAXGENMOVES - nCap, bCache, rCache, bValid, rValid);
            // Stage 2: Killers (scanned from quiet slice mv[0..nQuiet) so they aren't searched twice).
            for (int ki = 0; ki < 2; ki++) {
                int km = td.killers[ply][ki];
                if (!km || km == searchedTT || (ki == 1 && km == td.killers[ply][0])) continue;
                for (int i = 0; i < nQuiet; i++) {
                    if (mv[i] == km) {
                        mv[i] = mv[--nQuiet];
                        int res = tryMove(km, SEE_HINT_UNKNOWN);
                        if (res == TM_STOP) return 0;
                        if (res == TM_MULTICUT) { storeMultiCutTT(); return multiCutVal; }
                        if (res == TM_BETA) goto done_moves;
                        break;
                    }
                }
            }
            // Stage 3: Bad captures (SEE < 0), compacted in capMv/mvSc/mvSee[0..nBad).
            for (int i = 0; i < nBad; i++) {
                int bi = i; for (int j = i + 1; j < nBad; j++) if (mvSc[j] > mvSc[bi]) bi = j;
                swap(mvSc[i], mvSc[bi]); swap(capMv[i], capMv[bi]); swap(mvSee[i], mvSee[bi]);
                int res = tryMove(capMv[i], mvSee[i]); // cached stage-1 SEE
                if (res == TM_STOP) return 0;
                if (res == TM_MULTICUT) { storeMultiCutTT(); return multiCutVal; }
                if (res == TM_BETA) goto done_moves;
            }
            // Stage 4: Remaining quiets (scored lazily only if reached, reusing mvSc).
#ifdef GM_STATS
            td.stats.stage4Entries++;
            if (nQuiet > 0) td.stats.stage4WithQuiets++;
#endif
            int cm = (optCounterMove && prevMove) ? td.counterMove[us][mfrom(prevMove)][mto(prevMove)] : 0;
            for (int i = 0; i < nQuiet; i++) {
                int m = mv[i];
                int sc = td.history[us][mfrom(m)][mto(m)];
                if (m == cm) sc += optCounterMoveBonus;
                mvSc[i] = sc;
            }
            for (int i = 0; i < nQuiet; i++) {
                int bi = i; for (int j = i + 1; j < nQuiet; j++) if (mvSc[j] > mvSc[bi]) bi = j;
                swap(mvSc[i], mvSc[bi]); swap(mv[i], mv[bi]);
                int res = tryMove(mv[i], SEE_HINT_UNKNOWN);
                if (res == TM_STOP) return 0;
                if (res == TM_MULTICUT) { storeMultiCutTT(); return multiCutVal; }
                if (res == TM_BETA) goto done_moves;
            }
        }
    }
    done_moves:
    if (legal == 0) return excludedMove ? alpha : (chk ? -MATE + ply : 0);
    uint8_t flag = best >= beta ? T_LOWER : (best > origAlpha ? T_EXACT : T_UPPER);
    // Root-filter searches (TB DRAW / `go searchmoves`, ply 0 only) must not STORE
    // their subset-exact score/move into the shared TT: a later unfiltered search
    // reaching this position at ply>0 could cut off on a subset score. Skipping
    // the store loses only a root ordering hint (root is PV, never TT-cut).
    // rootFilterN==0 in bench/perft/TB-off => condition never fires there.
    if (!excludedMove && ePtr && !(ply == 0 && rootFilterN > 0)) {
        uint64_t od = ePtr->data.load(memory_order_relaxed);
        uint64_t ok = ePtr->keyXor.load(memory_order_relaxed) ^ od;
        int om; int16_t os; int8_t odepth; uint8_t oflag;
        unpackTTData(od, om, os, odepth, oflag);
        if (ok != p.key || depth >= odepth - 2 || flag == T_EXACT) {
            int writerDepth = min(depth, 100);
#ifdef GM_STATS
            td.stats.ttStores++;
            if (oflag != 0) {
                if (ok == p.key) td.stats.ttOverwriteSameKey++;
                else td.stats.ttEvictDiffKey++;
                if (writerDepth < odepth) td.stats.ttDowngrade++;
            }
#endif
            uint64_t nd = packTTData(bestMove, (int16_t)toTT(best, ply), (int8_t)writerDepth, flag);
            ePtr->keyXor.store(p.key ^ nd, memory_order_relaxed);
            ePtr->data.store(nd, memory_order_relaxed);
            if (!ttDirty) ttDirty = true;
        }
    }
    return best;
}

static int search(Pos &p, int depth, int alpha, int beta, int ply, bool nullOk, int prevMove, int chkArg, bool cutNode, int excludedMove, ThreadData &td, int pliesFromNull);

// A-S15-02 (B-S8-S4): persistent RAII worker thread pool (replaces per-move spawn/join).
struct WorkerPool {
    mutex mtx;
    condition_variable cvStart;
    condition_variable cvDone;
    vector<thread> threads;
    uint64_t jobGen = 0;
    int activeWorkers = 0;
    bool shuttingDown = false;
    Pos jobRoot;
    int jobRootChk = 0;
    int jobMaxDepth = 64;
    int jobDeltaBase = 20;

    void workerLoop(int idx) {
        ThreadData &htd = *helperTDs[idx];
        bindPawnTT(htd.pawnTT);
#ifdef GM_STATS
        bindGMStats(htd);
#endif
        uint64_t seenGen = 0;
        for (;;) {
            Pos hRoot;
            int hRootChk, hMaxDepth, hDeltaBase;
            {
                unique_lock<mutex> lk(mtx);
                cvStart.wait(lk, [&] { return shuttingDown || jobGen != seenGen; });
                if (shuttingDown) return;
                seenGen = jobGen;
                hRoot = jobRoot;
                hRootChk = jobRootChk;
                hMaxDepth = jobMaxDepth;
                hDeltaBase = jobDeltaBase + ((idx + 1) % 3) * 5;
            }
            int hScore = 0;
            for (int depth = 1; depth <= hMaxDepth; depth++) {
                if (stopFlag.load(memory_order_relaxed)) break;
                if (depth > 1 && depth < hMaxDepth && ((depth + htd.threadId) & 1) == 0) continue;
                int alpha = -INF, beta = INF, delta = hDeltaBase;
                if (depth >= 5) { alpha = max(hScore - delta, -INF); beta = min(hScore + delta, INF); }
                int s = 0;
                for (;;) {
                    s = search(hRoot, depth, alpha, beta, 0, false, 0, hRootChk, false, 0, htd);
                    if (stopFlag.load(memory_order_relaxed)) break;
                    if (s <= alpha) { beta = (alpha + beta) / 2; alpha = max(alpha - delta, -INF); delta *= 2; }
                    else if (s >= beta) { beta = min(beta + delta, INF); delta *= 2; }
                    else break;
                    if (delta > 800) { alpha = -INF; beta = INF; }
                }
                if (stopFlag.load(memory_order_relaxed)) break;
                hScore = s;
                htd.reportedNodes.store(htd.nodes, memory_order_relaxed);
            }
            htd.reportedNodes.store(htd.nodes, memory_order_relaxed);
            {
                lock_guard<mutex> lk(mtx);
                if (--activeWorkers == 0) cvDone.notify_all();
            }
        }
    }

    void ensureSize(int n) {
        if ((int)threads.size() == n) return;
        if (n < (int)threads.size()) {
            shutdown();
        }
        while ((int)threads.size() < n) {
            int idx = (int)threads.size();
            try {
                threads.emplace_back([this, idx]() { workerLoop(idx); });
            } catch (...) {
                break;
            }
        }
    }

    void start(int numHelpers, const Pos &root, int rootChk, int maxD, int deltaBase) {
        ensureSize(numHelpers);
        int n = (int)threads.size();
        if (n <= 0) return;
        {
            lock_guard<mutex> lk(mtx);
            jobRoot = root;
            jobRootChk = rootChk;
            jobMaxDepth = maxD;
            jobDeltaBase = deltaBase;
            activeWorkers = n;
            jobGen++;
        }
        cvStart.notify_all();
    }

    void waitDone() {
        unique_lock<mutex> lk(mtx);
        if (activeWorkers == 0) return;
        stopFlag.store(true, memory_order_relaxed);
        cvDone.wait(lk, [&] { return activeWorkers == 0; });
    }

    void shutdown() {
        {
            lock_guard<mutex> lk(mtx);
            if (threads.empty()) { shuttingDown = false; return; }
            shuttingDown = true;
            stopFlag.store(true, memory_order_relaxed);
        }
        cvStart.notify_all();
        for (auto &t : threads) if (t.joinable()) t.join();
        threads.clear();
        {
            lock_guard<mutex> lk(mtx);
            shuttingDown = false;
            activeWorkers = 0;
        }
    }

    ~WorkerPool() { shutdown(); }
};
static WorkerPool workerPool;

static int think(Pos &root, bool quiet = false) {
    // Section 7: stopFlag is cleared by the CALLER (UCI `go` handler before thread
    // spawn; bench/play loops before calling) -- NOT here. Clearing at entry raced
    // an immediately-following `stop` (main thread set it + blocked in join, then
    // this clear undid it and the search ran on).
    t0 = chrono::steady_clock::now(); mainTD.nodes = 0; mainTD.reportedNodes.store(0, memory_order_relaxed);
    pvLen[0] = 0; lastCompletedPVLen = 0; // A-S2-03 / B-S9-A3: prevent stale ponder leak
    bindPawnTT(mainTD.pawnTT);
#ifdef GM_STATS
    bindGMStats(mainTD);
#endif
    tsTally = optTimeShare || optTimeShareTrace; // R26: tally gate for this search (verified-mate probes before think() may leave it stale; think resets accumulators per iteration)
    long long tsSoftBase = softMs, tsHardBase = hardMs; // R26: allocation captured at entry; never mutated by the new form
    bool tsEligibleGo = tsClockEligible; // R26: UCI clock-go flag, captured before any search-internal state changes
    lastMateValid = false; // Phase 3: previous mate state is consumed/expired by entry; recaptured below only on a completed winning-mate iteration
    memset(killers, 0, sizeof killers);
    if (optCounterMove) memset(counterMove, 0, sizeof counterMove); // D4: runtime-gated (replaces #if GM_CM); gated scoring/updating make it inert when off
    for (auto &a : history) for (auto &b : a) for (auto &c : b) c /= 2;
    PinInfo rootPi; initPinInfo(root, rootPi);
    int mv[MAXGENMOVES], legalCount = genLegalMoves(root, mv, false, rootPi);
    if (!legalCount) { thinkScore = 0; return 0; }
    int bestMove = mv[0], onlyMove = mv[0];
    // Root filter (TB DRAW / `go searchmoves`): seed the fallback bestmove with
    // the first IN-FILTER legal move, so a stop before the first completed
    // iteration still returns an in-filter move (search() itself only ever
    // searches in-filter moves at ply 0, so completed-iteration PVs agree).
    // rootFilterN==0 in bench/play => seed stays mv[0], bit-identical.
    if (rootFilterN > 0) for (int i = 0; i < legalCount; i++) if (moveInSet(mv[i], rootFilterMoves, rootFilterN)) { bestMove = mv[i]; break; }
    if (legalCount == 1) { thinkScore = 0; return onlyMove; } // S7 instant move: no search can change it (nodes stay 0); under a nonempty legal-intersected filter the sole move is in-filter by construction
    int rootChk = rootPi.checkers ? 1 : 0;
    struct WorkerPoolGuard {
        WorkerPool &pool;
        bool active = false;
        ~WorkerPoolGuard() {
            if (active) pool.waitDone();
        }
    } workerGuard{workerPool, false};
    if (optThreads > 1) {
        int wantHelpers = optThreads - 1;
        if ((int)helperTDs.size() != wantHelpers) {
            workerPool.shutdown();
            try {
                while ((int)helperTDs.size() < wantHelpers) helperTDs.push_back(make_unique<ThreadData>());
            } catch (...) {
                // Keep however many helperTDs were allocated.
            }
            if ((int)helperTDs.size() > wantHelpers) helperTDs.resize(wantHelpers);
        }
        int numHelpers = (int)helperTDs.size();
        for (int i = 0; i < numHelpers; i++) {
            ThreadData &htd = *helperTDs[i];
            htd.threadId = i + 1;
            htd.nodes = 0;
            htd.reportedNodes.store(0, memory_order_relaxed);
            memset(htd.killers, 0, sizeof htd.killers);
            if (optCounterMove) memset(htd.counterMove, 0, sizeof htd.counterMove);
            for (auto &a : htd.history) for (auto &b : a) for (auto &c : b) c /= 2;
            htd.histN = mainTD.histN;
            memcpy(htd.histKeys, mainTD.histKeys, (size_t)mainTD.histN * sizeof(U64));
        }
        if (numHelpers > 0) {
            workerPool.start(numHelpers, root, rootChk, maxDepth, optAspirationDelta);
            workerGuard.active = true;
        }
    } else if (!helperTDs.empty()) {
        workerPool.shutdown();
        helperTDs.clear();
    }
    int score = 0;
    // Phase 3 stage-6 snapshot of the last COMPLETED iteration (score + PV).
    int completedPV[MAXPLY + 2], completedPVLen = 0, completedScore = 0; bool haveCompleted = false;
    int prevScore = 0, prevBest = 0, stable = 0; bool havePrev = false, extended = false; // S7 time mgmt state
    // R26 state: spec stability count (pure same-best persistence), score ring
    // (1/2/3 completed iterations ago, shifted at step 6), completed count.
    int tsStable = 0, tsScore1 = 0, tsScore2 = 0, tsScore3 = 0, tsCompleted = 0;
    bool tsHave1 = false, tsHave2 = false, tsHave3 = false;
    long long igPrevMs = 0, igLastNodes = 0, igPrevDur = 0; // IterGuard: prev completed-iter end time / node count / duration
    for (int depth = 1; depth <= maxDepth; depth++) {
        long long tsNodesBeforeIter = nodes; // R26: iteration node total = nodes - this at completion
        if (tsTally) memset(rootShareAcc, 0, sizeof rootShareAcc); // R26: reset per iteration (aspiration re-searches add to the same buckets)
        int alpha = -INF, beta = INF, delta = optAspirationDelta;
        if (depth >= 5) { alpha = max(score - delta, -INF); beta = min(score + delta, INF); }
        int s;
        for (;;) {
            s = search(root, depth, alpha, beta, 0, false, 0, rootChk);
            if (stopFlag) break;
            if (s <= alpha) { beta = (alpha + beta) / 2; alpha = max(alpha - delta, -INF); delta *= 2; }
            else if (s >= beta) { beta = min(beta + delta, INF); delta *= 2; }
            else break;
            if (delta > 800) { alpha = -INF; beta = INF; }
        }
        if (stopFlag) break;
        if (ponderHitFlag.exchange(false, memory_order_acquire)) {
            long long hitNs = ponderHitTimeNs.load(memory_order_relaxed);
            t0 = chrono::steady_clock::time_point(chrono::duration_cast<chrono::steady_clock::duration>(chrono::nanoseconds(hitNs)));
            softMs = savedPonderSoft;
            hardMs = savedPonderHard;
            tsSoftBase = savedPonderSoft;
            tsHardBase = savedPonderHard;
            tsEligibleGo = savedPonderTsEligible;
            extended = false;
            igPrevMs = 0; igPrevDur = 0; igLastNodes = nodes;
        }
        score = s;
        if (pvLen[0] > 0) bestMove = pvTable[0][0];
        mainTD.reportedNodes.store(mainTD.nodes, memory_order_relaxed);
        long long ms = elapsedMs();
        long long totN = totalNodes();
        if (!quiet) {
            long long nps;
            if (ms > 0) nps = totN * 1000 / ms;
            else {
                long long us = max(1LL, (long long)chrono::duration_cast<chrono::microseconds>(chrono::steady_clock::now() - t0).count());
                nps = totN * 1000000 / us;
            }
            printf("info depth %d score ", depth);
            if (abs(s) > MATE - MAXPLY) printf("mate %d", (s > 0 ? (MATE - s + 1) / 2 : -(MATE + s) / 2));
            else printf("cp %d", s);
            printf(" nodes %lld nps %lld time %lld pv", totN, nps, ms);
            for (int i = 0; i < pvLen[0]; i++) printf(" %s", moveStr(pvTable[0][i]).c_str());
            printf("\n");
#ifdef GM_STATS
            printf("info string diag hashfull %d tbprobes %lld tbhits %lld\n",
                   ttHashfull(), tbProbeCount.load(memory_order_relaxed), tbHitCount.load(memory_order_relaxed));
#endif
            fflush(stdout);
        }
        // Phase 3: snapshot this completed iteration for stage-6 capture. ms was
        // already sampled above, so this copy cannot perturb any break decision
        // in this iteration (bench-identical by construction).
        haveCompleted = true; completedScore = s;
        completedPVLen = min(pvLen[0], MAXPLY + 2);
        for (int i = 0; i < completedPVLen; i++) completedPV[i] = pvTable[0][i];
        lastCompletedPVLen = completedPVLen;
        for (int i = 0; i < completedPVLen; i++) lastCompletedPV[i] = completedPV[i];
        // R26 record (spec §4.1, step 1) + softEff (step 4). Mate-band scores get
        // factors exactly 1; drops involving a mate score contribute 0 (§8).
        long long tsIterNodes = nodes - tsNodesBeforeIter;
        long long tsSharePm = 0;
        if (tsTally && tsIterNodes > 0 && bestMove) {
            tsSharePm = rootShareAcc[mfrom(bestMove) * 64 + mto(bestMove)] * 1000 / tsIterNodes;
            tsSharePm = max(0LL, min(1000LL, tsSharePm));
        }
        bool tsMateBand = isDecisiveScore(s);
        bool tsPrevMate = tsHave1 && isDecisiveScore(tsScore1);
        tsStable = (havePrev && bestMove == prevBest) ? tsStable + 1 : 1; // spec count: reset to 1 on change
        int tsDrop1 = 0, tsDrop3 = 0;
        if (!tsMateBand && tsHave1 && !tsPrevMate) {
            tsDrop1 = tsScore1 - s;
            if (tsHave3 && isNormalScore(tsScore3)) tsDrop3 = tsScore3 - s;
        }
        int tsDropCp = max(0, max(tsDrop1, tsDrop3));
        long long tsSoftEff = tsSoftBase;
        bool tsApply = optTimeShare && tsEligibleGo && tsSoftBase < tsHardBase && tsCompleted >= 2 && !tsMateBand && !tsPrevMate;
        if (tsApply) {
            long long fLo = min((long long)optTimeShareLo, (long long)optTimeShareHi), fHi = max((long long)optTimeShareLo, (long long)optTimeShareHi);
            long long xShare = optTimeShareVariant ? 1000 - tsSharePm : tsSharePm; // S- grows with 1-share
            long long fShare = max(fLo, min(fHi, (long long)optTimeShareA + (long long)optTimeShareB * xShare / 1000));
            int stabIdx = max(0, min(3, tsStable - 1));
            long long fStable = stabIdx == 0 ? optTimeShareStab0 : stabIdx == 1 ? optTimeShareStab1 : stabIdx == 2 ? optTimeShareStab2 : optTimeShareStab3;
            long long fDrop = 1000 + (long long)tsDropCp * optTimeShareDrop / 10; // rises only on score falls
            long long oLo = min((long long)optTimeShareOverallLo, (long long)optTimeShareOverallHi), oHi = max((long long)optTimeShareOverallLo, (long long)optTimeShareOverallHi);
            long long prod = max(oLo, min(oHi, fShare * fStable * fDrop / 1000000));
            tsSoftEff = min(tsHardBase, max(1LL, tsSoftBase * prod / 1000)); // hard bound never extended
        }
        if (optTimeShareTrace) {
            printf("info string r26 depth %d score %d best %s share %lld iterNodes %lld cumNodes %lld stable %d drop1 %d drop3 %d softEff %lld\n",
                   depth, s, moveStr(bestMove).c_str(), tsSharePm, tsIterNodes, nodes, tsStable, tsDrop1, tsDrop3, tsSoftEff);
            fflush(stdout);
        }
        // Section 7 legacy pair (score-drop extension once, capped by hardMs;
        // stable early stop): superseded when R26 master is on (spec §5 step 5);
        // unchanged baseline path when off. D3 gate as before.
        bool cpPair = havePrev && isNormalScore(s) && isNormalScore(prevScore);
        if (!optTimeShare && optTimeMgmt && cpPair && !extended && prevScore - s > 60 && ms < hardMs / 2 && softMs < hardMs) {
            softMs = min(hardMs, softMs + softMs / 2); extended = true;
        }
        stable = (cpPair && bestMove == prevBest && abs(s - prevScore) <= 20) ? stable + 1 : 1;
        bool isTimedSearch = (tsHardBase < (1LL << 30)) && (nodeLimit == 0);
        if (optTimeShare) {
            // spec §5 steps 3-5: winning mate exits (timed only) first, then hard, then softEff.
            if (isTimedSearch && s > MATE - MAXPLY && depth >= 6 && ms > 50) break;
            if (isTimedSearch && instantStageActive && optInstantMoves && s > MATE - MAXPLY && depth >= matePliesOf(s) + 1) break; // stage 7, UCI timed only
            if (ms > tsHardBase) break;
            if (ms > tsSoftEff) break;
        } else {
            if (ms > softMs) break;
            if (optTimeMgmt && cpPair && stable >= 3 && ms > softMs / 2) break;
            if (isTimedSearch && s > MATE - MAXPLY && depth >= 6 && ms > 50) break;
            if (isTimedSearch && instantStageActive && optInstantMoves && s > MATE - MAXPLY && depth >= matePliesOf(s) + 1) break; // stage 7, UCI timed only
        }
        // IterGuard (ST-1): predicted next-iteration finish vs effective soft.
        // effSoft composes with R26 (tsSoftEff) / TimeMgmt-extended softMs.
        // Clock mode only: soft<hard excludes movetime/depth/nodes/infinite/bench.
        {
            long long effSoft = optTimeShare ? tsSoftEff : softMs;
            long long hardEff = optTimeShare ? tsHardBase : hardMs;
            long long curDur = max(0LL, ms - igPrevMs);
            if (optIterGuard && depth >= 4 && ms > 10 && effSoft < hardEff && effSoft < (1LL << 30)) {
                long long growth100 = 250;
                if (igLastNodes > 0 && tsIterNodes > 0) growth100 = max(150LL, min(400LL, tsIterNodes * 100 / igLastNodes));
                long long predNext = max(curDur, igPrevDur) * growth100 / 100;
                if (ms > effSoft * 2 / 3 && ms + predNext > effSoft) break;
            }
            igPrevMs = ms; igLastNodes = tsIterNodes; igPrevDur = curDur;
        }
        // step 6: shift score ring + legacy prev state for the next iteration.
        tsScore3 = tsScore2; tsHave3 = tsHave2; tsScore2 = tsScore1; tsHave2 = tsHave1; tsScore1 = s; tsHave1 = true; tsCompleted++;
        prevScore = s; prevBest = bestMove; havePrev = true;
    }
    if (workerGuard.active) {
        workerPool.waitDone();
        workerGuard.active = false;
    }
    mainTD.reportedNodes.store(mainTD.nodes, memory_order_relaxed);
    thinkScore = score;
    // Phase 3 stage 6: capture winning-mate state for the NEXT timed go. Uses
    // the completed-iteration snapshot, never a stopped partial iteration.
    if (haveCompleted && completedScore > MATE - MAXPLY && completedPVLen > 0) {
        lastMateValid = true; lastMateRootPos = root; lastMateRootKey = root.key;
        lastMateScore = completedScore; lastMatePVLen = completedPVLen;
        for (int i = 0; i < completedPVLen; i++) lastMatePV[i] = completedPV[i];
    }
    return bestMove;
}
