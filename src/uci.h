#pragma once
// Unity-build header (Section 8): included exactly once, in order, by the root
// gm.cpp translation unit. Not for standalone inclusion -- see README.md
// "Architecture" for the trade-off and the migration path to .cpp modules.
// Code in this file is moved VERBATIM from the pre-split single-file gm.cpp
// (backup: tests/gm_pre_s8.cpp); no logic was edited in the split.
// ---------------------------------------------------------------- perft / UI / UCI
static U64 perft(Pos &p, int d) {
    if (d <= 0) return d == 0 ? 1 : 0; // F3: negative depth must not recurse forever (stack overflow)
    PinInfo pi; initPinInfo(p, pi);
    int mv[MAXGENMOVES], n = genLegalMoves(p, mv, false, pi);
    if (d == 1) return (U64)n;
    U64 t = 0;
    for (int i = 0; i < n; i++) { Pos q = p; makeMoveLegal(q, mv[i]); t += perft(q, d - 1); }
    return t;
}
static const char *START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
static Pos gamePos;

static void resetHist() { histN = 0; histKeys[histN++] = gamePos.key; }
static void applyMove(Pos &p, int m) {
    makeMove(p, m);
    // A-S1-05: preserve active repetition history up to halfmove clock (at least 128).
    const int histCap = (int)(sizeof(histKeys) / sizeof(histKeys[0])) - 256;
    if (histN >= histCap) {
        int keep = max(128, min(histN, (int)p.half + 2));
        if (keep < histN) {
            memmove(histKeys, histKeys + histN - keep, (size_t)keep * sizeof(U64));
            histN = keep;
        }
    }
    histKeys[histN++] = p.key;
}

static void printBoard(const Pos &p) {
    printf("\n");
    for (int r = 7; r >= 0; r--) {
        printf(" %d  ", r + 1);
        for (int f = 0; f < 8; f++) { int pc = p.mb[r * 8 + f]; printf("%c ", pc == EMPTY ? '.' : "PNBRQKpnbrqk"[pc]); }
        printf("\n");
    }
    printf("\n    a b c d e f g h\n\n");
}
static int countLegal(const Pos &p) {
    PinInfo pi; initPinInfo(p, pi);
    int mv[MAXGENMOVES];
    return genLegalMoves(p, mv, false, pi);
}
static bool gameOver(const Pos &p) {
    if (countLegal(p) == 0) { printf(inCheckP(p) ? "Checkmate! %s wins.\n" : "Stalemate - draw.\n", p.side == WHITE ? "Black" : "White"); return true; }
    if (p.half >= 100) { printf("Draw by 50-move rule.\n"); return true; }
    if (insufficientMaterial(p)) { printf("Draw by insufficient material.\n"); return true; } // Audit A: FIDE dead position (was: console play ran on until 50-move/repetition)
    int rep = 0; for (int i = 0; i < histN; i++) if (histKeys[i] == p.key) rep++;
    if (rep >= 3) { printf("Draw by repetition.\n"); return true; }
    return false;
}
static void playMode(int argc, char **argv) {
    int ms = argc > 2 ? max(1, atoi(argv[2])) : 2000; int human = WHITE;
    if (argc > 3 && (argv[3][0] == 'b' || argv[3][0] == 'B')) human = BLACK;
    softMs = hardMs = ms; maxDepth = 64;
    int playBookMaxPly = bookMaxPlyForTc((long long)ms * 40);
    setFen(gamePos, START); resetHist();
    bookLoad(); // console play: book is probed before think() below (by construction never in bench/perft/divide)
    int playPly = 0; // plies played from startpos (book ply gate; playMode always starts at START)
    printf("You are %s. Enter moves like e2e4 (promotion: e7e8q). Type 'quit' to exit.\n", human == WHITE ? "White" : "Black");
    while (true) {
        printBoard(gamePos);
        if (gameOver(gamePos)) break;
        if (gamePos.side == human) {
            if (inCheckP(gamePos)) printf("You are in check.\n");
            printf("Your move: "); fflush(stdout);
            string s; if (!(cin >> s) || s == "quit") break;
            int m = parseMove(gamePos, s);
            if (!m) { printf("Illegal move.\n"); continue; }
            applyMove(gamePos, m); playPly++;
        } else {
            int bm = bookProbeMoveEx(gamePos, playPly, true, playBookMaxPly); // playMode starts from START: standard-start gate satisfied
            if (bm) {
                printf("Book plays: %s\n", moveStr(bm).c_str());
                applyMove(gamePos, bm); playPly++;
            } else {
                printf("Thinking...\n");
                stopFlag = false; // S7: caller clears (see think())
                int m = think(gamePos, true);
                printf("Engine plays: %s (depth reached in %d ms budget)\n", moveStr(m).c_str(), ms);
                applyMove(gamePos, m); playPly++;
            }
        }
    }
}

static thread searchThread;
// F8 ponder: a finished ponder search waits on this flag instead of printing
// bestmove. EVERY stop path (stop/quit/position/ucinewgame/setoption Hash/second
// go/ponderhit/EOF) goes through stopSearch(), which sets it BEFORE join(), so a
// waiting ponder thread always wakes, prints, and exits -- the join cannot deadlock.
static atomic<bool> ponderRelease(false);
static mutex ponderMtx;
static condition_variable ponderCv;
static void stopSearch() {
    ponderActive.store(false, memory_order_relaxed);
    {
        lock_guard<mutex> lk(ponderMtx);
        ponderRelease = true; // F8: release first, before stopFlag/join
    }
    ponderCv.notify_all();
    stopFlag = true; if (searchThread.joinable()) searchThread.join();
}

