# Standalone sanitizer commands for the GM engine on Windows (PowerShell).
# Measured on the Section-2 host:
#   * MinGW g++ 16.2 ASan/UBSan/TSan: link fails (cannot find -lasan/-lubsan/-ltsan).
#   * Clang 22.1.4 at C:\Program Files\LLVM\bin\clang++.exe (NOT on PATH), windows-msvc
#     target, VS2022 BuildTools STL under C:\Program Files (x86)\Microsoft Visual Studio\2022:
#     ASan+UBSan builds and runs; copy clang_rt.asan_dynamic-x86_64.dll beside the exe.
#   * Clang TSan/MSan on windows-msvc: unsupported option.
# Usage (from repo root):  powershell -ExecutionPolicy Bypass -File tests\run_sanitizers.ps1
$ErrorActionPreference = "Continue"
$Clang = "C:\Program Files\LLVM\bin\clang++.exe"
if (-not (Test-Path $Clang)) { $Clang = (Get-Command clang++ -ErrorAction SilentlyContinue).Source }
Write-Host "== GCC attempts (expected link failure: sanitizer libs missing in MinGW g++ 16.2) =="
g++ -O1 -std=c++17 "-fsanitize=address,undefined" -o tests\bin\gm_asan_gcc.exe gm.cpp src\fathom\tbprobe.c -Isrc\fathom -DTB_NO_HW_POP_COUNT
g++ -O1 -std=c++17 -fsanitize=thread -o tests\bin\gm_tsan_gcc.exe gm.cpp src\fathom\tbprobe.c -Isrc\fathom -DTB_NO_HW_POP_COUNT
Write-Host "== Clang TSan attempt (expected: unsupported option for target x86_64-pc-windows-msvc) =="
& $Clang -O1 -std=c++17 -fsanitize=thread -o tests\bin\gm_tsan_clang.exe gm.cpp src\fathom\tbprobe.c -Isrc\fathom -DTB_NO_HW_POP_COUNT
Write-Host "== Clang ASan+UBSan build =="
& $Clang -O1 -std=c++17 "-fsanitize=address,undefined" -o tests\bin\gm_asanubsan_clang.exe gm.cpp src\fathom\tbprobe.c -Isrc\fathom -DTB_NO_HW_POP_COUNT
$dll = Get-ChildItem "C:\Program Files\LLVM\lib\clang\*\lib\windows\clang_rt.asan_dynamic-*.dll" | Select-Object -First 1
if ($dll) { Copy-Item $dll.FullName tests\bin\ -Force; Write-Host "copied ASan runtime: $($dll.Name)" }
Write-Host "== clean run (expect perft = 197281, no diagnostics) =="
.\tests\bin\gm_asanubsan_clang.exe perft 4
Write-Host "== detection: phantom castling OOB (expect UBSan index 12 out of bounds) =="
.\tests\bin\gm_asanubsan_clang.exe perft 2 "4k3/8/8/8/8/8/4K3/7R w K - 0 1"
Write-Host "== detection: invalid ep z9 (expect UBSan shift exponent 89) =="
.\tests\bin\gm_asanubsan_clang.exe perft 2 "4k3/8/8/3Pp3/8/8/8/4K2k w - z9 0 1"
Write-Host "== fallback builds =="
g++ -O0 -g -std=c++17 -D_GLIBCXX_DEBUG -o tests\bin\gm_glibcxx_debug.exe gm.cpp src\fathom\tbprobe.c -Isrc\fathom -DTB_NO_HW_POP_COUNT; .\tests\bin\gm_glibcxx_debug.exe perft 3 "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"
g++ -O2 -std=c++17 -fstack-protector-strong -o tests\bin\gm_stackprotector.exe gm.cpp src\fathom\tbprobe.c -Isrc\fathom -DTB_NO_HW_POP_COUNT; .\tests\bin\gm_stackprotector.exe perft 4
Write-Host "done. Detection for histKeys overflow (2100 plies) and no-king ctz(0) is scripted in tests\run_tests.py (sanitizers suite)."
