#!/usr/bin/env python3
"""Unit tests for pentanomial SPRT, paired variance, and validity stats in tests/match.py."""
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import match  # noqa: E402


def main():
    # 1. Bucket binning: [LL, LD, DD/WL, WD, WW]
    pairs = [
        (0.0, 0.0),  # LL -> 0
        (0.0, 0.5),  # LD -> 1
        (0.5, 0.0),  # LD -> 1
        (0.5, 0.5),  # DD -> 2
        (1.0, 0.0),  # WL -> 2
        (0.0, 1.0),  # WL -> 2
        (1.0, 0.5),  # WD -> 3
        (0.5, 1.0),  # WD -> 3
        (1.0, 1.0),  # WW -> 4
    ]
    c = match.pentanomial_counts(pairs)
    assert c == [1, 2, 3, 2, 1], f"bad counts: {c}"

    # 2. Symmetric distribution -> Elo 0, finite SE, symmetric CI
    ps = match.pentanomial_stats(pairs)
    assert ps["n_pairs"] == 9 and ps["n_games"] == 18
    assert abs(ps["p"] - 0.5) < 1e-12
    assert abs(ps["elo"]) < 1e-9
    assert ps["se"] > 0
    assert abs(ps["ci"][0] + ps["ci"][1]) < 1e-9

    # 3. Paired variance captures colour-bias correlation:
    #    100 pairs of (1.0, 0.0) [white always wins] have zero pair variance!
    white_bias = [(1.0, 0.0)] * 100
    ps_wb = match.pentanomial_stats(white_bias)
    assert ps_wb["counts"] == [0, 0, 100, 0, 0]
    assert ps_wb["se"] == 0.0, f"expected 0 paired SE on symmetric WL pairs, got {ps_wb['se']}"
    game_stats = match.stats([x for p in white_bias for x in p])
    assert game_stats["se"] > 10.0  # naive per-game SE falsely looks large

    # 4. Pentanomial LLR sign checks (H0: 0 Elo, H1: 5 Elo)
    st = match.SPRTState(0.0, 5.0)
    # At exact H0 (p=0.5) with variance -> negative LLR
    llr_h0 = match.pentanomial_llr([10, 20, 40, 20, 10], st["p0"], st["p1"])
    assert llr_h0 < 0, f"expected negative LLR at H0, got {llr_h0}"
    # Strong positive result -> positive LLR; 200 pairs crosses upper bound
    llr_pos = match.pentanomial_llr([2, 8, 30, 35, 25], st["p0"], st["p1"])
    assert llr_pos > 0, f"expected positive LLR, got {llr_pos}"
    llr_pos_200 = match.pentanomial_llr([4, 16, 60, 70, 50], st["p0"], st["p1"])
    assert llr_pos_200 > st["upper"], f"expected LLR > upper, got {llr_pos_200}"
    # Degenerate all-WW / all-LL
    assert match.pentanomial_llr([0, 0, 0, 0, 20], st["p0"], st["p1"]) > 0
    assert match.pentanomial_llr([20, 0, 0, 0, 0], st["p0"], st["p1"]) < 0
    # Fewer than 2 pairs -> 0.0
    assert match.pentanomial_llr([0, 0, 0, 0, 1], st["p0"], st["p1"]) == 0.0

    # 5. Validity stats
    ok_recs = [{"reason": "checkmate"}, {"reason": "resignation:B(cp -1300 x3)"}]
    vs_ok = match.validity_stats(ok_recs)
    assert vs_ok == {"valid": True, "timeout_games": 0, "crash_games": 0}, vs_ok

    bad_recs = [
        {"reason": "checkmate"},
        {"reason": "crash_timeout:A"},
        {"reason": "illegal_bestmove:B:e2e5"},
    ]
    vs_bad = match.validity_stats(bad_recs)
    assert vs_bad == {"valid": False, "timeout_games": 1, "crash_games": 1}, vs_bad

    print("PASS: test_match_pentanomial.py (all 5 checks)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
