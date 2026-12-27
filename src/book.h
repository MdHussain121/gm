#pragma once
// Unity-build header (Section 8): included exactly once, in order, by the root
// gm.cpp translation unit, AFTER position.h (needs Pos/genMoves/makeMove/
// epPlayable) and BEFORE search.h/uci.h. Polyglot opening-book probing.
// The Polyglot key is computed INDEPENDENTLY of the engine Zobrist key (which
// uses zob[]/zCastle/zEp/zSide): Polyglot uses its own Random64 table
// (src/book_random.h, generated from python-chess) and its own conventions,
// mirrored exactly from python-chess `chess.polyglot.ZobristHasher`:
//   pieces: index = 64*((piece_type-1)*2 + colour_pivot) + square, square
//     a1=0..h8=63 (same square numbering as the engine). python-chess
//     occupied_co pivot 0 = Black, 1 = White (chess.BLACK=False=0,
//     chess.WHITE=True=1), and piece_type Pawn=1..King=6, so in engine terms
//     (colour WHITE=0/BLACK=1, pt PAWN=0..KING=5) the block is
//     pt*2 + (colour==WHITE ? 1 : 0).
//   castling: indices 768 (White KS), 769 (White QS), 770 (Black KS),
//     771 (Black QS); hashed only when the right is present AND (mirroring
//     python-chess clean_castling_rights for standard chess) the king is on
//     e1/e8 and the rook on the matching corner square.
//   en passant: index 772+file hashed iff board.ep_square exists AND a
//     side-to-move pawn attacks it PSEUDO-legally -- python-chess source:
//     "only if there's actually a pawn ready to capture it. Legality of the
//     potential capture is irrelevant." This is exactly engine epPlayable()
//     (NOT a legality/pin-checked test, which would mismatch on pinned EP
//     captures; verified against python-chess on the key test set).
//   side to move: index 780 hashed iff WHITE to move (python-chess
//     hash_turn returns array[780] for White, 0 for Black) -- note this is
//     the opposite of the engine's own zSide convention.
// Book file format (Polyglot): 16-byte big-endian entries
// (key u64, move u16, weight u16, learn u32). Move: to bits0-5, from bits6-11,
// promotion bits12-14 (0 none, 1 knight, 2 bishop, 3 rook, 4 queen -- in
// engine mpromo terms promo_part directly). Castling is encoded as the king
// moving to its own rook's square (e1h1 etc.) and is translated back to the
// engine castle move (e1g1) during matching.
#include "book_random.h"
#include <fstream>
#include <filesystem>
#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

// A-S9-03 / A-S8-04: resolve a relative default asset path against the
// executable directory first, falling back to CWD.
static inline string resolveDefaultAssetPath(const string &rel) {
    std::error_code ec;
    string exeDir;
#ifdef _WIN32
    char buf[MAX_PATH];
    DWORD len = GetModuleFileNameA(nullptr, buf, MAX_PATH);
    if (len > 0 && len < MAX_PATH) exeDir = std::filesystem::path(string(buf, len)).parent_path().string();
#else
    auto exePath = std::filesystem::read_symlink("/proc/self/exe", ec);
    if (!ec) exeDir = exePath.parent_path().string();
#endif
    if (!exeDir.empty()) {
        std::filesystem::path cand = std::filesystem::path(exeDir) / rel;
        if (std::filesystem::exists(cand, ec)) return cand.string();
    }
    if (std::filesystem::exists(rel, ec)) return rel;
    return rel;
}

// ---- UCI options (defaults: OwnBook ON, book.bin, weighted mode, ply<=40
// ---- scaled by TC when BookAutoPly=1, weight>=1). Loaded in uciLoop()/playMode()
// ---- only -- never on the bench/perft/divide paths (see gm.cpp), so bench is
// ---- unaffected even when book.bin sits next to the binary.
static int optOwnBook = 1;
static string optBookFile = "book.bin";
static int optBookMode = 1; // 0 = best, 1 = weighted (BookMode combo)
static int optBookMaxPly = 40;
static int optBookMinWeight = 1;
static int optBookAutoPly = 1; // 1 = scale BookMaxPly by TC (capped by optBookMaxPly)

