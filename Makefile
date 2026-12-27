# GM chess engine -- build system (Section 8).
# Portable default: -O3 (no -march). Measured vs the former -O2 default
# (paired pinned measurement on the development host): median 3729 vs
# 3880 ms (-3.9%), paired-median -3.0% ms, 7/8 pairs faster,
# signature-identical.
# Faster measured fixed-CPU build (Section 5: signature-identical):
#   make NATIVE=1        # adds -O3 -march=native
# or override outright:  make CXXFLAGS="-O3 -march=native -std=c++17 -Wall -Wextra"
# NOTE: -march=native binaries are not portable to other CPUs. Do NOT use PGO
#-style profile-generate builds for bench signature comparisons (Section 5).
#
# Targets: all (gm), clean, test, bench, test-quick, release, debug, asan, tsan
# Phase-0 note: there is deliberately NO pgo target. PGO was measured harmful
# here (+11% ms, paired 5/5 slower, report Section 5) -- do not add one that
# implies it is recommended. TSan is likewise unavailable on Windows/MSVC (see
# the tsan target below); ASan+UBSan on Windows needs Clang, not MinGW g++.
# `test` runs the Section-8 behaviour gate (perft+mates). It deliberately does
# NOT run `tests/run_tests.py --quick`: measured here at 122.5 s (>2 min,
# 138 cases incl. fuzz+sanitizers), which exceeds the 2-minute budget for a
# default test target. Use `make test-quick` for the full --quick harness.

CXX      ?= g++
CC       = gcc # plain '=': make's built-in default CC=cc would shadow '?=' (origin default)
CXXFLAGS ?= -O3 -std=c++17 -Wall -Wextra
LDFLAGS  ?= -pthread
# Fathom (vendored, src/fathom/): compiled as a SEPARATE C TU (tbprobe.c has
# its own globals) and linked in. -Isrc/fathom because tbprobe.h includes
# <tbconfig.h> with angle brackets.
TB_SRC   := src/fathom/tbprobe.c
TB_INC   := -Isrc/fathom
TB_OBJ   := tbprobe.o
TB_CFLAGS ?= -O3 -DNDEBUG -std=c99 -Wall

# Optional hardware POPCNT on portable x86-64 builds (do NOT pass on arm64):
#   make POPCNT=1        # adds -mpopcnt to CXXFLAGS/TB_CFLAGS on x86_64 hosts
ifeq ($(POPCNT),1)
  override CXXFLAGS += -mpopcnt
  override TB_CFLAGS += -mpopcnt
endif

ifeq ($(V3),1)
  override CXXFLAGS += -O3 -march=x86-64-v3
  override TB_CFLAGS := -O3 -DNDEBUG -march=x86-64-v3 -std=c99 -Wall
endif

ifeq ($(NATIVE),1)
  override CXXFLAGS += -O3 -march=native
  override TB_CFLAGS := -O3 -DNDEBUG -march=native -std=c99 -Wall
endif

SRC := gm.cpp
HDR := src/types.h src/bitboards.h src/position.h src/syzygy.h src/eval.h src/search.h src/uci.h src/fathom/tbprobe.h src/fathom/tbconfig.h src/book.h src/book_random.h
PY  ?= python3
# On Windows the interpreter is often `python`, not `python3`; override with
# `make PY=python` there (the test harness itself is interpreter-agnostic).

# Sanitizer compiler: MinGW g++ 16.2 cannot link -lasan/-lubsan/-ltsan
# (measured, report Section 5.1); Clang works for ASan+UBSan. On Windows the
# default is the measured LLVM install when present; override for other hosts:
#   mingw32-make asan CLANG="C:\Program Files\LLVM\bin\clang++.exe"
ifeq ($(OS),Windows_NT)
  ifneq ($(wildcard C:/Program\ Files/LLVM/bin/clang++.exe),)
    CLANG ?= C:/Program Files/LLVM/bin/clang++.exe
  else
    CLANG ?= clang++
  endif
else
  CLANG ?= clang++
endif

ifeq ($(OS),Windows_NT)
  EXEEXT := .exe
else
  EXEEXT :=
endif

.PHONY: all clean test test-quick bench release v3 debug asan tsan

all: gm$(EXEEXT)

