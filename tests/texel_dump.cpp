// Phase-4 Texel dump (white-box). NOT part of the engine; reads labelled
// positions and emits, per position, the finest decomposition of evaluate()
// obtainable WITHOUT editing src/eval.h.
//
// Method: #include "../gm.cpp" with main renamed (same pattern as
// tests/zobrist_test.cpp), so this TU sees evaluate(), mgT/egT, MGV/EGV/
// MGP/EGP and every bitboard table evaluate() uses. The decomposition below
// REPLICATES evaluate()'s arithmetic term-by-term (weights copied from
// src/eval.h evaluate(); mob/pass/out/thr/conn tables are function-local
// there, hence copied here -- keep in sync manually, reconstruction check
// below fails loudly if they drift). It then verifies, per position, that
//   reconstructed_eval_stm == evaluate(p)
// and exits nonzero if any position mismatches. No engine file is touched.
//
// INPUT (TSV, one position per line; '#' comments and blank lines ignored):
//   preferred:  game_id \t result_wdl \t fen
//               result_wdl in {-1,0,1} from White's perspective
//               (1 = White won, 0 = draw, -1 = Black won; the PGN tokens
//                "1-0"/"0-1"/"1/2-1/2" are also accepted and normalised)
//   fallback:   fen \t result_wdl      (game_id := "line<N>", a singleton
//               game -- Texel BY-GAME splitting then cannot group it, so
//               prefer the 3-column form; scripts/texel_gen.py emits it)
// FEN is the last field and may contain spaces. Invalid FENs (parseFenStrict
// fails) are SKIPPED with a stderr warning -- note setFen() alone would
// silently degrade them to startpos (F7 decision), which must not happen here.
//
// OUTPUT (JSONL, one object per position):
//   game_id, result_wdl, fen, side ("w"/"b"),
//   eval_stm            evaluate(p) verbatim (side-to-move, incl. Tempo)
//   eval_white          white-perspective score, Tempo removed, all
//                       endgame adjustments applied (integer-exact replica)
//   score_white_raw     tapered mg/eg score before endgame adjustments
//   phase               ph in [0,24] as in evaluate()
//   dead_material       1 iff evaluate()'s early return-0 gate triggered
//   bishop_factor, kpk_factor, eg_factor (=bishop*kpk, each 1.0/0.6/0.3/0.0)
//   threat_scale        optThreatScale at dump time (default 100)
//   mg_diff, eg_diff    white-black tapered totals BEFORE endgame adjustments
//                       (= pst+material+all positional terms below)
//   pst_mg, pst_eg      sum of mgT/egT (material value + PSQT), white-black
//   mat_mg, mat_eg      sum of MGV/EGV part of the above, white-black
//   pstpos_mg, pstpos_eg  PSQT-only part (MGP/EGP sums), white-black
//   features            {name: signed count, white minus black} for every
//                       positional term (nonzero entries only; missing = 0):
//                         mobility_{N,B,R,Q}_excess   sum(cnt-mobBase[pt])
//                         threat_{N,B,R,Q}            pieces attacked by a pawn
//                         outpost_r{3,4,5,6}          knight outposts by relRank
//                         rook_open, rook_semi        open/semi-open rook files
//                         rook7_base, rook7_enemy_pawns  rook-on-7th terms
//                         passed_r{1..6}              passed pawns by relRank
//                         connected_r{1..6}           connected pawns by relRank
//                         doubled, isolated           pawn-structure counts
//                         king_shelter                sum popcnt(kingAtt & ownP)
//                         bishop_pair                 1 per side iff >=2 bishops
//   pst_sparse_mg/eg    {"<pt>_<canonicalSq>": signed MGP/EGP sum} per
//                       piece-square (canonical = White-view table index:
//                       white piece at sq -> sq^56, black piece at sq -> sq;
//                       sign = + for White, - for Black). For a future
//                       full-PSQT tuner; trainer's default aggregate mode
//                       uses pstpos_mg/pstpos_eg instead (sums of these).
//
// TUNABLE FROM THIS DUMP (trainer defaults, scripts/texel_train.py):
//   every named feature above has a current (mg,eg) weight pair in eval.h
//   (mobility tables, threat tables x ThreatScale, outpost/connected/
//   passed tables, rook-file 25/10 & 10/5, rook7 20+8c / 12+6c, doubled
//   -6/-12, isolated -10/-14, king shelter 8/0, bishop pair 28/50).
// NOT tunable from this dump without engine edits:
//   - individual PSQT entries in aggregate mode (pstpos_* is one sum;
//     pst_sparse_* enables a per-square mode, init weight 1.0/scale)
//   - material values separately from PSQT in aggregate mode (mat_* sums
//     are locked at weight 1.0 by default; they ARE separate features in
//     the trainer if --tune-material is given)
//   - phInc taper weights, mobBase offsets (inside the excess counts),
//     the dead-material gate and the bishop/KPK endgame factors (dumped
//     as multipliers, applied by the trainer, not fitted)
//   - Tempo (eval_white/eval_stm differ by exactly it; Texel targets are
//     white-perspective outcomes so tempo is a side-to-move offset, not
//     a white-perspective weight)
//
// Usage: texel_dump [input.tsv|-] [output.jsonl|-]   (defaults: stdin->stdout)
#define main gm_engine_main_unused
#include "../gm.cpp"
#undef main

