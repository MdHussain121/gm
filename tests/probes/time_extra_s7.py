#!/usr/bin/env python3
import sys, time, statistics
from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parent))
from time_probe_s7 import run_one, Eng, START, KIWI
import subprocess, re, chess

print("== interactive long games (wait bestmove before quit) ==")
cyc=["g1f3","g8f6","f3g1","f6g8"]
for n in (600,1500,2100,9000):
    moves=" ".join(cyc[i%4] for i in range(n))
    e=Eng("tests/bin/gm.exe"); e.handshake()
    t0=time.time(); e.send(f"position startpos moves {moves}"); e.send("go depth 1")
    lines,ok=e.wait(lambda l:l.startswith("bestmove"),10)
    dt=(time.time()-t0)*1000; bm=[l for l in lines if l.startswith("bestmove")]
    legal=None
    try:
        b=chess.Board(); legal=chess.Move.from_uci(bm[0].split()[1]) in b.legal_moves if bm else None
    except Exception as ex: legal=str(ex)
    rc=e.kill()
    print(f"n={n} ok={ok} lat={dt:.0f}ms bm={bm} legal_from_startpos={legal} rc={rc} infos={[l for l in lines if l.startswith('info')]}")

print("== scholar mate-in-1 clock (complex) ==")
SCH="position fen r1bqkbnr/pppp1ppp/2n5/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4"
for cmd in ("go wtime 60000 btime 60000 winc 1000 binc 1000","go movetime 5000"):
    rs=[]
    for i in range(3):
        r=run_one([SCH],cmd,timeout=9); rs.append(r); print(cmd,i,r['latency_ms'],r['bestmove'],r['infos'][-3:])
    print(" median",statistics.median([r['latency_ms'] for r in rs]))

print("== MoveOverhead functional ==")
for ov,mt in [(0,500),(10,500),(100,500),(1000,500),(0,2000),(100,2000)]:
    rs=[]
    for i in range(3):
        r=run_one([f"setoption name MoveOverhead value {ov}",START],f"go movetime {mt}",timeout=9); rs.append(r)
    print(f"ov={ov} mt={mt} expected_soft={max(1,mt-ov)} median_lat={statistics.median([r['latency_ms'] for r in rs])} bm={rs[0]['bestmove']} lastinfo={rs[0]['infos'][-1] if rs[0]['infos'] else None}")

print("== go nodes 100000 ==")
for i in range(3):
    r=run_one([START],"go nodes 100000",timeout=9); print(i,r['latency_ms'],r['bestmove'],r['infos'][-2:])

print("== uci option list ==")
r=subprocess.run(["tests/bin/gm.exe"],input="uci\nquit\n",capture_output=True,text=True,timeout=10)
print([l for l in r.stdout.splitlines() if "MoveOverhead" in l or "Hash" in l])
