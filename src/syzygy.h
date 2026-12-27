#pragma once
// Unity-build header (Section 8): included exactly once, in order, by the root
// gm.cpp translation unit, AFTER position.h (needs Pos) and BEFORE search.h
// (search() calls the WDL probe; think()/search() read the root-move filter).
// Syzygy tablebase integration over vendored Fathom (src/fathom/, MIT -- see
// src/fathom/LICENSE). Fathom is compiled as a SEPARATE C translation unit
// (tbprobe.c); this header declares only the minimal extern "C" surface used
// and converts Pos -> Fathom bitboards. Square mapping is identical in both:
// bit(sq) with a1=0 (Fathom tbchess.c square(r,f)=8*r+f, rank 0 = rank 1;
// engine parseFenStrict assigns sq=r*8+f with r=0 on rank 1) -- verified
// against Fathom's own FEN parser in src/apps/fathom.c (ep = square(c-'1', f)).
#include <filesystem>

// ---- Fathom minimal API (signatures from src/fathom/tbprobe.h) ----
extern "C" {
bool tb_init(const char *_path);
void tb_free(void);
extern unsigned TB_LARGEST;
unsigned tb_probe_wdl_impl(uint64_t _white, uint64_t _black, uint64_t _kings,
                           uint64_t _queens, uint64_t _rooks, uint64_t _bishops,
                           uint64_t _knights, uint64_t _pawns, unsigned _ep,
                           bool _turn);
unsigned tb_probe_root_impl(uint64_t _white, uint64_t _black, uint64_t _kings,
                            uint64_t _queens, uint64_t _rooks, uint64_t _bishops,
                            uint64_t _knights, uint64_t _pawns, unsigned _rule50,
                            unsigned _ep, bool _turn, unsigned *_results);
}
enum { TB_WDL_LOSS = 0, TB_WDL_BLESSED_LOSS = 1, TB_WDL_DRAW = 2,
       TB_WDL_CURSED_WIN = 3, TB_WDL_WIN = 4 };
static const unsigned TB_RESULT_FAILED_ = 0xFFFFFFFFu;
static inline int tbGetWdl(unsigned r) { return (int)(r & 0xFu); }
static inline int tbGetTo(unsigned r) { return (int)((r >> 4) & 0x3Fu); }
static inline int tbGetFrom(unsigned r) { return (int)((r >> 10) & 0x3Fu); }
static inline int tbGetPromotes(unsigned r) { return (int)((r >> 16) & 0x7u); }
static inline int tbGetDtz(unsigned r) { return (int)((r >> 20) & 0xFFFu); }

// ---- Runtime options (default OFF/empty: bench/perft/play behaviour-blind) ----
// SyzygyPath: string, default "". Set via UCI setoption (single token, no
// spaces -- the existing setoption parser takes one token after "value").
// Fathom path separator: ';' on Windows, ':' elsewhere (tbprobe.c SEP_CHAR).
// SyzygyProbeLimit: spin 0..7, default 5; 0 = all probing off.
// SyzygyProbeDepth: spin 0..6, default 1. IN-SEARCH semantics (B01):
// probe in search() at remaining depth >= this value (and ply>0, half==0,
// effective castle==0); 0 disables in-search probing (root DTZ still active).
// Default 1 probes all non-qsearch nodes on capture/pawn-push transitions.
// Syzygy50MoveRule: spin 0..1, default 1. 1 = respect the 50-move rule
// (cursed wins / blessed losses are NOT instant-played at root; in search
// they score 0). 0 = pure DTZ/WDL (ignore the 50-move clock).
static string optSyzygyPath = "";
static int optSyzygyProbeLimit = 5;
static int optSyzygyProbeDepth = 1;
static int optSyzygy50MoveRule = 1;
static bool tbEnabled = false; // true only after tb_init with files found
static atomic<long long> tbProbeCount{0}, tbHitCount{0}; // diagnostics only

// TB score scale: TB_SCORE_BASE sits far above any eval (material+PST evals
// are O(1000s); king VAL 20000 is never scored) and clearly BELOW the mate
// reporting threshold MATE-MAXPLY = 31000-128 = 30872, so UCI prints cp, not
// a fake mate, and TT int16 storage (+-32767) is never approached. In search(),
// TB WDL hits are ply-adjusted (win: +BASE-ply, loss: -BASE+ply) and returned
// directly without poisoning the shared TT with halfmove-blind entries.
static const int TB_SCORE_BASE = 30000;
static inline bool isMateScore(int s) { return abs(s) > MATE - MAXPLY; }
static inline bool isDecisiveScore(int s) { return abs(s) >= TB_SCORE_BASE - MAXPLY; }
static inline bool isNormalScore(int s) { return abs(s) < TB_SCORE_BASE - MAXPLY; }

