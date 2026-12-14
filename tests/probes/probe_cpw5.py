import chess, subprocess, time, sys
FEN="rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8"
EXE=r"tests\bin\gm.exe"
out=subprocess.run([EXE,"divide","5",FEN],capture_output=True,text=True,timeout=300).stdout
eng={}
for line in out.splitlines():
    parts=line.split()
    if len(parts)==2 and parts[0]!="Total":
        eng[parts[0]]=int(parts[1])
print("engine root moves:",len(eng),"total:",sum(eng.values()),flush=True)

def perft(board,d):
    if d==0: return 1
    t=0
    for m in board.legal_moves:
        board.push(m); t+=perft(board,d-1); board.pop()
    return t

board=chess.Board(FEN)
print("status",board.status(),flush=True)
t0=time.time(); mism=[]; tot=0
moves=sorted([m.uci() for m in board.legal_moves])
print("python-chess root moves:",len(moves),flush=True)
for uci in moves:
    board.push_uci(uci)
    t=time.time(); c=perft(board,4); dt=time.time()-t
    board.pop()
    tot+=c
    e=eng.get(uci)
    flag="" if e==c else "  <<<< MISMATCH"
    if e!=c: mism.append((uci,e,c))
    print(f"{uci} python(d4after)={c} engine(divide5)={e} diff={(e-c) if e is not None else '?'} {dt:.1f}s{flag}",flush=True)
print(f"python total={tot} engine total={sum(eng.values())} mismatches={mism} elapsed={time.time()-t0:.1f}s")