#include <fstream>
#include <map>

static string jsonEscape(const string &s) {
    string o;
    for (char ch : s) {
        if (ch == '"' || ch == '\\') { o += '\\'; o += ch; }
        else if ((unsigned char)ch < 0x20) { char buf[8]; snprintf(buf, sizeof buf, "\\u%04x", ch); o += buf; }
        else o += ch;
    }
    return o;
}

struct Decomp {
    int eval_stm = 0, eval_white = 0, score_white_raw = 0, phase = 0;
    int dead_material = 0;
    double bishop_factor = 1.0, kpk_factor = 1.0;
    int mg_diff = 0, eg_diff = 0;
    int pst_mg = 0, pst_eg = 0, mat_mg = 0, mat_eg = 0, pstpos_mg = 0, pstpos_eg = 0;
    map<string, int> features, pst_sparse_mg, pst_sparse_eg;
};

// Replica of evaluate() (src/eval.h) with per-term accounting. Weight tables
// below are copied verbatim from evaluate()'s locals; the caller checks the
// reconstruction against evaluate(p) itself.
static Decomp decompose(const Pos &p) {
    Decomp d;
    static const int phInc[6] = {0, 1, 1, 2, 4, 0};
    static const int mobBase[6] = {0, 4, 6, 7, 13, 0}, mobMg[6] = {0, 4, 5, 2, 1, 0}, mobEg[6] = {0, 4, 5, 4, 2, 0};
    static const int passMg[8] = {0, 2, 5, 12, 30, 60, 100, 0}, passEg[8] = {0, 8, 16, 32, 64, 110, 170, 0};
#if GM_EVAL2
    static const int outMg[8] = {0, 0, 0, 12, 22, 32, 42, 0}, outEg[8] = {0, 0, 0, 6, 11, 16, 21, 0};
    static const int thrMg[6] = {0, 14, 14, 22, 35, 0}, thrEg[6] = {0, 12, 12, 18, 28, 0};
    static const int connMg[8] = {0, 0, 2, 4, 7, 11, 15, 0}, connEg[8] = {0, 0, 2, 5, 9, 13, 17, 0};
#endif
    auto addF = [&](const string &name, int signedCount) {
        if (signedCount) d.features[name] += signedCount;
    };
    const char *ptName[6] = {"P", "N", "B", "R", "Q", "K"};

    U64 pawnsAll = p.bb[PAWN] | p.bb[6 + PAWN];
    U64 heavy = p.bb[ROOK] | p.bb[6 + ROOK] | p.bb[QUEEN] | p.bb[6 + QUEEN];
    bool dead = (!pawnsAll && !heavy &&
                 popcnt(p.bb[KNIGHT] | p.bb[BISHOP] | p.bb[6 + KNIGHT] | p.bb[6 + BISHOP]) <= 1);
    d.dead_material = dead ? 1 : 0;

    int mg[2] = {0, 0}, eg[2] = {0, 0}, ph = 0;
    U64 wp = p.bb[PAWN], bp = p.bb[6 + PAWN];
    U64 wpAtt = ((wp & ~FILE_A) << 7) | ((wp & ~FILE_H) << 9);
    U64 bpAtt = ((bp & ~FILE_A) >> 9) | ((bp & ~FILE_H) >> 7);
    U64 enemyPawnAtt[2] = {bpAtt, wpAtt};
    for (int c = 0; c < 2; c++) {
        int sgn = (c == WHITE) ? 1 : -1;
        U64 ownP = p.bb[c * 6 + PAWN], oppP = p.bb[(c ^ 1) * 6 + PAWN];
        for (int pt = 0; pt < 6; pt++) {
            U64 b = p.bb[c * 6 + pt];
            while (b) {
                int sq = poplsb(b), f = sq & 7;
                mg[c] += mgT[c][pt][sq]; eg[c] += egT[c][pt][sq]; ph += phInc[pt];
                d.pst_mg += sgn * mgT[c][pt][sq]; d.pst_eg += sgn * egT[c][pt][sq];
                d.mat_mg += sgn * MGV[pt]; d.mat_eg += sgn * EGV[pt];
                int canon = (c == WHITE) ? (sq ^ 56) : sq;
                string key = string(ptName[pt]) + "_" + to_string(canon);
                d.pst_sparse_mg[key] += sgn * MGP[pt][canon];
                d.pst_sparse_eg[key] += sgn * EGP[pt][canon];
                d.pstpos_mg += sgn * MGP[pt][canon]; d.pstpos_eg += sgn * EGP[pt][canon];

                if (pt >= KNIGHT && pt <= QUEEN) {
                    int cnt = popcnt(attacksOf(pt, sq, p.all) & ~p.occ[c] & ~enemyPawnAtt[c]);
                    mg[c] += (cnt - mobBase[pt]) * mobMg[pt]; eg[c] += (cnt - mobBase[pt]) * mobEg[pt];
                    addF(string("mobility_") + ptName[pt] + "_excess", sgn * (cnt - mobBase[pt]));
#if GM_EVAL2
                    if (enemyPawnAtt[c] & bit(sq)) {
                        mg[c] -= thrMg[pt] * optThreatScale / 100; eg[c] -= thrEg[pt] * optThreatScale / 100;
                        addF(string("threat_") + ptName[pt], sgn * 1);
                    }
                    if (pt == KNIGHT) {
                        int relRank = c == WHITE ? (sq >> 3) : 7 - (sq >> 3);
                        if (relRank >= 3 && !(enemyPawnAtt[c] & bit(sq)) && (pawnAtt[c ^ 1][sq] & ownP)) {
                            mg[c] += outMg[relRank]; eg[c] += outEg[relRank];
                            addF("outpost_r" + to_string(relRank), sgn);
                        }
                    }
#endif
                    if (pt == ROOK) {
                        if (!(fileMask[f] & ownP)) {
                            if (!(fileMask[f] & oppP)) { mg[c] += 25; eg[c] += 10; addF("rook_open", sgn); }
                            else { mg[c] += 10; eg[c] += 5; addF("rook_semi", sgn); }
                        }
#if GM_EVAL2
                        {
                            int relRank = c == WHITE ? (sq >> 3) : 7 - (sq >> 3);
                            if (relRank == 6) {
                                int cnt7 = 0; U64 ep7 = oppP;
                                while (ep7) { int s7 = poplsb(ep7); if ((s7 >> 3) == (sq >> 3)) cnt7++; }
                                mg[c] += 20 + 8 * cnt7; eg[c] += 12 + 6 * cnt7;
                                addF("rook7_base", sgn); addF("rook7_enemy_pawns", sgn * cnt7);
                            }
                        }
#endif
                    }
                } else if (pt == PAWN) {
                    int rank = c == WHITE ? (sq >> 3) : 7 - (sq >> 3);
                    if (!(passedMask[c][sq] & oppP) && !(fileMask[f] & ownP & passedMask[c][sq])) {
                        mg[c] += passMg[rank]; eg[c] += passEg[rank];
                        addF("passed_r" + to_string(rank), sgn);
                    }
#if GM_EVAL2
                    {
                        int relRank = c == WHITE ? (sq >> 3) : 7 - (sq >> 3);
                        bool conn = false;
                        if (relRank >= 1) {
                            if (c == WHITE) conn = ((f > 0 && (ownP & bit(sq - 9))) || (f < 7 && (ownP & bit(sq - 7))));
                            else conn = ((f > 0 && (ownP & bit(sq + 7))) || (f < 7 && (ownP & bit(sq + 9))));
                        }
                        if (conn) { mg[c] += connMg[relRank]; eg[c] += connEg[relRank]; addF("connected_r" + to_string(relRank), sgn); }
                    }
#endif
                    if (popcnt(fileMask[f] & ownP) > 1) { mg[c] -= 6; eg[c] -= 12; addF("doubled", sgn); }
                    if (!(adjFiles[f] & ownP)) { mg[c] -= 10; eg[c] -= 14; addF("isolated", sgn); }
                } else if (pt == KING) {
                    int sh = popcnt(kingAtt[sq] & ownP);
                    mg[c] += 8 * sh;
                    addF("king_shelter", sgn * sh);
                }
            }
        }
        if (popcnt(p.bb[c * 6 + BISHOP]) >= 2) { mg[c] += 28; eg[c] += 50; addF("bishop_pair", sgn); }
    }
    if (ph > 24) ph = 24;
    d.phase = ph;
    d.mg_diff = mg[0] - mg[1]; d.eg_diff = eg[0] - eg[1];
    int score = (d.mg_diff * ph + d.eg_diff * (24 - ph)) / 24;
    d.score_white_raw = score;
#if GM_EVAL2
    if (popcnt(p.all) <= 20) {
        if (popcnt(p.bb[KNIGHT] | p.bb[6 + KNIGHT] | p.bb[ROOK] | p.bb[6 + ROOK] | p.bb[QUEEN] | p.bb[6 + QUEEN]) == 0
            && popcnt(p.bb[BISHOP]) == 1 && popcnt(p.bb[6 + BISHOP]) == 1) {
            int wbs = lsb(p.bb[BISHOP]), bbs = lsb(p.bb[6 + BISHOP]);
            bool sameCol = (((wbs >> 3) + (wbs & 7)) & 1) == (((bbs >> 3) + (bbs & 7)) & 1);
            if (!pawnsAll && sameCol) { score = 0; d.bishop_factor = 0.0; }
            else if (!sameCol && popcnt(wp) == popcnt(bp)) { score = score * 3 / 5; d.bishop_factor = 0.6; }
        }
        if (popcnt(p.all) == 3 && popcnt(pawnsAll) == 1 && popcnt(p.bb[KING]) == 1 && popcnt(p.bb[6 + KING]) == 1) {
            if (popcnt(wp) == 1 && popcnt(bp) == 0) {
                int ps = lsb(wp), f = ps & 7, bk = kingSq(p, BLACK);
                bool corner = (f == 0 || f == 7) && bk == (56 + f);
                bool inFront = (bk >> 3) > (ps >> 3) && (ps >> 3) <= 4 && (abs((bk & 7) - f) <= 1);
                if (corner) { score = 0; d.kpk_factor = 0.0; }
                else if (inFront) { score = score * 3 / 10; d.kpk_factor = 0.3; }
            } else if (popcnt(bp) == 1 && popcnt(wp) == 0) {
                int ps = lsb(bp), f = ps & 7, wk = kingSq(p, WHITE);
                bool corner = (f == 0 || f == 7) && wk == f;
                bool inFront = (wk >> 3) < (ps >> 3) && (7 - (ps >> 3)) <= 4 && (abs((wk & 7) - f) <= 1);
                if (corner) { score = 0; d.kpk_factor = 0.0; }
                else if (inFront) { score = score * 3 / 10; d.kpk_factor = 0.3; }
            }
        }
    }
#endif
    if (dead) score = 0;
    d.eval_white = score;
    d.eval_stm = (p.side == WHITE ? score : -score) + optTempo;
    return d;
}