// Game state for book gating, maintained by the UCI position handler and
// ucinewgame (src/uci.h) and by playMode's move counter. gamePly = plies
// played from the game start at the current root; gameIsStandardStart is
// true only for `position startpos` or a FEN exactly equal to START.
static int gamePly = 0;
static bool gameIsStandardStart = true;

static inline U64 polyglotKey(const Pos &p) {
    U64 k = 0;
    for (int pc = 0; pc < 12; pc++) {
        int colour = pc / 6, pt = pc % 6;
        int block = pt * 2 + (colour == WHITE ? 1 : 0); // see header comment
        U64 b = p.bb[pc];
        while (b) { int sq = poplsb(b); k ^= polyglotRandom[64 * block + sq]; }
    }
    if ((p.castle & 1) && p.mb[4] == WHITE * 6 + KING && p.mb[7] == WHITE * 6 + ROOK) k ^= polyglotRandom[768];
    if ((p.castle & 2) && p.mb[4] == WHITE * 6 + KING && p.mb[0] == WHITE * 6 + ROOK) k ^= polyglotRandom[769];
    if ((p.castle & 4) && p.mb[60] == BLACK * 6 + KING && p.mb[63] == BLACK * 6 + ROOK) k ^= polyglotRandom[770];
    if ((p.castle & 8) && p.mb[60] == BLACK * 6 + KING && p.mb[56] == BLACK * 6 + ROOK) k ^= polyglotRandom[771];
    if (epPlayable(p)) k ^= polyglotRandom[772 + (p.ep & 7)];
    if (p.side == WHITE) k ^= polyglotRandom[780];
    return k;
}

struct BookEntry {
    U64 key;
    uint16_t move;
    uint16_t weight;
    uint32_t learn;
};
static vector<BookEntry> bookEntries;
static bool bookLoaded = false;

// B-S7-A1 (A-S9-02): RAII read-only memory mapping for large Polyglot books.
struct BookMapping {
    const unsigned char *base = nullptr;
    const unsigned char *entries = nullptr;
    size_t fileSize = 0;
    size_t count = 0;
#ifdef _WIN32
    HANDLE hFile = INVALID_HANDLE_VALUE;
    HANDLE hMap = nullptr;
#else
    int fd = -1;
#endif
    void close() {
#ifdef _WIN32
        if (base) { UnmapViewOfFile(base); base = nullptr; }
        if (hMap) { CloseHandle(hMap); hMap = nullptr; }
        if (hFile != INVALID_HANDLE_VALUE) { CloseHandle(hFile); hFile = INVALID_HANDLE_VALUE; }
#else
        if (base) { munmap(const_cast<unsigned char *>(base), fileSize); base = nullptr; }
        if (fd >= 0) { ::close(fd); fd = -1; }
#endif
        entries = nullptr;
        fileSize = 0;
        count = 0;
    }
    ~BookMapping() { close(); }
};
static BookMapping bookMap;

static inline uint16_t bookRd16(const unsigned char *p) { return (uint16_t)((p[0] << 8) | p[1]); }
static inline uint32_t bookRd32(const unsigned char *p) { return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | (uint32_t)p[3]; }
static inline uint64_t bookRd64(const unsigned char *p) {
    uint64_t v = 0;
    for (int i = 0; i < 8; i++) v = (v << 8) | p[i];
    return v;
}

