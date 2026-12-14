#!/usr/bin/env python3
"""Tiny deterministic UCI stub engine for tests/clock_harness_test.py.

Speaks just enough UCI for tests/match.py's Engine handshake and move loop:
uci/isready/ucinewgame/setoption/position fen/go/quit. Move choice is the
sorted-first legal move (by UCI string) from the last position received, so
stub games are fully deterministic given a fixed opening. It emits no info
score lines, so match.py resignation never fires in stub games.

Controls (via setoption, sent by match.py --a-opt/--b-opt):
  StubDelayMs=<int>  sleep that long before answering every go
  StubMode=normal|illegal   illegal answers `bestmove e2e5` (never legal here)

Env: GM_CLOCK_STUB_LOG=<path> -- every received `go ...` line is appended
verbatim (one per line) so tests can assert exactly what the harness sent.

Run directly as a UCI engine:  python tests/clock_stub_engine.py
"""
import os
import sys
import time

try:
    import chess
except Exception:  # pragma: no cover - stub needs the same referee dep as match.py
    chess = None


def main():
    cfg = {"delay_ms": 0, "mode": "normal"}
    board = None
    log_path = os.environ.get("GM_CLOCK_STUB_LOG")
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        parts = line.split()
        cmd = parts[0]
        if cmd == "uci":
            print("id name ClockStub 1.0")
            print("option name StubDelayMs type spin default 0 min 0 max 60000")
            print("option name StubMode type string default normal")
            print("uciok", flush=True)
        elif cmd == "isready":
            print("readyok", flush=True)
        elif cmd == "setoption":
            name, val = "", ""
            if "name" in parts:
                i = parts.index("name") + 1
                j = parts.index("value") if "value" in parts else len(parts)
                name = " ".join(parts[i:j])
                val = " ".join(parts[j + 1:]) if "value" in parts else ""
            if name == "StubDelayMs":
                try:
                    cfg["delay_ms"] = max(0, int(val.split()[0])) if val.split() else 0
                except Exception:
                    cfg["delay_ms"] = 0
            elif name == "StubMode" and val.split():
                cfg["mode"] = val.split()[0]
        elif cmd == "position":
            board = None
            if chess is not None and len(parts) >= 2 and parts[1] == "fen":
                rest = parts[2:]
                if "moves" in rest:
                    rest = rest[:rest.index("moves")]
                try:
                    board = chess.Board(" ".join(rest[:6]))
                except Exception:
                    board = None
        elif cmd == "go":
            if log_path:
                try:
                    with open(log_path, "a", encoding="utf-8") as f:
                        f.write(line + "\n")
                except Exception:
                    pass
            if cfg["delay_ms"]:
                time.sleep(cfg["delay_ms"] / 1000.0)
            if cfg["mode"] == "illegal":
                print("bestmove e2e5", flush=True)
            elif board is not None:
                legal = sorted(board.legal_moves, key=lambda m: m.uci())
                print(f"bestmove {legal[0].uci() if legal else '0000'}", flush=True)
            else:
                print("bestmove 0000", flush=True)
        elif cmd == "quit":
            break
        # ucinewgame/stop/etc.: nothing to do (searches are synchronous here)
    return 0


if __name__ == "__main__":
    sys.exit(main())