static bool parseResult(const string &t, int &out) {
    if (t == "1" || t == "1-0") { out = 1; return true; }
    if (t == "-1" || t == "0-1") { out = -1; return true; }
    if (t == "0" || t == "1/2-1/2" || t == "0.5" || t == "draw") { out = 0; return true; }
    return false;
}

static vector<string> splitTab(const string &line) {
    vector<string> parts; string cur;
    for (char ch : line) { if (ch == '\t') { parts.push_back(cur); cur.clear(); } else cur += ch; }
    parts.push_back(cur);
    return parts;
}

static void emitIntMap(ostream &os, const map<string, int> &m) {
    os << "{";
    bool first = true;
    for (auto &kv : m) {
        if (!kv.second) continue;
        if (!first) os << ",";
        first = false;
        os << '"' << jsonEscape(kv.first) << "\":" << kv.second;
    }
    os << "}";
}

int main(int argc, char **argv) {
    if (argc > 3) { fprintf(stderr, "usage: texel_dump [input.tsv|-] [output.jsonl|-]\n"); return 2; }
    initAll();
    ios::sync_with_stdio(false);
    istream *inPtr = &cin; ostream *outPtr = &cout;
    ifstream fin; ofstream fout;
    if (argc > 1 && string(argv[1]) != "-") { fin.open(argv[1]); if (!fin) { fprintf(stderr, "cannot open input %s\n", argv[1]); return 2; } inPtr = &fin; }
    if (argc > 2 && string(argv[2]) != "-") { fout.open(argv[2]); if (!fout) { fprintf(stderr, "cannot open output %s\n", argv[2]); return 2; } outPtr = &fout; }
    istream &in = *inPtr; ostream &out = *outPtr;

    long long nIn = 0, nOut = 0, nSkip = 0, nMismatch = 0, lineNo = 0;
    string line;
    while (getline(in, line)) {
        lineNo++;
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (line.empty() || line[0] == '#') continue;
        nIn++;
        vector<string> parts = splitTab(line);
        string gameId, resultTok, fen;
        if (parts.size() >= 3) {
            gameId = parts[0]; resultTok = parts[1];
            fen = parts[2];
            for (size_t i = 3; i < parts.size(); i++) { fen += "\t"; fen += parts[i]; }
        } else if (parts.size() == 2) {
            fen = parts[0]; resultTok = parts[1];
            gameId = "line" + to_string(lineNo);
        } else {
            fprintf(stderr, "line %lld: expected TSV (fen<tab>result or game<tab>result<tab>fen), skipping\n", lineNo);
            nSkip++; continue;
        }
        int result = 0;
        if (!parseResult(resultTok, result)) {
            fprintf(stderr, "line %lld: bad result '%s' (want -1|0|1), skipping\n", lineNo, resultTok.c_str());
            nSkip++; continue;
        }
        Pos q;
        if (!parseFenStrict(q, fen)) {
            fprintf(stderr, "line %lld: invalid FEN (skipping; setFen would degrade to startpos): %s\n", lineNo, fen.c_str());
            nSkip++; continue;
        }
        Decomp d = decompose(q);
        int ev = evaluate(q);
        if (ev != d.eval_stm) {
            nMismatch++;
            fprintf(stderr, "line %lld RECONSTRUCTION MISMATCH fen=%s evaluate=%d reconstructed=%d mg_diff=%d eg_diff=%d\n",
                    lineNo, fen.c_str(), ev, d.eval_stm, d.mg_diff, d.eg_diff);
        }
        out << "{\"game_id\":\"" << jsonEscape(gameId) << "\""
            << ",\"result_wdl\":" << result
            << ",\"fen\":\"" << jsonEscape(fen) << "\""
            << ",\"side\":\"" << (q.side == WHITE ? "w" : "b") << "\""
            << ",\"eval_stm\":" << d.eval_stm
            << ",\"eval_white\":" << d.eval_white
            << ",\"score_white_raw\":" << d.score_white_raw
            << ",\"phase\":" << d.phase
            << ",\"dead_material\":" << d.dead_material
            << ",\"bishop_factor\":" << d.bishop_factor
            << ",\"kpk_factor\":" << d.kpk_factor
            << ",\"eg_factor\":" << (d.bishop_factor * d.kpk_factor)
            << ",\"threat_scale\":" << optThreatScale
            << ",\"tempo\":" << optTempo
            << ",\"mg_diff\":" << d.mg_diff
            << ",\"eg_diff\":" << d.eg_diff
            << ",\"pst_mg\":" << d.pst_mg
            << ",\"pst_eg\":" << d.pst_eg
            << ",\"mat_mg\":" << d.mat_mg
            << ",\"mat_eg\":" << d.mat_eg
            << ",\"pstpos_mg\":" << d.pstpos_mg
            << ",\"pstpos_eg\":" << d.pstpos_eg
            << ",\"features\":";
        emitIntMap(out, d.features);
        out << ",\"pst_sparse_mg\":";
        emitIntMap(out, d.pst_sparse_mg);
        out << ",\"pst_sparse_eg\":";
        emitIntMap(out, d.pst_sparse_eg);
        out << "}\n";
        nOut++;
    }
    fprintf(stderr, "texel_dump: in=%lld out=%lld skipped=%lld reconstruction_mismatches=%lld (GM_EVAL2=%d GM_SEE-irrelevant)\n",
            nIn, nOut, nSkip, nMismatch, GM_EVAL2);
    return nMismatch ? 3 : 0;
}