static bool bookTryMmap(const string &loadPath) {
    bookMap.close();
#ifdef _WIN32
    HANDLE hFile = CreateFileA(loadPath.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (hFile == INVALID_HANDLE_VALUE) return false;
    LARGE_INTEGER li{};
    if (!GetFileSizeEx(hFile, &li) || li.QuadPart < 65536 || (li.QuadPart % 16) != 0) {
        CloseHandle(hFile);
        return false;
    }
    size_t sz = (size_t)li.QuadPart;
    HANDLE hMap = CreateFileMappingA(hFile, nullptr, PAGE_READONLY, 0, 0, nullptr);
    if (!hMap) { CloseHandle(hFile); return false; }
    const unsigned char *base = (const unsigned char *)MapViewOfFile(hMap, FILE_MAP_READ, 0, 0, 0);
    if (!base) { CloseHandle(hMap); CloseHandle(hFile); return false; }
    bookMap.hFile = hFile;
    bookMap.hMap = hMap;
    bookMap.base = base;
    bookMap.fileSize = sz;
#else
    int fd = ::open(loadPath.c_str(), O_RDONLY);
    if (fd < 0) return false;
    struct stat st{};
    if (fstat(fd, &st) != 0 || st.st_size < 65536 || (st.st_size % 16) != 0) {
        ::close(fd);
        return false;
    }
    size_t sz = (size_t)st.st_size;
    void *p = mmap(nullptr, sz, PROT_READ, MAP_PRIVATE, fd, 0);
    if (p == MAP_FAILED) { ::close(fd); return false; }
    bookMap.fd = fd;
    bookMap.base = (const unsigned char *)p;
    bookMap.fileSize = sz;
#endif
    size_t total = sz / 16;
    size_t start = 0;
    while (start < total && bookRd64(bookMap.base + start * 16) == 0) start++;
    if (start >= total) { bookMap.close(); return false; }
    size_t n = total - start;
    const unsigned char *ents = bookMap.base + start * 16;
    // Fast sortedness check (sample + boundaries) without faulting all pages.
    auto checkSortedPair = [&](size_t i) -> bool {
        U64 k0 = bookRd64(ents + i * 16);
        U64 k1 = bookRd64(ents + (i + 1) * 16);
        return k0 != 0 && k1 != 0 && k0 <= k1;
    };
    bool ok = true;
    size_t edge = min<size_t>(n > 1 ? n - 1 : 0, 64);
    for (size_t i = 0; i < edge && ok; i++) ok = checkSortedPair(i);
    for (size_t i = (n > edge + 1 ? n - 1 - edge : 0); i + 1 < n && ok; i++) ok = checkSortedPair(i);
    if (ok && n > 256) {
        size_t step = n / 128;
        for (size_t i = step; i + 1 < n && ok; i += step) ok = checkSortedPair(i);
    }
    if (!ok) { bookMap.close(); return false; }
    bookMap.entries = ents;
    bookMap.count = n;
    return true;
}

// (Re)load the book from optBookFile. Caller discipline: update
// optOwnBook/optBookFile and stopSearch() first when called from setoption
// (no search is running while loading; file IO only). Always prints a UCI
// info line; any failure leaves the book disabled (bookLoaded=false) and the
// engine fully functional. Entries are sorted by (key, move) defensively
// (the builder guarantees key order; probing uses equal_range).
static void bookLoad() {
    bookMap.close();
    vector<BookEntry>().swap(bookEntries);
    bookLoaded = false;
    if (!optOwnBook) {
        printf("info string OwnBook off: opening book disabled\n");
        fflush(stdout);
        return;
    }
    try {
    string loadPath = optBookFile;
    std::error_code ec;
    if (!std::filesystem::exists(loadPath, ec) && !std::filesystem::path(loadPath).is_absolute()) {
        loadPath = resolveDefaultAssetPath(loadPath);
    }
    if (bookTryMmap(loadPath)) {
        bookLoaded = true;
        printf("info string OwnBook: mapped %zu entries from '%s'\n", bookMap.count, optBookFile.c_str());
        fflush(stdout);
        return;
    }
    ifstream in(loadPath, ios::binary | ios::ate);
    if (!in) {
        printf("info string OwnBook: cannot open book file '%s' (book disabled)\n", loadPath.c_str());
        fflush(stdout);
        return;
    }
    streamoff sz = in.tellg();
    if (sz <= 0 || sz % 16 != 0) {
        printf("info string OwnBook: invalid book file '%s' size %lld (not a multiple of 16 or empty; book disabled)\n",
               optBookFile.c_str(), (long long)sz);
        fflush(stdout);
        return;
    }
    in.seekg(0);
    size_t n = (size_t)sz / 16;
    bookEntries.reserve(n);
    const size_t CHUNK_ENTRIES = 4096;
    unsigned char buf[CHUNK_ENTRIES * 16];
    bool sorted = true;
    BookEntry prev{0, 0, 0, 0};
    size_t rem = n;
    while (rem > 0) {
        size_t take = min(rem, CHUNK_ENTRIES);
        if (!in.read((char *)buf, (streamsize)(take * 16))) {
            vector<BookEntry>().swap(bookEntries);
            printf("info string OwnBook: failed to read book file '%s' (book disabled)\n", optBookFile.c_str());
            fflush(stdout);
            return;
        }
        for (size_t i = 0; i < take; i++) {
            const unsigned char *e = buf + i * 16;
            BookEntry ent{bookRd64(e), bookRd16(e + 8), bookRd16(e + 10), bookRd32(e + 12)};
            // Skip key==0 pseudo-entries: Cerebellum files start with a 96-byte
            // text signature block (@PG@ ... "Created by Polyglot.") occupying
            // the first six 16-byte slots; no reachable position hashes to 0,
            // and their move/weight fields are text bytes, not moves.
            if (ent.key == 0) continue;
            if (!bookEntries.empty() && (ent.key < prev.key || (ent.key == prev.key && ent.move < prev.move))) sorted = false;
            prev = ent;
            bookEntries.push_back(ent);
        }
        rem -= take;
    }
    if (!sorted) {
        sort(bookEntries.begin(), bookEntries.end(), [](const BookEntry &a, const BookEntry &b) {
            return a.key != b.key ? a.key < b.key : a.move < b.move;
        });
    }
    bookLoaded = true;
    printf("info string OwnBook: loaded %zu entries from '%s'\n", bookEntries.size(), optBookFile.c_str());
    fflush(stdout);
    } catch (...) {
        vector<BookEntry>().swap(bookEntries);
        bookLoaded = false;
        printf("info string OwnBook: exception loading book file '%s' (book disabled)\n", optBookFile.c_str());
        fflush(stdout);
    }
}

// Match a raw Polyglot move against the legal moves of p (genMoves +
// makeMove legality on a copy, like parseMove). Handles promotions
// (promo_part == engine mpromo) and castling (king->rook square encoding).
// Returns the engine move int, or 0 if illegal/absent.
static int bookMatchMove(const Pos &p, uint16_t raw) {
    int to = raw & 0x3f;
    int from = (raw >> 6) & 0x3f;
    int promo = (raw >> 12) & 0x7;
    int castleTo = -1;
    if (!promo) { // Polyglot castling: king captures its own rook.
        if (from == 4 && to == 7) castleTo = 6;
        else if (from == 4 && to == 0) castleTo = 2;
        else if (from == 60 && to == 63) castleTo = 62;
        else if (from == 60 && to == 56) castleTo = 58;
    }
    int mv[MAXGENMOVES], n = genMoves(p, mv, false);
    for (int i = 0; i < n; i++) {
        if (mfrom(mv[i]) != from || mpromo(mv[i]) != promo) continue;
        if (mto(mv[i]) != to && !(castleTo >= 0 && mto(mv[i]) == castleTo && (mv[i] & CASF))) continue;
        Pos q = p;
        if (makeMove(q, mv[i])) return mv[i];
    }
    return 0;
}

static U64 bookRngCounter = 0;
// Core probe. Caller has established the context gates appropriate to its
// path (UCI instant stage: standard-start + ply via bookGame* globals taken
// as parameters here; console play passes its own). Returns an engine move
// or 0 (no hit / filtered out / all entries illegal). Ply gate:
// ply <= BookMaxPly, with BookMaxPly==0 meaning "book off" (the spec's
// BookMaxPly=0 smoke expects a search at the startpos root, ply 0).
//   best (optBookMode==0): highest weight among legal entries with
//     weight >= optBookMinWeight; ties broken by smallest raw move encoding
//     (deterministic; no eval is available pre-search).
//   weighted: random choice proportional to weight among those entries,
//     seeded from steady-clock nanoseconds ^ key ^ a call counter, so
//     repeated probes of the same position (weighted mode) vary.
static inline int bookMaxPlyForTc(long long tcMs) {
    if (optBookMaxPly <= 0) return 0;
    if (!optBookAutoPly || tcMs <= 0) return optBookMaxPly;
    if (tcMs <= 20000) return min(optBookMaxPly, 40);
    if (tcMs <= 120000) return min(optBookMaxPly, 28);
    return min(optBookMaxPly, 20);
}

static int bookProbeMoveEx(const Pos &p, int ply, bool isStandardStart, int maxPlyOverride = -1) {
    if (!optOwnBook || !bookLoaded || (bookMap.count == 0 && bookEntries.empty())) return 0;
    if (!isStandardStart) return 0;
    int maxPly = (maxPlyOverride >= 0) ? maxPlyOverride : optBookMaxPly;
    if (maxPly <= 0 || ply < 0 || ply > maxPly) return 0;
    U64 key = polyglotKey(p);
    struct Cand { int move; int weight; uint16_t raw; };
    vector<Cand> cands;
    if (bookMap.count > 0) {
        size_t lo = 0, hi = bookMap.count;
        while (lo < hi) {
            size_t mid = lo + (hi - lo) / 2;
            if (bookRd64(bookMap.entries + mid * 16) < key) lo = mid + 1;
            else hi = mid;
        }
        for (size_t i = lo; i < bookMap.count; i++) {
            const unsigned char *e = bookMap.entries + i * 16;
            if (bookRd64(e) != key) break;
            uint16_t w = bookRd16(e + 10);
            if ((int)w < optBookMinWeight) continue;
            uint16_t raw = bookRd16(e + 8);
            int em = bookMatchMove(p, raw);
            if (!em) continue;
            cands.push_back(Cand{em, (int)w, raw});
        }
    } else {
        BookEntry probe{key, 0, 0, 0};
        auto range = equal_range(bookEntries.begin(), bookEntries.end(), probe,
                                 [](const BookEntry &a, const BookEntry &b) { return a.key < b.key; });
        for (auto it = range.first; it != range.second; ++it) {
            if ((int)it->weight < optBookMinWeight) continue;
            int em = bookMatchMove(p, it->move);
            if (!em) continue;
            cands.push_back(Cand{em, (int)it->weight, it->move});
        }
    }
    if (cands.empty()) return 0;
    if (optBookMode == 1) { // weighted
        long long total = 0;
        for (auto &c : cands) total += c.weight;
        if (total <= 0) return 0;
        U64 z = (U64)chrono::steady_clock::now().time_since_epoch().count()
                ^ (key + 0x9E3779B97F4A7C15ULL * (++bookRngCounter + 1));
        // A-S9-09: lightweight splitmix64 step instead of 2.5 KB mt19937_64.
        z += 0x9E3779B97F4A7C15ULL;
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
        z = z ^ (z >> 31);
        long long pick = (long long)(z % (U64)total);
        long long acc = 0;
        for (auto &c : cands) { acc += c.weight; if (pick < acc) return c.move; }
        return cands.back().move;
    }
    // best: max weight, tie -> smallest raw move encoding
    size_t best = 0;
    for (size_t i = 1; i < cands.size(); i++)
        if (cands[i].weight > cands[best].weight ||
            (cands[i].weight == cands[best].weight && cands[i].raw < cands[best].raw))
            best = i;
    return cands[best].move;
}
