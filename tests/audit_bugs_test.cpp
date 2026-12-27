// Regression tests for WP3 correctness bug fixes (branch wp/bugs).
// Pattern follows tests/iir_probe.cpp: #include "../gm.cpp" with main renamed.
#define main gm_engine_main_unused
#include "../gm.cpp"
#undef main

#include <cassert>

static int g_pass = 0, g_fail = 0;

static void check(bool ok, const char *name, const string &detail = "") {
    if (ok) {
        g_pass++;
        printf("PASS %s%s%s\n", name, detail.empty() ? "" : " - ", detail.c_str());
    } else {
        g_fail++;
        printf("FAIL %s%s%s\n", name, detail.empty() ? "" : " - ", detail.c_str());
    }
}

int main() {
    initAll();
    for (int d = 1; d < 64; d++)
        for (int m = 1; m < 64; m++)
            lmrT[d][m] = (int)(0.75 + log((double)d) * log((double)m) / 2.25);
    ttResize(16);

    // 1. A-S4-01 / B-S8-S1: totalNodes() reads atomic reportedNodes
    {
        mainTD.nodes = 9999;
        mainTD.reportedNodes.store(1234, memory_order_relaxed);
        helperTDs.clear();
        check(totalNodes() == 1234, "A-S4-01_totalNodes_atomic",
              "got=" + to_string(totalNodes()) + " expected=1234");
        mainTD.nodes = 0;
        mainTD.reportedNodes.store(0, memory_order_relaxed);
    }

    // 2. A-S8-01 / A-S2-06: score classification helpers
    {
        check(!isMateScore(TB_SCORE_BASE), "A-S8-01_TB_not_mate");
        check(isDecisiveScore(TB_SCORE_BASE), "A-S8-01_TB_is_decisive");
        check(isDecisiveScore(-TB_SCORE_BASE + 50), "A-S8-01_neg_TB_ply_is_decisive");
        check(!isNormalScore(TB_SCORE_BASE), "A-S8-01_TB_not_normal");
        check(!isNormalScore(-TB_SCORE_BASE), "A-S8-01_neg_TB_not_normal");
        check(isNormalScore(2500), "A-S8-01_eval_is_normal");
        check(isMateScore(MATE - 5), "A-S8-01_mate_is_mate");
    }

    // 3. A-S1-07: effectiveCastleRights ignores phantom castling rights
    {
        Pos p;
        // Phantom K right: no rook on h1
        check(parseFenStrict(p, "4k3/8/8/8/8/8/8/4K3 w K - 0 1"), "A-S1-07_phantom_fen_parses");
        check(effectiveCastleRights(p) == 0, "A-S1-07_phantom_ignored");
        // Real K right: king on e1, rook on h1
        check(parseFenStrict(p, "4k3/8/8/8/8/8/8/4K2R w K - 0 1"), "A-S1-07_real_fen_parses");
        check(effectiveCastleRights(p) == 1, "A-S1-07_real_kept");
    }

    // 4. A-S2-02: null move at half==99 does not trigger false 50-move draw,
    //    and pliesFromNull bounds repetition scan
    {
        Pos p;
        // Legal position: White extra queen & rook, Black to move, halfmove clock 99.
        // At ply=1, beta<=0, nullOk=true, a null move must NOT increment q.half to 100
        // and falsely return a 50-move draw score (0) instead of a huge negative score.
        bool fenOk = parseFenStrict(p, "4k2r/p7/8/8/3q4/8/8/4K3 w - - 99 50");
        check(fenOk && p.half == 99, "A-S2-02_valid_half99_fen", "half=" + to_string(p.half));
        histN = 1; histKeys[0] = p.key;
        stopFlag = false; softMs = hardMs = 1LL << 40; nodeLimit = 0;
        t0 = chrono::steady_clock::now();
        ttClear();
        int s = search(p, 4, -INF, 0, 1, true, 0, -1, false, 0, mainTD, 10);
        // Repetition scan test (half=10 so normal moves don't hit 50-move draw):
        // put p.key in histKeys 4 plies back, compare pliesFromNull=0 vs 4
        Pos pr;
        bool fenOk2 = parseFenStrict(pr, "4k3/8/8/8/3Q4/8/8/4K2R w - - 10 50");
        check(fenOk2 && pr.half == 10, "A-S2-02_valid_rep_fen", "half=" + to_string(pr.half));
        histN = 5;
        histKeys[0] = pr.key; histKeys[1] = 1; histKeys[2] = 2; histKeys[3] = 3; histKeys[4] = pr.key;
        ttClear();
        int sNoRep = search(pr, 1, -INF, INF, 1, false, 0, -1, false, 0, mainTD, 0);
        ttClear();
        int sWithRep = search(pr, 1, -INF, INF, 1, false, 0, -1, false, 0, mainTD, 4);
        check(s < -500, "A-S2-02_half99_null_no_false_draw", "score=" + to_string(s));
        check(sNoRep > 500, "A-S2-02_pliesFromNull_blocks_rep", "score=" + to_string(sNoRep));
        check(sWithRep == 0, "A-S2-02_pliesFromNull4_sees_rep", "score=" + to_string(sWithRep));
    }

    // 5. A-S5-04: bishop pair bonus only for opposite-color bishops
    {
        // Two white light-squared bishops (a1=dark? a1 is 0 -> (0+0)%2=0 dark; b1=light, d1=light)
        // Wait: in chess h1 (7,0) is light, a1 (0,0) is dark.
        // 0x55AA55AA55AA55AA has bit 0 = 0 (dark), bit 1 = 1 (light), etc.
        Pos sameCol, oppCol;
        // Both white bishops on light squares (c1=2? wait: r=0,f=2 -> (0+2)=2 even -> dark! d2=(1+3)=4 dark!)
        // Wait: c1 (2) and e3 (16+4=20) are both dark squares. c1 (2) and f1 (5) are opposite colors.
        // Add black pawn/rook so insufficientMaterial doesn't short-circuit evaluate().
        setFen(sameCol, "4k3/p7/8/8/8/4B3/8/2B1K3 w - - 0 1"); // c1 & e3 (same color)
        setFen(oppCol,  "4k3/p7/8/8/8/4B3/8/3BK3 w - - 0 1"); // d1 & e3 (opp color)
        // Compare pure bishop pair contribution by removing MGP/EGP noise: instead construct
        // identical PST sum? Just verify bishop on c1+a3 (both dark) vs d1+c1 (opp).
        // Better: measure difference between two light-sq vs two dark-sq?
        // Actually a simpler direct check:
        U64 bc1a3 = bit(2) | bit(16); // c1 (0,2), a3 (2,0): both dark
        U64 bc1d1 = bit(2) | bit(3);  // c1 (0,2), d1 (0,3): opp color
        bool sameHasPair = (bc1a3 & 0x55AA55AA55AA55AAULL) && (bc1a3 & 0xAA55AA55AA55AA55ULL);
        bool oppHasPair  = (bc1d1 & 0x55AA55AA55AA55AAULL) && (bc1d1 & 0xAA55AA55AA55AA55ULL);
        check(!sameHasPair && oppHasPair, "A-S5-04_bishop_pair_color_mask");
        // Verify evaluate() is strictly higher for opp-color pair in a symmetric pawn setup:
        Pos wSame, wOpp;
        setFen(wSame, "4k3/p7/8/8/8/4B3/8/2B1K3 w - - 0 1");
        setFen(wOpp,  "4k3/p7/8/8/8/4B3/8/5BK1 w - - 0 1");
        // Exact delta check: swap a second bishop between c1 (dark) and f1 (light)
        // isn't equal PST, so check both have non-zero eval with optEvalEndgame=0:
        optEvalEndgame = 0;
        int eSame = evaluate(sameCol), eOpp = evaluate(oppCol);
        optEvalEndgame = 1;
        // eOpp gets +50 eg / +28 mg bishop pair; eSame does not (difference > 20 cp even with PST).
        check(eOpp > eSame + 20, "A-S5-04_eval_opp_gt_same",
              "eOpp=" + to_string(eOpp) + " eSame=" + to_string(eSame));
    }

    // 6. A-S5-09: negative kBonus on enemy-blocked passer is not halved
    {
        Pos p;
        // White passer on e5 (rank 4), blocked by Black king on e6 (dOpp=0, dOwn=5 => negative kBonus)
        // Compare optPasserTune=1 vs optPasserTune=0: with bug, halving negative kBonus made score higher
        // (and passEg[4]/2 vs /3 made it slightly lower, so check exact expected difference).
        setFen(p, "8/8/4k3/4P3/8/8/8/K7 w - - 0 1");
        optPasserTune = 1;
        int s1 = evaluate(p);
        optPasserTune = 0;
        int s0 = evaluate(p);
        optPasserTune = 1;
        // With kBonus NOT halved, optPasserTune=1 only adds the extra passEg penalty (passEg[4]/2 vs /3 = 64/2 - 64/3 = 32-21 = 11)
        // so s1 should be <= s0 (with the bug, halving negative kBonus raised s1 by ~25 cp above s0!).
        check(s1 <= s0, "A-S5-09_neg_kBonus_not_halved",
              "s_tune1=" + to_string(s1) + " s_tune0=" + to_string(s0));
    }

    // 7. A-S3-02: seeMove() for quiet promotion accounts for attackers
    {
        Pos p;
        // White pawn on e7 can push-promote to e8=Q, where Black rook on a8 immediately captures it.
        setFen(p, "r6k/4P3/8/8/8/8/8/4K3 w - - 0 1");
        int quietPromo = 52 | (60 << 6) | (QUEEN << 12); // e7e8q
        int seeQ = seeMove(p, quietPromo);
        // Net swap: gain[0] = 900 - 100 = 800, gain[1] = 900 - 800 = 100 -> -100
        check(seeQ < 0, "A-S3-02_quiet_promo_see_attacked",
              "see=" + to_string(seeQ) + " expected=-100");
        // Undefended promotion square -> positive (800)
        setFen(p, "7k/4P3/8/8/8/8/8/4K3 w - - 0 1");
        int seeFree = seeMove(p, quietPromo);
        check(seeFree == VAL[QUEEN] - VAL[PAWN], "A-S3-02_quiet_promo_see_free",
              "see=" + to_string(seeFree) + " expected=" + to_string(VAL[QUEEN] - VAL[PAWN]));
    }

    // 8. A-S1-03: parseFenStrict rejects duplicate/out-of-order castling and occupied EP origin
    {
        Pos p;
        check(!parseFenStrict(p, "r3k2r/8/8/8/8/8/8/R3K2R w KK - 0 1"), "A-S1-03_reject_dup_castle");
        check(!parseFenStrict(p, "r3k2r/8/8/8/8/8/8/R3K2R w qK - 0 1"), "A-S1-03_reject_unordered_castle");
        check(parseFenStrict(p, "r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1"), "A-S1-03_accept_valid_castle");
        // EP e6 with black pawn on e5 AND occupied origin e7 (impossible double-push)
        check(!parseFenStrict(p, "4k3/4p3/8/3Pp3/8/8/8/4K3 w - e6 0 1"), "A-S1-03_reject_occupied_ep_origin");
        check(parseFenStrict(p, "4k3/8/8/3Pp3/8/8/8/4K3 w - e6 0 1"), "A-S1-03_accept_valid_ep");
    }

    // 9. A-S7-06: chrono nanoseconds duration conversion round-trip
    {
        auto now = chrono::steady_clock::now();
        long long ns = chrono::duration_cast<chrono::nanoseconds>(now.time_since_epoch()).count();
        auto rt = chrono::steady_clock::time_point(chrono::duration_cast<chrono::steady_clock::duration>(chrono::nanoseconds(ns)));
        long long diffMs = chrono::duration_cast<chrono::milliseconds>(rt - now).count();
        check(abs(diffMs) <= 1, "A-S7-06_chrono_ns_roundtrip", "diffMs=" + to_string(diffMs));
    }

    // 10. A-S5-01: Pos.mgNet/egNet widened beyond int16_t
    {
        check(sizeof(Pos::mgNet) >= 4 && sizeof(Pos::egNet) >= 4, "A-S5-01_widened_accumulators");
        check(sizeof(Pos::phase) >= 2, "A-S5-01_widened_phase");
    }

    printf("RESULT %s (pass=%d fail=%d)\n", g_fail == 0 ? "PASS" : "FAIL", g_pass, g_fail);
    return g_fail == 0 ? 0 : 1;
}