// Root-move filter for DRAW (and rule50-cursed/blessed) roots: written by the
// UCI `go` handler before the search thread spawns, read by search() at ply 0
// only, cleared by the search thread after think() returns. Empty (n=0) in
// bench/perft/play and whenever TB is off -- search() behaviour identical.
// `go searchmoves` (uci.h) installs the SAME filter (intersected with any TB
// filter; see installRootFilter in uci.h), sized to MAXGENMOVES (was 256) so
// a searchmoves list over a monster position cannot overflow it -- TB writes
// stay <=193 by Fathom's cap.
static int rootFilterMoves[MAXGENMOVES];
static int rootFilterN = 0;
static inline bool moveInSet(int m, const int *set, int n) { for (int i = 0; i < n; i++) if (set[i] == m) return true; return false; }

struct TbArgs {
    U64 white, black, kings, queens, rooks, bishops, knights, pawns;
    unsigned rule50, ep;
    bool turn;
};
// Pos -> Fathom args. EP is passed only when actually capturable (epPlayable,
// same condition Fathom's own FEN parser applies, apps/fathom.c); otherwise
// 0 (= none; EP squares are ranks 3/6 so 0 is never a real EP square).
static inline void tbConvert(const Pos &p, TbArgs &a) {
    a.white = p.occ[WHITE];
    a.black = p.occ[BLACK];
    a.kings = p.bb[WHITE * 6 + KING] | p.bb[BLACK * 6 + KING];
    a.queens = p.bb[WHITE * 6 + QUEEN] | p.bb[BLACK * 6 + QUEEN];
    a.rooks = p.bb[WHITE * 6 + ROOK] | p.bb[BLACK * 6 + ROOK];
    a.bishops = p.bb[WHITE * 6 + BISHOP] | p.bb[BLACK * 6 + BISHOP];
    a.knights = p.bb[WHITE * 6 + KNIGHT] | p.bb[BLACK * 6 + KNIGHT];
    a.pawns = p.bb[WHITE * 6 + PAWN] | p.bb[BLACK * 6 + PAWN];
    a.rule50 = (unsigned)p.half;
    a.ep = (p.ep >= 0 && epPlayable(p)) ? (unsigned)p.ep : 0;
    a.turn = (p.side == WHITE);
}
static inline int tbPieceLimit() {
    int lim = optSyzygyProbeLimit;
    if ((int)TB_LARGEST < lim) lim = (int)TB_LARGEST;
    return lim;
}
static inline uint8_t effectiveCastleRights(const Pos &p) {
    uint8_t c = 0;
    if ((p.castle & 1) && p.mb[4] == WHITE * 6 + KING && p.mb[7] == WHITE * 6 + ROOK) c |= 1;
    if ((p.castle & 2) && p.mb[4] == WHITE * 6 + KING && p.mb[0] == WHITE * 6 + ROOK) c |= 2;
    if ((p.castle & 4) && p.mb[60] == BLACK * 6 + KING && p.mb[63] == BLACK * 6 + ROOK) c |= 4;
    if ((p.castle & 8) && p.mb[60] == BLACK * 6 + KING && p.mb[56] == BLACK * 6 + ROOK) c |= 8;
    return c;
}
static inline bool tbProbeEligible(const Pos &p) {
    if (!tbEnabled || optSyzygyProbeLimit <= 0) return false;
    if (effectiveCastleRights(p) != 0) return false; // A-S1-07: ignore phantom castling rights
    int np = popcnt(p.all);
    return np >= 2 && np <= tbPieceLimit();
}

// In-search WDL probe. Caller has already gated ply>0, depth, castle, half.
// Fathom's tb_probe_wdl wrapper itself rejects rule50!=0, hence the half==0
// gate in search(). Returns true on hit; score is +/-TB_SCORE_BASE or 0.
static bool tbProbeWdl(const Pos &p, int &score) {
    if (!tbProbeEligible(p) || p.half != 0) return false;
    TbArgs a; tbConvert(p, a);
    tbProbeCount.fetch_add(1, memory_order_relaxed);
    unsigned r = tb_probe_wdl_impl(a.white, a.black, a.kings, a.queens, a.rooks,
                                   a.bishops, a.knights, a.pawns, a.ep, a.turn);
    if (r == TB_RESULT_FAILED_) return false;
    tbHitCount.fetch_add(1, memory_order_relaxed);
    int wdl = tbGetWdl(r);
    if (wdl == TB_WDL_WIN || (!optSyzygy50MoveRule && wdl == TB_WDL_CURSED_WIN)) score = TB_SCORE_BASE;
    else if (wdl == TB_WDL_LOSS || (!optSyzygy50MoveRule && wdl == TB_WDL_BLESSED_LOSS)) score = -TB_SCORE_BASE;
    else score = 0;
    return true;
}

