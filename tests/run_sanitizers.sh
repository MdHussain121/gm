#!/usr/bin/env bash
# Standalone sanitizer commands for the GM engine (gm.cpp at repo root / parent of tests/).
# On the Section-2 host (Windows, MinGW g++ 16.2 + LLVM 22.1.4 + VS2022 BuildTools):
#   * MinGW g++ ASan/UBSan/TSan: LINK FAILS (cannot find -lasan/-lubsan/-ltsan) - measured.
#   * Clang (windows-msvc target) ASan+UBSan: BUILDS AND RUNS - measured (see run_tests.py
#     sanitizers suite, which also copies clang_rt.asan_dynamic-*.dll next to the exe).
#   * Clang TSan/MSan on windows-msvc: "unsupported option" - measured.
# This bash version is for Linux/WSL/macOS hosts where sanitizer runtimes usually exist.
# Usage (from repo root):  bash tests/run_sanitizers.sh
set -u
cd "$(dirname "$0")/.." || exit 1
mkdir -p tests/bin tests/results/logs
CXX="${CXX:-g++}"

echo "== compiler =="; "$CXX" --version | head -1

echo "== ASan+UBSan build (g++) =="
"$CXX" -O1 -g -std=c++17 -fsanitize=address,undefined -fno-sanitize-recover=all \
  -o tests/bin/gm_asanubsan gm.cpp 2>&1 | tee tests/results/logs/asan_build.log
if [ -x tests/bin/gm_asanubsan ]; then
  echo "== clean run: perft 4 (expect 197281, no diagnostics) =="
  tests/bin/gm_asanubsan perft 4 "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
  echo "== clean run: histKeys guard, 2100-ply knight-shuffle move list (F6: fixed by S7, expect rc=0 and no diagnostics) =="
  python3 -c "
import subprocess
moves=' '.join(['g1f3','g8f6','f3g1','f6g8'][i%4] for i in range(2100))
r=subprocess.run(['tests/bin/gm_asanubsan'],input=f'position startpos moves {moves}\nquit\n',capture_output=True,text=True,timeout=60)
print('rc',r.returncode); print((r.stderr or '')[:1500])
"
  echo "== detection 2: phantom castling, king not on e1 (bug#4/F4, expect UBSan index 12 out of bounds at src/position.h:15 delPiece) =="
  tests/bin/gm_asanubsan perft 2 "4k3/8/8/8/8/8/4K3/7R w K - 0 1" 2>&1 | head -20
  echo "== detection 3: no-king search, ctz(0) (bug#3) =="
  printf 'position fen 8/8/8/8/8/8/8/Q7 w - - 0 1\ngo depth 1\n' | timeout 30 tests/bin/gm_asanubsan 2>&1 | head -20
  echo "== detection 4: invalid ep z9, shift >= 64 (bug#3, UBSan) =="
  tests/bin/gm_asanubsan perft 2 "4k3/8/8/3Pp3/8/8/8/4K2k w - z9 0 1" 2>&1 | head -10
fi

echo "== TSan build attempt (Linux/WSL only; unsupported on windows-msvc) =="
"$CXX" -O1 -g -std=c++17 -fsanitize=thread -o tests/bin/gm_tsan gm.cpp 2>&1 | tee tests/results/logs/tsan_build.log
if [ -x tests/bin/gm_tsan ]; then
  printf 'position startpos\ngo depth 4\n' | timeout 60 tests/bin/gm_tsan 2>&1 | tee tests/results/logs/tsan_run.log | head -60
  echo "(review tsan_run.log for WARNING: ThreadSanitizer reports; see run_tests.py for the predicted analysis)"
fi

echo "== fallback builds that work anywhere =="
"$CXX" -O0 -g -std=c++17 -D_GLIBCXX_DEBUG -o tests/bin/gm_glibcxx_debug gm.cpp && tests/bin/gm_glibcxx_debug perft 3 "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"
"$CXX" -O2 -std=c++17 -fstack-protector-strong -o tests/bin/gm_stackprotector gm.cpp && tests/bin/gm_stackprotector perft 4
echo "done. Full measured suite (incl. Windows/Clang path): python3 tests/run_tests.py --suites sanitizers"