// ---------------------------------------------------------------- Phase 3 instant moves
// Pre-search instant-move stages, run by the UCI `go` thread BEFORE think()
// only on a normal timed go (see normalTimedGo in the go handler). Stage order
// is spec priority: 1 single-legal, 2 mate-in-1, 3 book HOOK, 4 TB root probe,
// 5 forced mate-threat defence, 6 verified mate continuation. First hit wins;
// 0 = fall through to normal search. Stages 1-3,5 are pure makeMove scans on
// copies and touch no search globals; stage 4 sets the syzygy root filter
// (globals rootFilterMoves/rootFilterN, cleared after think) on DRAW/cursed.
static bool posCheckmated(const Pos &p) {
    if (!inCheckP(p)) return false;
    PinInfo pi; initPinInfo(p, pi, 1);
    int mv[MAXGENMOVES];
    return genLegalMoves(p, mv, false, pi) == 0;
}
static bool moveDeliversMateIn1(const Pos &p, int m) {
    Pos q = p; if (!makeMove(q, m)) return false; return posCheckmated(q);
}
// True iff the side to move in `after` (the opponent) has any legal move that
// checkmates the side now waiting to move (us) on the following ply.
static bool moveAllowsMateIn1(const Pos &after) {
    PinInfo pi; initPinInfo(after, pi);
    int mv[MAXGENMOVES], n = genLegalMoves(after, mv, false, pi);
    for (int i = 0; i < n; i++) { Pos q = after; makeMoveLegal(q, mv[i]); if (posCheckmated(q)) return true; }
    return false;
}
// Stage 3 (book): Polyglot probe (src/book.h). Gated inside
// bookProbeMoveEx by OwnBook/bookLoaded, gameIsStandardStart (position came
// from `position startpos` or the exact START FEN; maintained by the UCI
// position handler below), gamePly <= BookMaxPly (root ply, maintained
// there from the FEN fullmove token + applied move count), and
// weight >= BookMinWeight. 0 = fall through to stage 4+. The caller
// (instantProbeMove) sets instantBookHit so the go thread can emit the
// `info string book move ...` line alongside the nodes-0 depth line.
static bool instantBookHit = false;
static int bookProbeMove(const Pos &p, int maxPlyOverride = -1) { return bookProbeMoveEx(p, gamePly, gameIsStandardStart, maxPlyOverride); }
// `go searchmoves <moves...>` (Track A14 gap: previously parsed as unknown
// and ignored). searchMovesMoves[0..searchMovesN) holds the EFFECTIVE set:
// tokens after the `searchmoves` keyword that parseMove() accepts against
// the root position (hence legal by construction), deduplicated, capped at
// MAXGENMOVES. Reset by every `go` handler entry (which first stopSearch()es
// -- joins -- any previous search thread, so no thread can race the reset;
// same lifetime discipline as softMs/nodeLimit). Empty (N==0) arises from:
// no searchmoves token, a bare `go searchmoves` with no move tokens, or
// every listed token failing to parse as a legal root move. In ALL empty
// cases the semantics are "no restriction" (unrestricted legal search), so
// a bestmove is always emitted when a legal move exists (0000 only at a
// terminal root). When N>0 the invariant is strict: the played move is
// ALWAYS in the set -- enforced at every instant/TB stage below, in
// think()'s fallback seed, and in search()'s ply-0 filter.
static int searchMovesMoves[MAXGENMOVES];
static int searchMovesN = 0;
static bool searchMovesAllows(int m) { return searchMovesN == 0 || moveInSet(m, searchMovesMoves, searchMovesN); }
// Final root filter := searchmoves INTERSECT tbFilter. If either side is
// empty the other side wins; if both are nonempty but disjoint, the explicit
// searchmoves set wins over the advisory TB filter (a GUI's explicit move
// restriction must never be overridden by a heuristic filter, and the
// in-set guarantee above must hold for the played move).
static void installRootFilter(const int *tbMoves, int tbN) {
    if (searchMovesN > 0 && tbN > 0) {
        int inter[MAXGENMOVES], in = 0;
        for (int i = 0; i < tbN; i++) if (moveInSet(tbMoves[i], searchMovesMoves, searchMovesN) && in < MAXGENMOVES) inter[in++] = tbMoves[i];
        if (in > 0) { for (int i = 0; i < in; i++) rootFilterMoves[i] = inter[i]; rootFilterN = in; return; }
    }
    if (searchMovesN > 0) { for (int i = 0; i < searchMovesN; i++) rootFilterMoves[i] = searchMovesMoves[i]; rootFilterN = searchMovesN; return; }
    for (int i = 0; i < tbN; i++) rootFilterMoves[i] = tbMoves[i];
    rootFilterN = tbN;
}
// Stage 4 (tablebase): syzygy root DTZ probe replaces the instant-branch
// stub (tbProbeRoot, syzygy.h; eligibility -- tbEnabled, pieces <=
// SyzygyProbeLimit, castle==0, half<100 -- is inside tbProbeRoot).
// kind 1 (WIN/LOSS, or cursed/blessed with Syzygy50MoveRule=0): print the
// syzygy info line and return the move for nodes-0 instant play by the caller.
// kind 2 (DRAW, or cursed/blessed with Syzygy50MoveRule=1): install the root
// filter for think(), print the syzygy filtered line, set tbRootFilterSet so
// instantProbeMove stops the chain (no stage-5/6 instant may override a
// definitive TB filter) and the caller runs filtered search. No hit: 0.
// Reached only via stage 4 (normal timed go && InstantMoves=1, search thread);
// the UCI go handler's own syzygy probe covers every other non-ponder go.
static bool tbRootFilterSet = false;
static int tbInstantScore = 0;
static bool tbInstantHit = false;
static int tbDecisiveMove(const Pos &p) {
    TbRootResult tbr;
    if (!tbProbeRoot(p, tbr)) return 0;
    if (tbr.kind == 1) {
        if (searchMovesAllows(tbr.move)) {
            tbInstantHit = true;
            tbInstantScore = (tbr.wdl == TB_WDL_WIN || tbr.wdl == TB_WDL_CURSED_WIN) ? TB_SCORE_BASE
                           : (tbr.wdl == TB_WDL_LOSS || tbr.wdl == TB_WDL_BLESSED_LOSS) ? -TB_SCORE_BASE : 0;
            printf("info string Syzygy root probe: wdl %d dtz %d move %s\n", tbr.wdl, tbr.dtz, moveStr(tbr.move).c_str());
            fflush(stdout);
            return tbr.move;
        }
        // searchmoves excludes the TB move: never instant-play it; install the
        // merged filter (searchmoves set, disjoint case) and stop the chain.
        int tm = tbr.move; installRootFilter(&tm, 1); tbRootFilterSet = true;
        printf("info string Syzygy root probe: wdl %d dtz %d filtered root moves %d\n", tbr.wdl, tbr.dtz, rootFilterN);
        fflush(stdout);
        return 0;
    }
    if (tbr.kind == 2) {
        installRootFilter(tbr.filter, tbr.filterN); // searchmoves ∩ TB filter (searchmoves wins if disjoint)
        tbRootFilterSet = true;
        printf("info string Syzygy root probe: wdl %d dtz %d filtered root moves %d\n", tbr.wdl, tbr.dtz, rootFilterN);
        fflush(stdout);
    }
    return 0;
}
// Stage 6: verified mate continuation. Requires that the opponent's last move
// exactly matched PV[1] of the winning-mate search captured at the end of the
// previous think() (replay lastMatePV[0..1] from the stored root and compare
// keys -- this subsumes ucinewgame/position-change expiry), that PV[2] is
// legal here, and that a fresh verification search on a copy of the current
// position, at depth = remaining mate plies under the InstantVerifyNodes cap,
// reproduces the expected mate score within <=1 ply (mate-score parity makes
// this effectively exact). PV/TT/history side effects of the verification
// search are search-normal; pvTable/pvLen/histN/limits are restored and a
// concurrent external stop is preserved in stopFlag (B1, below), so a failure
// falls through to a clean think() unless that stop is pending there.
// optInstantVerifyNodes==0 disables verification (and therefore this stage).
static int verifiedMateMove(const Pos &cur, int &mateMovesOut) {
    mateMovesOut = 0;
    if (!lastMateValid || lastMateScore <= MATE - MAXPLY || lastMatePVLen < 3) return 0;
    int pliesToMate = matePliesOf(lastMateScore);
    if (pliesToMate < 3) return 0;
    if (lastMateRootPos.key != lastMateRootKey) return 0;
    Pos replay = lastMateRootPos;
    if (!makeMove(replay, lastMatePV[0]) || !makeMove(replay, lastMatePV[1])) return 0;
    if (replay.key != cur.key) return 0;
    { Pos t = cur; if (!makeMove(t, lastMatePV[2])) return 0; }
    int remaining = pliesToMate - 2;
    if (remaining <= 0 || optInstantVerifyNodes <= 0) return 0;
    int expected = MATE - remaining; // winning mate score from the side to move now
    long long savedNodeLim = nodeLimit, savedSoft = softMs, savedHard = hardMs;
    int savedHistN = histN, savedPVLen[MAXPLY + 2];
    vector<int> savedPV;
    try {
        savedPV.resize((MAXPLY + 2) * (MAXPLY + 2));
    } catch (...) {
        return 0;
    }
    memcpy(savedPV.data(), pvTable, sizeof pvTable); memcpy(savedPVLen, pvLen, sizeof pvLen);
    Pos copy = cur;
    bool savedStop = stopFlag.load(); // B1: external stop already requested (e.g. during instant stages 1-5)
    if (savedStop || ponderRelease.load()) return 0; // A-S2-01: never clear an already-pending stop
    // The verification search must run UNRESTRICTED at ply 0 (it proves the
    // stored PV[2] mate line), so clear any root filter (searchmoves/TB)
    // for it and restore immediately after; instantProbeMove separately
    // membership-guards the verified move before playing it.
    int savedFilterN = rootFilterN, savedFilter[MAXGENMOVES];
    for (int i = 0; i < rootFilterN; i++) savedFilter[i] = rootFilterMoves[i];
    rootFilterN = 0;
    t0 = chrono::steady_clock::now(); nodes = 0;
    mainTD.reportedNodes.store(0, memory_order_relaxed);
    for (auto &h : helperTDs) h->reportedNodes.store(0, memory_order_relaxed);
    auto verifyStart = t0;
    nodeLimit = optInstantVerifyNodes; softMs = hardMs = max(1LL, savedHard); stopFlag = false;
    bindPawnTT(mainTD.pawnTT); // fix 0xC0000005 crash: searchThread has null gmPawnTTPtr before think()
    int vs = search(copy, remaining, -INF, INF, 0, false);
    mainTD.reportedNodes.store(mainTD.nodes, memory_order_relaxed);
    long long verifyMs = chrono::duration_cast<chrono::milliseconds>(chrono::steady_clock::now() - verifyStart).count();
    rootFilterN = savedFilterN;
    for (int i = 0; i < savedFilterN; i++) rootFilterMoves[i] = savedFilter[i];
    bool stopped = stopFlag.load();
    // B1: search/qsearch also set stopFlag on their OWN node-cap expiry; that
    // internal stop must be cleared below so think() runs clean. An external
    // stop is witnessed by savedStop (before verification), by stopped with
    // the cap not reached, or by ponderRelease (stopSearch() stores it BEFORE
    // stopFlag on every external stop path -- see stopSearch()).
    bool verifyCapped = stopped && totalNodes() >= optInstantVerifyNodes;
    nodeLimit = savedNodeLim; softMs = savedSoft; hardMs = savedHard; histN = savedHistN;
    stopFlag = savedStop || ponderRelease.load() || (stopped && !verifyCapped);
    if (ponderRelease.load()) stopFlag = true; // B1 closing race: a stop racing the restore above re-raises stopFlag here (its ponderRelease store precedes its stopFlag store)
    memcpy(pvTable, savedPV.data(), sizeof pvTable); memcpy(pvLen, savedPVLen, sizeof pvLen);
    if (stopped || vs <= MATE - MAXPLY || abs(vs - expected) > 1) {
        softMs = max(1LL, savedSoft - verifyMs);
        hardMs = max(1LL, savedHard - verifyMs);
        return 0;
    }
    mateMovesOut = (remaining + 1) / 2;
    return lastMatePV[2];
}
static int instantProbeMove(const Pos &root, int &infoMateMoves, bool &infoIsMate, int bookMaxPlyOverride = -1) {
    infoMateMoves = 0; infoIsMate = false; instantBookHit = false;
    if (!optInstantMoves) return 0;
    rootFilterN = 0; tbRootFilterSet = false; tbInstantHit = false; tbInstantScore = 0; // stage 4 installs a filter only on a TB hit (cleared after think)
    // searchmoves: install the effective set as the root filter for the
    // think() that follows a fall-through (stage 4 intersects its TB filter
    // into it; stage 6 verification clears it temporarily, see above).
    // Every instant return below is additionally membership-guarded: a move
    // outside the set is NEVER instant-played.
    if (searchMovesN > 0) { for (int i = 0; i < searchMovesN; i++) rootFilterMoves[i] = searchMovesMoves[i]; rootFilterN = searchMovesN; }
    int mv[MAXGENMOVES], n = genMoves(root, mv, false), legal[MAXGENMOVES], nl = 0;
    for (int i = 0; i < n; i++) { Pos q = root; if (makeMove(q, mv[i])) legal[nl++] = mv[i]; }
    if (nl == 0) return 0;
    // Stage 1: exactly one legal move. Handled pre-think (rather than relying
    // on think()'s internal shortcut, which stays as fallback for bench/play/
    // non-timed go) so that EVERY timed instant hit emits the nodes-0 info line.
    if (nl == 1) {
        // Defensive guard: with a nonempty effective set the sole legal move is
        // in it by construction (set = legal ∩ requested), so this fall-through
        // is unreachable -- kept so the in-set invariant needs no proof by eye.
        if (!searchMovesAllows(legal[0])) return 0;
        if (moveDeliversMateIn1(root, legal[0])) { infoIsMate = true; infoMateMoves = 1; }
        return legal[0];
    }
    // Stage 2: mate-in-one, checked before book per spec priority. A mating
    // move outside the searchmoves set is skipped (a later mating move inside
    // the set still wins); if none qualifies, fall through to restricted search.
    for (int i = 0; i < nl; i++) if (moveDeliversMateIn1(root, legal[i]) && searchMovesAllows(legal[i])) { infoIsMate = true; infoMateMoves = 1; return legal[i]; }
    // Stage 3: Polyglot book (bookProbeMoveEx re-checks legality via
    // genMoves+makeMove on a copy; illegal/absent -> 0 -> fall through).
    { int bm = bookProbeMove(root, bookMaxPlyOverride); if (bm && searchMovesAllows(bm)) for (int i = 0; i < nl; i++) if (legal[i] == bm) { instantBookHit = true; return bm; } } // searchmoves-excluded book move: fall through
    // Stage 4: TB root probe (syzygy). WIN/LOSS instant-plays; DRAW/cursed
    // sets the root filter and stops the chain (filtered search follows --
    // stages 5/6 must not instantly override a definitive TB result).
    { int bm = tbDecisiveMove(root); if (bm) for (int i = 0; i < nl; i++) if (legal[i] == bm && searchMovesAllows(bm)) return bm; if (tbRootFilterSet) return 0; }
    // Stage 5: forced reply to a mate-in-1 threat. Threat exists iff at least
    // one legal move of ours ALLOWS an opponent mating reply; play instantly
    // only when exactly one legal move avoids it. All-avoid / none-avoid -> search.
    {
        int avoidCount = 0, avoidMove = 0; bool threat = false;
        for (int i = 0; i < nl; i++) {
            Pos q = root; makeMove(q, legal[i]); // legal[i] already verified legal above
            if (moveAllowsMateIn1(q)) threat = true; else { avoidCount++; avoidMove = legal[i]; }
            if (threat && avoidCount > 1) break; // verdict already "no instant" for this stage
        }
        if (threat && avoidCount == 1 && searchMovesAllows(avoidMove)) return avoidMove; // non-mate instant: info uses cp 0; excluded unique avoider -> restricted search
    }
    // Stage 6: verified mate continuation (see verifiedMateMove). Skipped
    // outright when the stored continuation move is outside the searchmoves
    // set (no verification burn); the result is membership-guarded regardless.
    { int mm = 0, vm = 0; if (lastMatePVLen >= 3 && searchMovesAllows(lastMatePV[2])) vm = verifiedMateMove(root, mm); if (vm && searchMovesAllows(vm)) { infoIsMate = true; infoMateMoves = max(1, mm); return vm; } }
    return 0;
}

