// TEST-ONLY white-box harness for Syzygy conversion (Phase 2).
// Includes gm.cpp with main renamed (repo white-box pattern), links Fathom.
// stdin: line1 = SyzygyPath, then one FEN per line.
// stdout:  "info string ..." from tbSetPath, then per FEN:
//   RES <wdlImpl 0/2/4 or -1 miss> <rootWdl or -1> <rootDtz or -1> <move|filter:m1,m2|-> 
// Build (see tests/tb_test.py): g++ tests/tb_harness.cpp src/fathom/tbprobe.c
#define main gm_unused_main
#include "../gm.cpp"
#undef main
#include <iostream>
int main() {
    initAll();
    string path;
    if (!getline(cin, path)) return 1;
    tbSetPath(path);
    string fen;
    while (getline(cin, fen)) {
        if (fen.empty()) continue;
        Pos p; setFen(p, fen);
        int score = 0;
        bool hit = tbProbeWdl(p, score);
        int wdl = hit ? (score > 0 ? 4 : score < 0 ? 0 : 2) : -1;
        TbRootResult rr;
        int rootWdl = -1, rootDtz = -1;
        string rm = "-";
        if (tbProbeRoot(p, rr)) {
            rootWdl = rr.wdl; rootDtz = rr.dtz;
            if (rr.kind == 1) rm = moveStr(rr.move);
            else if (rr.kind == 2) {
                rm = "filter:";
                for (int i = 0; i < rr.filterN; i++) { if (i) rm += ","; rm += moveStr(rr.filter[i]); }
            }
        }
        printf("RES %d %d %d %s\n", wdl, rootWdl, rootDtz, rm.c_str());
        fflush(stdout);
    }
    return 0;
}
