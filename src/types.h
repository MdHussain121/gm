#pragma once
// Unity-build header (Section 8): included exactly once, in order, by the root
// gm.cpp translation unit. Not for standalone inclusion -- see README.md
// "Architecture" for the trade-off and the migration path to .cpp modules.
// Code in this file is moved VERBATIM from the pre-split single-file gm.cpp
// (backup: tests/gm_pre_s8.cpp); no logic was edited in the split.
// GM-class chess engine in C++17.
// Bitboards + magic bitboards, PVS alpha-beta, TT, null-move, LMR, futility/LMP,
// quiescence, tapered PeSTO-style evaluation + mobility/pawn terms.
// Speaks UCI (use with Arena / Cute Chess / lichess-bot) and has a built-in console mode:
//     ./gm play [movetime_ms] [white|black]
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cerrno>
#include <cstring>
#include <cmath>
#include <string>
#include <vector>
#include <sstream>
#include <iostream>
#include <algorithm>
#include <random>
#include <chrono>
#include <thread>
#include <atomic>
#include <mutex>
#include <condition_variable>
#include <string_view>
using namespace std;
typedef uint64_t U64;

enum { WHITE, BLACK };
enum { PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING };
static const int EMPTY = 12;
static const int INF = 32000, MATE = 31000, MAXPLY = 128;
// move: from(6) | to(6)<<6 | promoType(3)<<12 | flags
static const int EPF = 1 << 15, CASF = 1 << 16, DPF = 1 << 17;
static inline int mfrom(int m) { return m & 63; }
static inline int mto(int m) { return (m >> 6) & 63; }
static inline int mpromo(int m) { return (m >> 12) & 7; }
static inline U64 bit(int s) { return 1ULL << s; }
static inline int lsb(U64 b) { return __builtin_ctzll(b); }
static inline int popcnt(U64 b) { return __builtin_popcountll(b); }
static inline int poplsb(U64 &b) { int s = lsb(b); b &= b - 1; return s; }

static const U64 FILE_A = 0x0101010101010101ULL, FILE_H = FILE_A << 7;