static inline string_view nextTok(const string &s, size_t &p) {
    size_t n = s.size();
    while (p < n && static_cast<unsigned char>(s[p]) <= ' ') ++p;
    size_t start = p;
    while (p < n && static_cast<unsigned char>(s[p]) > ' ') ++p;
    return string_view(s.data() + start, p - start);
}

static inline bool parseLL(string_view sv, long long &out) {
    if (sv.empty() || sv.size() >= 64) return false;
    char buf[64];
    memcpy(buf, sv.data(), sv.size());
    buf[sv.size()] = '\0';
    char *end = nullptr;
    errno = 0;
    long long val = strtoll(buf, &end, 10);
    if (end == buf || errno == ERANGE) return false;
    out = val;
    return true;
}

static void uciLoop() {
    if (tt.empty()) ttResize(128);
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    if (setvbuf(stdout, nullptr, _IOFBF, 65536) != 0) {
        // Fallback to default buffering if setvbuf fails.
    }
    setFen(gamePos, START); resetHist();
    gamePly = 0; gameIsStandardStart = true;
    long long initialBookTcMs = 0; // A-S9-04: tracked per game, reset on ucinewgame
    bookLoad(); // startup load (UCI path only; bench/perft/divide never load/probe)
    string line;
    vector<string_view> toks;
    toks.reserve(16);
    while (getline(cin, line)) {
        if (line.size() > (1u << 20)) {
            printf("info string ignored overly long input line (%zu bytes)\n", line.size());
            fflush(stdout);
            continue;
        }
        size_t pos = 0;
        string_view cmd = nextTok(line, pos);
        if (cmd == "uci") {
            static bool tbAutoInit = false;
            if (!tbAutoInit) {
                tbAutoInit = true;
                if (optSyzygyPath.empty()) {
                    string tbDir = resolveDefaultAssetPath("tools/tb-data");
                    if (tbCountFiles(tbDir) > 0) tbSetPath(tbDir, true);
                }
            }
            printf("id name GMBot 1.2\nid author Claude\noption name Hash type spin default 128 min 1 max 4096\n");
            printf("option name Threads type spin default %d min 1 max 16\n", optThreads);
            printf("option name Ponder type check default %s\n", optPonder ? "true" : "false");
            printf("option name AspirationDelta type spin default %d min 1 max 500\n", optAspirationDelta);
            printf("option name RfpMargin type spin default %d min 0 max 500\n", optRfpMargin);
            printf("option name NullRBase type spin default %d min 0 max 10\n", optNullRBase);
            printf("option name NullRDepthDiv type spin default %d min 1 max 10\n", optNullRDepthDiv);
            printf("option name NullEvalDiv type spin default %d min 10 max 1000\n", optNullEvalDiv);
            printf("option name FutilityBase type spin default %d min 0 max 500\n", optFutilityBase);
            printf("option name FutilitySlope type spin default %d min 0 max 500\n", optFutilitySlope);
            printf("option name LmpBase type spin default %d min 0 max 20\n", optLmpBase);
            printf("option name DeltaMargin type spin default %d min 0 max 1000\n", optDeltaMargin);
            printf("option name Tempo type spin default %d min 0 max 100\n", optTempo);
            printf("option name ThreatScale type spin default %d min 0 max 300\n", optThreatScale);
            printf("option name PasserTune type spin default %d min 0 max 1\n", optPasserTune);
            printf("option name MoveOverhead type spin default %d min 0 max 1000\n", optMoveOverhead);
            printf("option name TimeDiv type spin default %d min 10 max 100\n", optTimeDiv);
            printf("option name TimeDivSD type spin default %d min 10 max 100\n", optTimeDivSD);
            printf("option name PhaseTime type spin default %d min 0 max 1\n", optPhaseTime);
            // EvalSplit (Round-2 Phase 1 Task 1a): runtime gates for GM_EVAL2 term groups.
            printf("option name EvalEndgame type spin default %d min 0 max 1\n", optEvalEndgame);
            printf("option name EvalPositional type spin default %d min 0 max 1\n", optEvalPositional);
            printf("option name PosThreat type spin default %d min 0 max 1\n", optPosThreat);
            printf("option name PosOutpost type spin default %d min 0 max 1\n", optPosOutpost);
            printf("option name PosRook7 type spin default %d min 0 max 1\n", optPosRook7);
            printf("option name PosConnected type spin default %d min 0 max 1\n", optPosConnected);
            // /EvalSplit
            // D3 TimeMgmt (Round-2 Phase 1): runtime gate for S7 pair.
            printf("option name TimeMgmt type spin default %d min 0 max 1\n", optTimeMgmt);
            // /TimeMgmt
            printf("option name IterGuard type spin default %d min 0 max 1\n", optIterGuard);
            // R26 TimeShare (SPECS/08): node-share x stability x drop soft scaling, default OFF.
            printf("option name TimeShare type spin default %d min 0 max 1\n", optTimeShare);
            printf("option name TimeShareVariant type spin default %d min 0 max 1\n", optTimeShareVariant);
            printf("option name TimeShareA type spin default %d min 400 max 800\n", optTimeShareA);
            printf("option name TimeShareB type spin default %d min 0 max 1500\n", optTimeShareB);
            printf("option name TimeShareLo type spin default %d min 300 max 700\n", optTimeShareLo);
            printf("option name TimeShareHi type spin default %d min 1200 max 2000\n", optTimeShareHi);
            printf("option name TimeShareStab0 type spin default %d min 700 max 1400\n", optTimeShareStab0);
            printf("option name TimeShareStab1 type spin default %d min 700 max 1400\n", optTimeShareStab1);
            printf("option name TimeShareStab2 type spin default %d min 700 max 1400\n", optTimeShareStab2);
            printf("option name TimeShareStab3 type spin default %d min 700 max 1400\n", optTimeShareStab3);
            printf("option name TimeShareDrop type spin default %d min 0 max 50\n", optTimeShareDrop);
            printf("option name TimeShareOverallLo type spin default %d min 250 max 600\n", optTimeShareOverallLo);
            printf("option name TimeShareOverallHi type spin default %d min 1500 max 3000\n", optTimeShareOverallHi);
            printf("option name TimeShareTrace type spin default %d min 0 max 1\n", optTimeShareTrace);
            // /TimeShare
            // D4 CounterMove (Round-2 Phase 1) + T22 HistoryTune/OrderTune
            printf("option name CounterMove type spin default %d min 0 max 1\n", optCounterMove);
            printf("option name CounterMoveBonus type spin default %d min 0 max 200000\n", optCounterMoveBonus);
            printf("option name HistoryTune type spin default %d min 0 max 1\n", optHistoryTune);
            printf("option name OrderTune type spin default %d min 0 max 1\n", optOrderTune);
            // /CounterMove
            // R12 IIR corrected gating (spec05 Item B): PV-tier only, default OFF.
            // IIRDepth default 6 (was 3), clamp 2..10 (was 2..6). IIRNonPV is
            // DEPRECATED/inert (kept registered for UCI compatibility; default
            // now 0) -- setting it has no effect, no all-node collapsed form.
            printf("option name IIR type spin default %d min 0 max 1\n", optIIR);
            printf("option name IIRDepth type spin default %d min 2 max 10\n", optIIRDepth);
            printf("option name IIRNonPV type spin default %d min 0 max 1\n", optIIRNonPV);
            // /IIR
            // R1.2 StagedPick: runtime gate for staged/lazy move picker (default ON).
            printf("option name StagedPick type spin default %d min 0 max 1\n", optStagedPick);
            // R02 QsearchTT: runtime gates for qsearch TT probe/store (default OFF).
            printf("option name QsearchTT type spin default %d min 0 max 1\n", optQsearchTT);
            printf("option name QsearchTTUpper type spin default %d min 0 max 1\n", optQsearchTTUpper);
            printf("option name TTScoreEval type spin default %d min 0 max 1\n", optTTScoreEval);
            // R15 SEE pruning (SPECS/07 part B): master default OFF; B2 quiet separate default OFF.
            printf("option name SeePrune type spin default %d min 0 max 1\n", optSeePrune);
            printf("option name SeeCapSlope type spin default %d min 0 max 300\n", optSeeCapSlope);
            printf("option name SeeCapDepth type spin default %d min 0 max 6\n", optSeeCapDepth);
            printf("option name SeePruneQuiet type spin default %d min 0 max 1\n", optSeePruneQuiet);
            printf("option name SeeQuietSlope type spin default %d min 0 max 120\n", optSeeQuietSlope);
            printf("option name SeeQuietDepth type spin default %d min 0 max 6\n", optSeeQuietDepth);
            // /SeePrune
            // Syzygy (Phase 2): default OFF/empty. Path is a single token
            // (no spaces); separator ';' on Windows, ':' elsewhere.
            printf("option name SyzygyPath type string default %s\n", optSyzygyPath.c_str());
            printf("option name SyzygyProbeLimit type spin default %d min 0 max 7\n", optSyzygyProbeLimit);
            printf("option name SyzygyProbeDepth type spin default %d min 0 max 6\n", optSyzygyProbeDepth);
            printf("option name Syzygy50MoveRule type spin default %d min 0 max 1\n", optSyzygy50MoveRule);
            // /Syzygy
            // Phase 3 instant moves: pre-search stages on normal timed go only.
            printf("option name InstantMoves type spin default %d min 0 max 1\n", optInstantMoves);
            printf("option name InstantVerifyNodes type spin default %d min 0 max 5000000\n", optInstantVerifyNodes);
            // Polyglot book (Phase 1): OwnBook/BookFile/BookMode/BookMaxPly/BookMinWeight/BookAutoPly.
            printf("option name OwnBook type check default %s\n", optOwnBook ? "true" : "false");
            printf("option name BookFile type string default %s\n", optBookFile.c_str());
            printf("option name BookMode type combo default %s var best var weighted\n", optBookMode ? "weighted" : "best");
            printf("option name BookMaxPly type spin default %d min 0 max 500\n", optBookMaxPly);
            printf("option name BookMinWeight type spin default %d min 0 max 65535\n", optBookMinWeight);
            printf("option name BookAutoPly type spin default %d min 0 max 1\n", optBookAutoPly);
            printf("uciok\n");
        } else if (cmd == "isready") { printf("readyok\n");
        } else if (cmd == "ucinewgame") {
            stopSearch(); if (ttDirty) ttClear(); memset(history, 0, sizeof history);
            for (auto &h : helperTDs) memset(h->history, 0, sizeof h->history);
            lastMateValid = false; // Phase 3: expire verified-mate state on new game
            pvLen[0] = 0; lastCompletedPVLen = 0;
            setFen(gamePos, START); resetHist();
            gamePly = 0; gameIsStandardStart = true;
            initialBookTcMs = 0;
        } else if (cmd == "setoption") {
            stopSearch();
            // Robust parse: tokens between "name" and "value" form the (possibly
            // multi-word) option name; everything after "value" (trimmed of leading
            // and trailing whitespace) is the value, preserving internal spaces.
            // Breaking after "value" prevents a path containing "name" from
            // corrupting the option name.
            string name, val;
            bool haveVal = false;
            for (string_view tk; !(tk = nextTok(line, pos)).empty(); ) {
                if (tk == "name") {
                    while (!(tk = nextTok(line, pos)).empty() && tk != "value") {
                        if (!name.empty()) name += ' ';
                        name.append(tk);
                    }
                    if (tk == "value") {
                        while (pos < line.size() && static_cast<unsigned char>(line[pos]) <= ' ') ++pos;
                        size_t end = line.size();
                        while (end > pos && static_cast<unsigned char>(line[end - 1]) <= ' ') --end;
                        val.assign(line.data() + pos, end - pos);
                        haveVal = true;
                        break;
                    }
                } else if (tk == "value") {
                    while (pos < line.size() && static_cast<unsigned char>(line[pos]) <= ' ') ++pos;
                    size_t end = line.size();
                    while (end > pos && static_cast<unsigned char>(line[end - 1]) <= ' ') --end;
                    val.assign(line.data() + pos, end - pos);
                    haveVal = true;
                    break;
                }
            }
            auto clampOpt = [](long long v, long long lo, long long hi) { return (int)max(lo, min(hi, v)); };
            long long v = 0;
            bool validNum = false;
            if (haveVal && !val.empty()) {
                char *end = nullptr;
                errno = 0;
                long long tmp = strtoll(val.c_str(), &end, 10); // S7: atoi overflow on >2^31 strings is UB; strtoll saturates, then clamped
                if (end != val.c_str() && *end == '\0' && errno != ERANGE) { v = tmp; validNum = true; }
            }
            if (name == "Ponder") {
                if (val == "true" || val == "1") optPonder = 1;
                else if (val == "false" || val == "0") optPonder = 0;
            }
            // A-S9-06: OwnBook accepts both check (true/false) and legacy spin (1/0).
            else if (name == "OwnBook") {
                int nv = (val == "true" || val == "1") ? 1 : ((val == "false" || val == "0") ? 0 : -1);
                if (nv >= 0 && nv != optOwnBook) { optOwnBook = nv; bookLoad(); }
            }
            // Syzygy (Phase 2): stopSearch() already ran above (tb_init frees tables).
            else if (name == "SyzygyPath") tbSetPath(val);
            else if (name == "BookFile") { if (val != optBookFile) { optBookFile = val; bookLoad(); } }
            else if (name == "BookMode") { if (val == "weighted") optBookMode = 1; else if (val == "best") optBookMode = 0; }
            else if (validNum) {
                if (name == "Hash") ttResize(clampOpt(v, 1, 4096));
                else if (name == "Threads") optThreads = clampOpt(v, 1, 16);
                else if (name == "AspirationDelta") optAspirationDelta = clampOpt(v, 1, 500);
                else if (name == "RfpMargin") optRfpMargin = clampOpt(v, 0, 500);
                else if (name == "NullRBase") optNullRBase = clampOpt(v, 0, 10);
                else if (name == "NullRDepthDiv") optNullRDepthDiv = clampOpt(v, 1, 10);
                else if (name == "NullEvalDiv") optNullEvalDiv = clampOpt(v, 10, 1000);
                else if (name == "FutilityBase") optFutilityBase = clampOpt(v, 0, 500);
                else if (name == "FutilitySlope") optFutilitySlope = clampOpt(v, 0, 500);
                else if (name == "LmpBase") optLmpBase = clampOpt(v, 0, 20);
                else if (name == "DeltaMargin") optDeltaMargin = clampOpt(v, 0, 1000);
                else if (name == "Tempo") optTempo = clampOpt(v, 0, 100);
                else if (name == "ThreatScale") optThreatScale = clampOpt(v, 0, 300);
                else if (name == "PasserTune") optPasserTune = clampOpt(v, 0, 1);
                else if (name == "MoveOverhead") optMoveOverhead = clampOpt(v, 0, 1000);
                else if (name == "TimeDiv") optTimeDiv = clampOpt(v, 10, 100); // TM study: increment divisor (movestogo branch still min(mtg,40))
                else if (name == "TimeDivSD") optTimeDivSD = clampOpt(v, 10, 100); // T31: sudden-death base divisor
                else if (name == "PhaseTime") optPhaseTime = clampOpt(v, 0, 1); // T31: phase-based moves-left + SD hard limit
                // EvalSplit (Round-2 Phase 1 Task 1a): runtime gates for GM_EVAL2 term groups.
                else if (name == "EvalEndgame") optEvalEndgame = clampOpt(v, 0, 1);
                else if (name == "EvalPositional") optEvalPositional = clampOpt(v, 0, 1);
                else if (name == "PosThreat") optPosThreat = clampOpt(v, 0, 1);
                else if (name == "PosOutpost") optPosOutpost = clampOpt(v, 0, 1);
                else if (name == "PosRook7") optPosRook7 = clampOpt(v, 0, 1);
                else if (name == "PosConnected") optPosConnected = clampOpt(v, 0, 1);
                // /EvalSplit
                // D3 TimeMgmt (Round-2 Phase 1): runtime gate for S7 pair.
                else if (name == "TimeMgmt") optTimeMgmt = clampOpt(v, 0, 1);
                else if (name == "IterGuard") optIterGuard = clampOpt(v, 0, 1);
                // /TimeMgmt
                // R26 TimeShare spins (permille; §6 starts as defaults).
                else if (name == "TimeShare") optTimeShare = clampOpt(v, 0, 1);
                else if (name == "TimeShareVariant") optTimeShareVariant = clampOpt(v, 0, 1);
                else if (name == "TimeShareA") optTimeShareA = clampOpt(v, 400, 800);
                else if (name == "TimeShareB") optTimeShareB = clampOpt(v, 0, 1500);
                else if (name == "TimeShareLo") optTimeShareLo = clampOpt(v, 300, 700);
                else if (name == "TimeShareHi") optTimeShareHi = clampOpt(v, 1200, 2000);
                else if (name == "TimeShareStab0") optTimeShareStab0 = clampOpt(v, 700, 1400);
                else if (name == "TimeShareStab1") optTimeShareStab1 = clampOpt(v, 700, 1400);
                else if (name == "TimeShareStab2") optTimeShareStab2 = clampOpt(v, 700, 1400);
                else if (name == "TimeShareStab3") optTimeShareStab3 = clampOpt(v, 700, 1400);
                else if (name == "TimeShareDrop") optTimeShareDrop = clampOpt(v, 0, 50);
                else if (name == "TimeShareOverallLo") optTimeShareOverallLo = clampOpt(v, 250, 600);
                else if (name == "TimeShareOverallHi") optTimeShareOverallHi = clampOpt(v, 1500, 3000);
                else if (name == "TimeShareTrace") optTimeShareTrace = clampOpt(v, 0, 1);
                // /TimeShare
                // D4 CounterMove (Round-2 Phase 1) + T22 HistoryTune/OrderTune
                else if (name == "CounterMove") optCounterMove = clampOpt(v, 0, 1);
                else if (name == "CounterMoveBonus") optCounterMoveBonus = clampOpt(v, 0, 200000);
                else if (name == "HistoryTune") optHistoryTune = clampOpt(v, 0, 1);
                else if (name == "OrderTune") optOrderTune = clampOpt(v, 0, 1);
                // /CounterMove
                // R12 IIR corrected gating: IIRNonPV accepted but ignored (deprecated).
                else if (name == "IIR") optIIR = clampOpt(v, 0, 1);
                else if (name == "IIRDepth") optIIRDepth = clampOpt(v, 2, 10);
                else if (name == "IIRNonPV") optIIRNonPV = clampOpt(v, 0, 1);
                // /IIR
                else if (name == "StagedPick") optStagedPick = clampOpt(v, 0, 1);
                else if (name == "QsearchTT") optQsearchTT = clampOpt(v, 0, 1);
                else if (name == "QsearchTTUpper") optQsearchTTUpper = clampOpt(v, 0, 1);
                else if (name == "TTScoreEval") optTTScoreEval = clampOpt(v, 0, 1);
                // R15 SEE pruning (SPECS/07 part B starts: slope70/cap3, quiet slope20/cap3).
                else if (name == "SeePrune") optSeePrune = clampOpt(v, 0, 1);
                else if (name == "SeeCapSlope") optSeeCapSlope = clampOpt(v, 0, 300);
                else if (name == "SeeCapDepth") optSeeCapDepth = clampOpt(v, 0, 6);
                else if (name == "SeePruneQuiet") optSeePruneQuiet = clampOpt(v, 0, 1);
                else if (name == "SeeQuietSlope") optSeeQuietSlope = clampOpt(v, 0, 120);
                else if (name == "SeeQuietDepth") optSeeQuietDepth = clampOpt(v, 0, 6);
                // /SeePrune
                else if (name == "SyzygyProbeLimit") optSyzygyProbeLimit = clampOpt(v, 0, 7);
                else if (name == "SyzygyProbeDepth") optSyzygyProbeDepth = clampOpt(v, 0, 6);
                else if (name == "Syzygy50MoveRule") optSyzygy50MoveRule = clampOpt(v, 0, 1);
                // /Syzygy
                // Phase 3 instant moves.
                else if (name == "InstantMoves") optInstantMoves = clampOpt(v, 0, 1);
                else if (name == "InstantVerifyNodes") optInstantVerifyNodes = clampOpt(v, 0, 5000000);
                // /InstantMoves
                // Polyglot book: OwnBook handled above (check true/false or 1/0).
                else if (name == "BookMaxPly") optBookMaxPly = clampOpt(v, 0, 500);
                else if (name == "BookMinWeight") optBookMinWeight = clampOpt(v, 0, 65535);
                else if (name == "BookAutoPly") optBookAutoPly = clampOpt(v, 0, 1);
                // /Book
            }
        } else if (cmd == "position") {
            stopSearch();
            string_view tok = nextTok(line, pos);
            // Book gating state: root ply + standard-start flag. setFen
            // discards the FEN fullmove number, so capture the ply from the
            // FEN tokens BEFORE setFen: ply = (fullmove-1)*2 + (black to
            // move), plus one per applied move below.
            gamePly = 0; gameIsStandardStart = false;
            if (tok == "startpos") { setFen(gamePos, START); gameIsStandardStart = true; tok = nextTok(line, pos); }
            else if (tok == "fen") {
                string fen;
                string_view ftoks[6]; int nft = 0;
                while (!(tok = nextTok(line, pos)).empty() && tok != "moves") {
                    if (!fen.empty()) fen.push_back(' ');
                    fen.append(tok);
                    if (nft < 6) ftoks[nft++] = tok;
                }
                {
                    // Audit A: strtoll saturates on overflow (atoi is UB there);
                    // clamp so (fullmove-1)*2 below cannot overflow int. Only
                    // feeds the book-ply gate below, where any huge value must
                    // simply read as "far past BookMaxPly" (clamp preserves that).
                    long long fmll = 1LL;
                    if (nft >= 6) {
                        char fbuf[64];
                        size_t flen = min(ftoks[5].size(), sizeof(fbuf) - 1);
                        memcpy(fbuf, ftoks[5].data(), flen);
                        fbuf[flen] = '\0';
                        fmll = strtoll(fbuf, nullptr, 10);
                    }
                    int fullmove = (int)max(1LL, min(1000000LL, fmll));
                    gamePly = (fullmove - 1) * 2 + ((nft >= 2 && ftoks[1] == "b") ? 1 : 0);
                    gameIsStandardStart = (fen == START);
                }
                if (!setFen(gamePos, fen)) {
                    printf("info string invalid FEN, reset to startpos\n");
                    fflush(stdout);
                }
            }
            resetHist();
            while (!(tok = nextTok(line, pos)).empty()) {
                int m = parseMove(gamePos, tok);
                if (!m) {
                    printf("info string illegal move token ignored: %.*s\n", (int)tok.size(), tok.data());
                    fflush(stdout);
                    break;
                }
                applyMove(gamePos, m); gamePly++;
            }
        } else if (cmd == "go") {
            stopSearch();
            long long wt = -1, bt = -1, wi = 0, bi = 0, mt = -1, nodeLim = 0; int mtg = 0, depth = 0, mateLim = 0;
            bool inf = false, hasDepth = false, hasMt = false, ponder = false; // F8: `go ponder`
            bool hasWt = false, hasBt = false;
            searchMovesN = 0; // per-go state (previous thread joined by stopSearch() above)
            bool inSearchMoves = false;
            string_view tok;
            // Section 7 robust value reads: a missing/non-numeric value yields 0
            // (prompt legal bestmove via the floors below) instead of leaving the
            // sentinel -1 in place, which previously meant "unlimited" and hung.
            auto getLL = [&](long long &v) { if (!parseLL(nextTok(line, pos), v)) v = 0; };
            auto getInt = [&](int &v) { long long t; if (parseLL(nextTok(line, pos), t)) v = (int)max(-1000000LL, min(1000000LL, t)); else v = 0; };
            // `searchmoves` collection (SF convention): after the keyword, every
            // token up to the next recognized go keyword (or end of line) is a
            // candidate move. Recognized keywords end the list wherever they
            // appear, so `go searchmoves e2e4 depth 10` == `go depth 10
            // searchmoves e2e4`. A candidate token that does not parse as a
            // legal move of the root position (illegal move, garbage, stray
            // number) is silently ignored and collection continues; duplicates
            // collapse. Promotions match exactly (parseMove compares moveStr,
            // incl. the promo letter, against generated legal moves).
            auto isGoKeyword = [](string_view t) {
                return t == "wtime" || t == "btime" || t == "winc" || t == "binc" || t == "movetime" ||
                       t == "movestogo" || t == "depth" || t == "nodes" || t == "mate" ||
                       t == "infinite" || t == "ponder" || t == "searchmoves";
            };
            while (!(tok = nextTok(line, pos)).empty()) {
                if (inSearchMoves && !isGoKeyword(tok)) {
                    int m = parseMove(gamePos, tok);
                    if (m && searchMovesN < MAXGENMOVES && !moveInSet(m, searchMovesMoves, searchMovesN)) searchMovesMoves[searchMovesN++] = m;
                    continue;
                }
                inSearchMoves = false; // a keyword (or plain token outside a list) ends collection
                if (tok == "wtime") { getLL(wt); hasWt = true; } else if (tok == "btime") { getLL(bt); hasBt = true; } else if (tok == "winc") getLL(wi);
                else if (tok == "binc") getLL(bi); else if (tok == "movetime") { getLL(mt); hasMt = true; }
                else if (tok == "movestogo") getInt(mtg);
                else if (tok == "depth") { getInt(depth); hasDepth = true; }
                else if (tok == "nodes") getLL(nodeLim); else if (tok == "mate") getInt(mateLim);
                else if (tok == "infinite") inf = true;
                else if (tok == "ponder") ponder = true; // F8
                else if (tok == "searchmoves") inSearchMoves = true;
            }
            if (mt < 0) mt = 0;
            if (mtg < 0) mtg = 0;
            if (nodeLim < 0) nodeLim = 0;
            if (mateLim < 0) mateLim = 0;
            // Audit A: clamp clock magnitudes before soft/hard arithmetic below
            // (tEff*2, softMs*4, inc*3/4 overflowed signed 64-bit at LLMAX-scale
            // wtime/winc input -- UBSan abort). 1e12 ms (~31 years) is beyond
            // any real clock; searched behaviour for sane values is unchanged.
            if (hasWt) wt = max(0LL, min(1000000000000LL, wt));
            if (hasBt) bt = max(0LL, min(1000000000000LL, bt));
            wi = max(0LL, min(1000000000000LL, wi)); bi = max(0LL, min(1000000000000LL, bi));
            mt = min(mt, 1000000000000LL);
            maxDepth = hasDepth ? max(1, min(128, depth)) : 64; // S7: depth -1/0 -> 1 (searched), huge -> 128
            if (mateLim > 0) maxDepth = min(maxDepth, max(1, min(128, 2 * mateLim))); // S7: mate-in-N needs <=2N plies
            nodeLimit = nodeLim;
            softMs = hardMs = 1LL << 40;
            tsClockEligible = false; // R26: only the clock branch below (no nodes/mate cap) may set it
            savedPonderSoft = savedPonderHard = 1LL << 40;
            savedPonderTsEligible = false;
            bool hasClock = hasWt || hasBt;
            // A-S10-05: bare `go` (no limits at all) behaves like `go infinite`.
            if (!hasMt && !hasClock && !hasDepth && nodeLim == 0 && mateLim == 0 && !ponder) inf = true;
            auto computeClock = [&](long long &outSoft, long long &outHard, bool &outTsEligible) {
                long long t = gamePos.side == WHITE ? (hasWt ? wt : 1000) : (hasBt ? bt : 1000);
                long long inc = gamePos.side == WHITE ? wi : bi;
                long long tEff = max(0LL, t - optMoveOverhead); // usable budget after latency reserve
                if (mtg == 1) {
                    // A-S7-04: movestogo == 1 should use most of the remaining clock.
                    outSoft = tEff * 4 / 5;
                    outHard = max(outSoft, tEff * 9 / 10);
                } else {
                    long long div;
                    if (mtg) div = min(mtg, 40);
                    else if (optPhaseTime) {
                        int ph = min(24, (int)gamePos.phase);
                        long long baseDiv = (inc == 0) ? optTimeDivSD : optTimeDiv;
                        div = max(10LL, baseDiv * (26 + ph) / 50);
                    } else {
                        div = optTimeDiv;
                    }
                    outSoft = tEff / div + inc * 3 / 4;
                    // A-S7-05: allow larger share when t < inc (large-increment TC).
                    long long softCap = (t < inc) ? (tEff * 2 / 3) : (tEff / 3);
                    outSoft = min(outSoft, softCap);
                    if (optPhaseTime && inc == 0 && !mtg) outHard = min(outSoft * 3, tEff / 5);
                    else outHard = min(outSoft * 4, (t < inc) ? (tEff * 4 / 5) : (tEff * 2 / 5));
                }
                outHard = max(outHard, 5LL); outSoft = min(outSoft, outHard);
                if (outSoft < 1) outSoft = 1;
                if (tEff < 5) outSoft = outHard = max(1LL, min(5LL, tEff)); // low-time floor, capped at remaining clock (tEff=0 -> 1ms)
                outTsEligible = (nodeLim == 0 && mateLim == 0); // R26: factors only on pure clock go (soft<hard gate in think() excludes the 5 ms floor case)
            };
            if (hasMt) {
                long long mtBudget = max(1LL, mt - optMoveOverhead);
                if (ponder) { savedPonderSoft = savedPonderHard = mtBudget; }
                else { softMs = hardMs = mtBudget; }
            } else if (!inf && !hasDepth && hasClock) {
                if (ponder) computeClock(savedPonderSoft, savedPonderHard, savedPonderTsEligible); // F8: ponder searches infinite-style until ponderhit switches to saved clock
                else computeClock(softMs, hardMs, tsClockEligible);
            }
            long long bookTcMs = 0;
            if (hasMt) bookTcMs = mt * 40;
            else if (hasClock) {
                long long t = gamePos.side == WHITE ? (hasWt ? wt : 1000) : (hasBt ? bt : 1000);
                long long inc = gamePos.side == WHITE ? wi : bi;
                long long estTc = mtg > 0 ? (t * 40 / min(mtg, 40)) : (t + 40 * inc);
                if (initialBookTcMs <= 0) initialBookTcMs = estTc;
                bookTcMs = initialBookTcMs;
            }
            int goBookMaxPly = bookMaxPlyForTc(bookTcMs);
            Pos root = gamePos;
            // Phase 3: instant stages run ONLY on a normal timed go -- movetime
            // or clock-based, and never infinite/ponder/depth/nodes/mate-limited
            // (nodes/mateLim excluded even if combined with a clock, per spec).
            bool normalTimedGo = !inf && !ponder && !hasDepth && nodeLim == 0 && mateLim == 0 && (hasMt || hasClock);
            // Syzygy root DTZ probe (Phase 2), PRESERVED for every non-ponder
            // go the instant chain does not handle (depth/nodes/mate/infinite,
            // and timed go with InstantMoves=0) -- syzygy's standalone gating
            // (!ponder; eligibility inside tbProbeRoot). The two sites are
            // mutually exclusive (one probe per go): normalTimedGo &&
            // InstantMoves=1 probes at instant stage 4 inside the thread
            // (tbDecisiveMove, after stages 1-3). Bench/perft never reach
            // here and tbEnabled is false by default.
            // InstantMoves=0 on a timed go: stage 4 must NOT instant-play, so
            // a kind-1 (WIN/LOSS) hit becomes a 1-move root filter and search
            // still runs; kind-2 filters apply unchanged (a search
            // restriction, not an instant play). On non-timed go the original
            // syzygy behaviour is kept verbatim (kind 1 instant-plays).
            rootFilterN = 0;
            bool tbInstant = false;
            // A-S9-01: decouple OwnBook=1 from InstantMoves=0 on normal timed go.
            if (normalTimedGo && !optInstantMoves && optOwnBook) {
                int bm = bookProbeMove(gamePos, goBookMaxPly);
                if (bm && searchMovesAllows(bm)) {
                    printf("info string book move %s\n", moveStr(bm).c_str());
                    printf("info depth 0 score cp 0 nodes 0 time 0 pv %s\n", moveStr(bm).c_str());
                    printf("bestmove %s\n", moveStr(bm).c_str());
                    fflush(stdout);
                    tbInstant = true;
                }
            }
            if (!tbInstant && !ponder && !(normalTimedGo && optInstantMoves)) {
                TbRootResult tbr;
                if (tbProbeRoot(gamePos, tbr)) {
                    if (tbr.kind == 1 && normalTimedGo) { // InstantMoves=0 timed: filter, do not instant-play
                        int tm = tbr.move; installRootFilter(&tm, 1); // ∩ searchmoves (searchmoves wins if disjoint)
                        printf("info string Syzygy root probe: wdl %d dtz %d filtered root moves %d\n", tbr.wdl, tbr.dtz, rootFilterN);
                        fflush(stdout);
                    } else if (tbr.kind == 1 && searchMovesAllows(tbr.move)) {
                        int tbSc = (tbr.wdl == TB_WDL_WIN || tbr.wdl == TB_WDL_CURSED_WIN) ? TB_SCORE_BASE
                                 : (tbr.wdl == TB_WDL_LOSS || tbr.wdl == TB_WDL_BLESSED_LOSS) ? -TB_SCORE_BASE : 0;
                        printf("info string Syzygy root probe: wdl %d dtz %d move %s\n", tbr.wdl, tbr.dtz, moveStr(tbr.move).c_str());
                        printf("info depth 0 score cp %d nodes 0 time 0 pv %s\n", tbSc, moveStr(tbr.move).c_str());
                        printf("bestmove %s\n", moveStr(tbr.move).c_str());
                        fflush(stdout);
                        tbInstant = true;
                    } else if (tbr.kind == 1) { // TB move excluded by searchmoves: restricted search instead of instant play
                        int tm = tbr.move; installRootFilter(&tm, 1);
                        printf("info string Syzygy root probe: wdl %d dtz %d filtered root moves %d\n", tbr.wdl, tbr.dtz, rootFilterN);
                        fflush(stdout);
                    } else if (tbr.kind == 2) {
                        installRootFilter(tbr.filter, tbr.filterN); // ∩ searchmoves (searchmoves wins if disjoint)
                        printf("info string Syzygy root probe: wdl %d dtz %d filtered root moves %d\n", tbr.wdl, tbr.dtz, rootFilterN);
                        fflush(stdout);
                    }
                }
            }
            // No TB filter installed above (TB off/miss, ponder, or instant-chain
            // go): the searchmoves set alone becomes the root filter. No-op when
            // both are empty. (tbInstant played in-handler: no thread, skip.)
            if (!tbInstant && rootFilterN == 0) installRootFilter(nullptr, 0);
            if (!tbInstant) {
            stopFlag = false; // S7: clear HERE, before spawn (think() must not clear -- immediate-stop race)
            ponderRelease = false; // F8: reset HERE, before spawn; the previous thread was joined by stopSearch() at go entry, so it can no longer touch this flag
            ponderHitFlag.store(false, memory_order_relaxed);
            ponderActive.store(ponder, memory_order_release);
            searchThread = thread([root, ponder, inf, normalTimedGo, goBookMaxPly]() mutable {
                bindPawnTT(mainTD.pawnTT); // fix 0xC0000005 crash: bind pawnTT on fresh UCI search thread
                bool stageActive = normalTimedGo && optInstantMoves != 0;
                int instantMove = 0, instantMateMoves = 0; bool instantIsMate = false;
                if (stageActive) instantMove = instantProbeMove(root, instantMateMoves, instantIsMate, goBookMaxPly);
                int m;
                if (instantMove) {
                    // Instant hit: spec info line with nodes 0, then bestmove below; think() skipped.
                    // Book hits ALSO emit `info string book move ...` first, so
                    // the book origin is unambiguous to GUIs/logs (the depth-0
                    // line alone cannot distinguish stage 3 from stages 1/5).
                    if (instantBookHit) printf("info string book move %s\n", moveStr(instantMove).c_str());
                    if (instantIsMate) printf("info depth 0 score mate %d nodes 0 time 0 pv %s\n", instantMateMoves, moveStr(instantMove).c_str());
                    else if (tbInstantHit) printf("info depth 0 score cp %d nodes 0 time 0 pv %s\n", tbInstantScore, moveStr(instantMove).c_str());
                    else printf("info depth 0 score cp 0 nodes 0 time 0 pv %s\n", moveStr(instantMove).c_str());
                    fflush(stdout);
                    m = instantMove; nodes = 0; pvLen[0] = 0; lastCompletedPVLen = 0;
                    thinkScore = instantIsMate ? MATE - (2 * instantMateMoves - 1) : (tbInstantHit ? tbInstantScore : 0);
                    rootFilterN = 0; searchMovesN = 0; // go done; drop filters (next go resets regardless)
                } else {
                    instantStageActive = stageActive; // Phase 3 stage-7 gate: UCI timed thread only
                    if (ponder) { pvLen[0] = 0; lastCompletedPVLen = 0; } // F8: drop any stale PV so a short-circuit think() cannot leak a previous search's ponder move
                    m = think(root);
                    instantStageActive = false;
                    rootFilterN = 0; searchMovesN = 0; // search done; drop the root filter (handler's, stage-4's or searchmoves) before reporting
                }
                if (ponder || inf) {
                    // F8/Audit A: a bounded ponder search may finish long before ponderhit --
                    // wait, do not print. Same for `go infinite` (Stockfish UCI docs: infinite
                    // means "search until stop; won't exit without being told", even on an
                    // early mate/trivial finish -- previously think()'s mate break or
                    // single-legal shortcut emitted a premature bestmove). stopSearch() and
                    // ponderhit set ponderRelease before notifying ponderCv, so this cannot deadlock.
                    if (!ponderRelease.load()) {
                        unique_lock<mutex> lk(ponderMtx);
                        ponderCv.wait(lk, [] { return ponderRelease.load(); });
                    }
                }
                ponderActive.store(false, memory_order_relaxed);
                int pm = 0;
                if ((ponder || (optPonder && !inf)) && m && lastCompletedPVLen >= 2 && lastCompletedPV[0] == m) {
                    Pos after = root;
                    if (makeMove(after, m)) { int cand = lastCompletedPV[1]; if (cand && makeMove(after, cand)) pm = cand; }
                }
                if (pm) printf("bestmove %s ponder %s\n", moveStr(m).c_str(), moveStr(pm).c_str());
                else printf("bestmove %s\n", m ? moveStr(m).c_str() : "0000");
                fflush(stdout);
            });
            } // /if (!tbInstant)
        } else if (cmd == "ponderhit") {
            if (ponderActive.load(memory_order_acquire)) {
                ponderHitTimeNs.store(chrono::duration_cast<chrono::nanoseconds>(chrono::steady_clock::now().time_since_epoch()).count(), memory_order_relaxed);
                ponderHitFlag.store(true, memory_order_release);
                ponderActive.store(false, memory_order_relaxed);
                {
                    lock_guard<mutex> lk(ponderMtx);
                    ponderRelease = true;
                }
                ponderCv.notify_all();
            }
        } else if (cmd == "stop") { stopSearch();
        } else if (cmd == "quit") { stopSearch(); break;
        } else if (cmd == "d") { printBoard(gamePos); }
        fflush(stdout);
    }
    stopSearch();
}
