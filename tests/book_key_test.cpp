// White-box Polyglot key test for gm.cpp (Phase 1 book-engine).
// Strategy (following tests/zobrist_test.cpp): #include the engine TU with
// main renamed, then for each FEN line in the file named by argv[1] parse it
// with setFen() and print polyglotKey() (src/book.h) as 16-digit hex, one per
// line, in file order. A python-chess driver generates the FEN list
// (random legal playouts incl. en-passant/castling positions + hand-picked
// EP/castling edge FENs), runs this binary, and compares every key against
// chess.polyglot.zobrist_hash. See reports/phase1-book-engine.md.
#define main gm_engine_main_unused
#include "../gm.cpp"
#undef main

int main(int argc, char **argv) {
    initAll();
    if (argc < 2) { fprintf(stderr, "usage: %s <fen-file>\n", argv[0]); return 2; }
    ifstream in(argv[1]);
    if (!in) { fprintf(stderr, "cannot open %s\n", argv[1]); return 2; }
    string line;
    long long n = 0;
    while (getline(in, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (line.empty()) continue;
        Pos p; setFen(p, line);
        printf("%016llx\n", (unsigned long long)polyglotKey(p));
        n++;
    }
    fflush(stdout);
    fprintf(stderr, "book_key_test: %lld positions\n", n);
    return 0;
}