// Match a Fathom (from,to,promotes) triple to an engine move in the legal
// move list. TB promotes: QUEEN=1 ROOK=2 BISHOP=3 KNIGHT=4; engine mpromo is
// the piece type (KNIGHT=1 BISHOP=2 ROOK=3 QUEEN=4).
static const int tbPromoToEngine[5] = {0, QUEEN, ROOK, BISHOP, KNIGHT};
static int tbMatchMove(const Pos &p, int from, int to, int tbPromo) {
    int mv[MAXGENMOVES], n = genMoves(p, mv, false);
    int wantPromo = (tbPromo >= 0 && tbPromo <= 4) ? tbPromoToEngine[tbPromo] : -1;
    for (int i = 0; i < n; i++) {
        if (mfrom(mv[i]) == from && mto(mv[i]) == to && mpromo(mv[i]) == wantPromo) {
            Pos q = p;
            if (makeMove(q, mv[i])) return mv[i];
        }
    }
    return 0;
}

// Root DTZ probe result. kind: 0 = none/fallback, 1 = instant-play `move`,
// 2 = restrict root search to filter[0..filterN).
struct TbRootResult {
    int kind = 0;
    int move = 0;
    int wdl = -1;
    int dtz = 0;
    int filter[256];
    int filterN = 0;
};
// Requires tbProbeEligible() and a legal move. Uses tb_probe_root_impl with a
// per-move results array, then applies documented selection:
//   WIN          -> instant smallest-DTZ winning move
//   LOSS         -> instant largest-DTZ losing move (longest resistance)
//   CURSED_WIN   -> 50-move rule on: filter to WDL>=CURSED; off: instant win
//   BLESSED_LOSS -> 50-move rule on: filter to WDL>=BLESSED; off: instant loss
//   DRAW         -> filter to draw-keeping moves (WDL==DRAW)
// Per-move WDL from Fathom already folds rule50 vs DTZ (dtz_to_wdl in
// tbprobe.c: WIN iff dtz+rule50<=100 else CURSED_WIN, mirror for losses).
static bool tbProbeRoot(const Pos &p, TbRootResult &out) {
    out = TbRootResult();
    if (!tbProbeEligible(p) || p.half >= 100) return false;
    TbArgs a; tbConvert(p, a);
    tbProbeCount++;
    static thread_local unsigned results[193 + 1]; // TB_MAX_MOVES=193, +terminator
    unsigned res = tb_probe_root_impl(a.white, a.black, a.kings, a.queens, a.rooks,
                                      a.bishops, a.knights, a.pawns, a.rule50,
                                      a.ep, a.turn, results);
    if (res == TB_RESULT_FAILED_) return false; // no DTZ table / invalid: caller searches
    int posWdl = tbGetWdl(res);
    if (posWdl == TB_WDL_WIN && tbGetFrom(res) == 0 && tbGetTo(res) == 0 && tbGetDtz(res) == 0)
        return false; // checkmate sentinel: no legal move, think() handles terminal
    // Decode per-move results (terminated by TB_RESULT_FAILED_).
    int emv[256], ewdl[256], edtz[256], cnt = 0;
    for (int i = 0; i < 193 && results[i] != TB_RESULT_FAILED_; i++) {
        int m = tbMatchMove(p, tbGetFrom(results[i]), tbGetTo(results[i]), tbGetPromotes(results[i]));
        if (!m) continue;
        emv[cnt] = m; ewdl[cnt] = tbGetWdl(results[i]); edtz[cnt] = tbGetDtz(results[i]); cnt++;
    }
    if (cnt == 0) return false;
    tbHitCount++;
    out.wdl = posWdl;
    out.dtz = tbGetDtz(res);
    auto isMateIn1 = [&](int m) -> bool {
        Pos q = p;
        if (!makeMove(q, m) || !inCheckP(q)) return false;
        PinInfo pi; initPinInfo(q, pi, 1);
        int mv[MAXGENMOVES];
        return genLegalMoves(q, mv, false, pi) == 0;
    };
    auto pickInstant = [&](bool wantWin, int loWdl, int hiWdl) -> bool {
        int best = -1;
        bool bestIsMate = false;
        for (int i = 0; i < cnt; i++) {
            if (ewdl[i] < loWdl || ewdl[i] > hiWdl) continue;
            if (best < 0) {
                best = i;
                bestIsMate = wantWin && edtz[i] == 1 && isMateIn1(emv[i]);
                continue;
            }
            bool better = wantWin ? (edtz[i] < edtz[best]) : (edtz[i] > edtz[best]);
            if (!better && wantWin && edtz[i] == 1 && edtz[best] == 1 && !bestIsMate) {
                if (isMateIn1(emv[i])) { best = i; bestIsMate = true; }
                continue;
            }
            if (better) {
                best = i;
                bestIsMate = wantWin && edtz[i] == 1 && isMateIn1(emv[i]);
            }
        }
        if (best < 0) return false;
        out.kind = 1; out.move = emv[best]; out.dtz = edtz[best];
        return true;
    };
    auto fillFilter = [&](int loWdl, int hiWdl) -> bool {
        int n = 0;
        for (int i = 0; i < cnt; i++)
            if (ewdl[i] >= loWdl && ewdl[i] <= hiWdl) out.filter[n++] = emv[i];
        if (n == 0) return false;
        out.kind = 2; out.filterN = n;
        return true;
    };
    bool rule50 = optSyzygy50MoveRule != 0;
    switch (posWdl) {
        case TB_WDL_WIN: return pickInstant(true, TB_WDL_WIN, TB_WDL_WIN);
        case TB_WDL_LOSS: return pickInstant(false, TB_WDL_LOSS, TB_WDL_LOSS);
        case TB_WDL_CURSED_WIN:
            return rule50 ? fillFilter(TB_WDL_CURSED_WIN, TB_WDL_WIN)
                          : pickInstant(true, TB_WDL_CURSED_WIN, TB_WDL_WIN);
        case TB_WDL_BLESSED_LOSS:
            return rule50 ? fillFilter(TB_WDL_BLESSED_LOSS, TB_WDL_WIN)
                          : pickInstant(false, TB_WDL_LOSS, TB_WDL_BLESSED_LOSS);
        case TB_WDL_DRAW: return fillFilter(TB_WDL_DRAW, TB_WDL_DRAW);
        default: return false;
    }
}

