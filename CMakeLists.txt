cmake_minimum_required(VERSION 3.16)
project(gm VERSION 1.0 LANGUAGES CXX C)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# Unity-build layout (Section 8): one translation unit -- root gm.cpp includes
# src/*.h in order. Headers are listed so IDEs/builds track them as deps.
# Fathom (vendored, MIT): separate C TU src/fathom/tbprobe.c (own globals),
# NOT unity-included; src/syzygy.h declares its minimal extern "C" surface.
add_executable(gm gm.cpp src/fathom/tbprobe.c)
target_include_directories(gm PRIVATE src/fathom)
set_source_files_properties(src/fathom/tbprobe.c PROPERTIES LANGUAGE C)
# tbchess.c is #included by tbprobe.c: tracked as a dependency, never a TU.
set_source_files_properties(src/fathom/tbchess.c PROPERTIES HEADER_FILE_ONLY ON)
target_sources(gm PRIVATE
  src/types.h src/bitboards.h src/position.h src/syzygy.h src/eval.h src/search.h src/uci.h
  src/book.h src/book_random.h
  src/fathom/tbprobe.h src/fathom/tbconfig.h src/fathom/stdendian.h src/fathom/tbchess.c)
find_package(Threads REQUIRED)
target_link_libraries(gm PRIVATE Threads::Threads)

if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  target_compile_options(gm PRIVATE -Wall -Wextra)
endif()

option(GM_NATIVE "Build with -O3 -march=native (faster here, not portable)" OFF)
option(GM_X86_64_V3 "Build with -O3 -march=x86-64-v3 (POPCNT/BMI2/AVX2, portable Haswell+/Zen+)" OFF)
if(GM_NATIVE AND CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  target_compile_options(gm PRIVATE -O3 -march=native)
elseif(GM_X86_64_V3 AND CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  target_compile_options(gm PRIVATE -O3 -march=x86-64-v3)
else()
  if(NOT CMAKE_BUILD_TYPE)
    # Portable default (mirrors Makefile): -O3, no -march. Measured vs former
    # -O2 default (-3.9% median ms, 7/8 pairs, development host).
    target_compile_options(gm PRIVATE -O3 -DNDEBUG)
  elseif(CMAKE_BUILD_TYPE STREQUAL "Release" AND CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(gm PRIVATE -DNDEBUG)
  endif()
endif()

include(GNUInstallDirs)
install(TARGETS gm RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR})

enable_testing()
find_package(Python3 COMPONENTS Interpreter QUIET)
if(Python3_Interpreter_FOUND)
  # Behaviour gate (Section 8): canonical perft + mate suites. This is the
  # same selection as `make test` (full --quick measured >2 min on the
  # development box; see README.md).
  add_test(NAME perft_mates
    COMMAND ${Python3_EXECUTABLE} ${CMAKE_SOURCE_DIR}/tests/run_tests.py
            --suites perft,mates
    WORKING_DIRECTORY ${CMAKE_SOURCE_DIR})
  set_tests_properties(perft_mates PROPERTIES TIMEOUT 900)
endif()