gm$(EXEEXT): $(SRC) $(HDR) $(TB_SRC)
	$(CC) $(TB_CFLAGS) $(TB_INC) -c $(TB_SRC) -o $(TB_OBJ)
	$(CXX) $(CXXFLAGS) -o $@ $(SRC) $(TB_OBJ) $(LDFLAGS)

clean:
ifeq ($(OS),Windows_NT)
	@for %%f in (gm gm.exe gm_release.exe gm_v3.exe gm_debug.exe gm_asan.exe gm_tsan.exe tbprobe.o tbprobe_asan.o tests\bin\gm.exe) do @if exist "%%f" del /f /q "%%f"
else
	rm -f gm gm.exe gm_release.exe gm_v3.exe gm_debug.exe gm_asan.exe gm_tsan.exe tbprobe.o tbprobe_asan.o tests/bin/gm.exe
endif

test: gm$(EXEEXT)
	$(PY) tests/run_tests.py --suites perft,mates

test-quick: gm$(EXEEXT)
	$(PY) tests/run_tests.py --quick

bench: gm$(EXEEXT)
	./gm$(EXEEXT) bench 12

# Phase-0 + T01 targets: each writes its OWN binary name, so it never overwrites
# the default gm$(EXEEXT) (portable -O3) or changes the default build/flags/behaviour.
# `release` is the measured-fastest fixed-CPU build (T01 best-of-5 bench 12:
# 3,352,884 vs 3,170,562 NPS portable, +5.75%, signature-identical); not portable
# off this CPU. `v3` builds `gm_v3` (-O3 -march=x86-64-v3, 3,336,624 NPS, +5.24%,
# portable Haswell+/Zen+). PGO (2.93M NPS), PGO+LTO (2.86M NPS), and clang++
# (2.83M NPS native, 2.74M PGO) were all measured slower and are not recommended.
release:
	$(CC) -O3 -DNDEBUG -march=native -std=c99 -Wall $(TB_INC) -c $(TB_SRC) -o $(TB_OBJ)
	$(CXX) -O3 -DNDEBUG -march=native -std=c++17 -Wall -Wextra -o gm_release$(EXEEXT) $(SRC) $(TB_OBJ) $(LDFLAGS)

v3:
	$(CC) -O3 -DNDEBUG -march=x86-64-v3 -std=c99 -Wall $(TB_INC) -c $(TB_SRC) -o $(TB_OBJ)
	$(CXX) -O3 -DNDEBUG -march=x86-64-v3 -std=c++17 -Wall -Wextra -o gm_v3$(EXEEXT) $(SRC) $(TB_OBJ) $(LDFLAGS)

debug:
	$(CC) -O0 -g -std=c99 -Wall $(TB_INC) -c $(TB_SRC) -o $(TB_OBJ)
	$(CXX) -O0 -g -std=c++17 -Wall -Wextra -o gm_debug$(EXEEXT) $(SRC) $(TB_OBJ) $(LDFLAGS)

asan:
	"$(CLANG)" -x c -O1 -g -DTB_NO_HW_POP_COUNT -fsanitize=address,undefined -fno-sanitize-recover=all $(TB_INC) -c $(TB_SRC) -o tbprobe_asan.o
	"$(CLANG)" -O1 -g -std=c++17 -fsanitize=address,undefined -fno-sanitize-recover=all -o gm_asan$(EXEEXT) $(SRC) tbprobe_asan.o $(LDFLAGS)
# Windows/MSVC-target Clang: copy clang_rt.asan_dynamic-*.dll beside
# gm_asan.exe before running it (see tests/run_sanitizers.ps1, which is the
# full measured script; this target only builds).

tsan:
ifeq ($(OS),Windows_NT)
	@echo "error: TSan unavailable on windows-msvc (measured: clang++ unsupported option '-fsanitize=thread')" && exit 1
else
	"$(CLANG)" -x c -O1 -g -fsanitize=thread $(TB_INC) -c $(TB_SRC) -o tbprobe_tsan.o
	"$(CLANG)" -O1 -g -std=c++17 -fsanitize=thread -o gm_tsan$(EXEEXT) $(SRC) tbprobe_tsan.o $(LDFLAGS)
endif