// Count .rtbw/.rtbz files under a Fathom path string (';' win / ':' unix).
// Fathom exposes no table-count API (tb_init returns bool; TB_LARGEST is the
// largest cardinality found), so the UCI "Found N tablebases" N is this count.
static int tbCountFiles(const string &pathStr) {
    if (pathStr.empty() || pathStr == "<empty>") return 0;
#ifdef _WIN32
    const char sep = ';';
#else
    const char sep = ':';
#endif
    int total = 0;
    size_t start = 0;
    while (start <= pathStr.size()) {
        size_t pos = pathStr.find(sep, start);
        string dir = pathStr.substr(start, pos == string::npos ? string::npos : pos - start);
        if (!dir.empty()) {
            std::error_code ec;
            for (const auto &ent : std::filesystem::directory_iterator(dir, ec)) {
                if (ec) break;
                if (!ent.is_regular_file(ec)) continue;
                string name = ent.path().filename().string();
                auto endsWith = [&](const char *suf) {
                    size_t L = strlen(suf);
                    return name.size() >= L && name.compare(name.size() - L, L, suf) == 0;
                };
                if (endsWith(".rtbw") || endsWith(".rtbz")) total++;
            }
        }
        if (pos == string::npos) break;
        start = pos + 1;
    }
    return total;
}

// (Re)initialise the tablebase from a SyzygyPath value. Caller MUST have
// stopSearch()'d (tb_init frees tables; concurrent probes would race).
// Always prints the UCI info line; empty/<empty>/bad paths disable probing.
static void tbSetPath(const string &pathStr, bool quiet = false) {
    static bool tbInitDone = false;
    if (tbInitDone && pathStr == optSyzygyPath) return;
    tbInitDone = true;
    optSyzygyPath = pathStr;
    if (pathStr.empty() || pathStr == "<empty>") {
        tb_init("");
        tbEnabled = false;
        if (!quiet) { printf("info string Found 0 tablebases\n"); fflush(stdout); }
        return;
    }
    tb_init(pathStr.c_str());
    int n = tbCountFiles(pathStr);
    tbEnabled = (TB_LARGEST > 0 && n > 0);
    if (!quiet) { printf("info string Found %d tablebases\n", n); fflush(stdout); }
}
