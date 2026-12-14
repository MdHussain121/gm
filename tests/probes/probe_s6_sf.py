import subprocess, threading, queue, time, sys
import os; exe=os.environ.get("STOCKFISH") or os.environ.get("SF_EXE") or "stockfish"
p=subprocess.Popen([exe],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,bufsize=1)
q=queue.Queue()
def rd():
    for l in p.stdout: q.put(l.rstrip())
    q.put(None)
threading.Thread(target=rd,daemon=True).start()
def send(s): print(">>",s); p.stdin.write(s+"\n"); p.stdin.flush()
def wait(pred,timeout=10):
    lines=[]; end=time.time()+timeout
    while time.time()<end:
        try: l=q.get(timeout=0.2)
        except queue.Empty: continue
        if l is None: break
        print(l); lines.append(l)
        if pred(l): return lines
    return lines
send("uci"); lines=wait(lambda l:l=="uciok")
for l in lines:
    if "UCI_Elo" in l or "Skill" in l or l.startswith("id name"): print("OPT:",l)
send("isready"); wait(lambda l:l=="readyok")
# White winning KQ vs K, white to move: cp should be large positive if side-to-move-relative OR white-relative (same)
send("position fen 8/8/4k3/8/8/3K4/8/Q7 w - - 0 1"); send("go movetime 300"); wait(lambda l:l.startswith("bestmove"),10)
# Same board, black to move (losing for side to move): side-to-move-relative would be large NEGATIVE; white-relative would be large positive
send("position fen 8/8/4k3/8/8/3K4/8/Q7 b - - 0 1"); send("go movetime 300"); wait(lambda l:l.startswith("bestmove"),10)
# GM options probe if exe given
if len(sys.argv)>1:
    gm=sys.argv[1]
    p2=subprocess.Popen([gm],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,bufsize=1)
    q2=queue.Queue()
    def rd2():
        for l in p2.stdout: q2.put(l.rstrip())
        q2.put(None)
    threading.Thread(target=rd2,daemon=True).start()
    def s2(s): print("GM>>",s); p2.stdin.write(s+"\n"); p2.stdin.flush()
    def w2(pred,timeout=20):
        lines=[]; end=time.time()+timeout
        while time.time()<end:
            try: l=q2.get(timeout=0.2)
            except queue.Empty: continue
            if l is None: break
            print("GM:",l); lines.append(l)
            if pred(l): return lines
        return lines
    s2("uci"); w2(lambda l:l=="uciok")
    s2("isready"); w2(lambda l:l=="readyok")
    for label,opt in [("default",None),("RfpMargin200","setoption name RfpMargin value 200")]:
        if opt: s2(opt)
        s2("position startpos"); s2("go depth 10")
        lines=w2(lambda l:l.startswith("bestmove"),30)
        infos=[l for l in lines if l.startswith("info depth 10")]
        print(f"RESULT {label}: {infos[-1] if infos else lines}")
    s2("quit"); time.sleep(0.3)
    try: p2.wait(timeout=2)
    except: p2.kill()
send("quit"); time.sleep(0.3)
try: p.wait(timeout=2)
except: p.kill()
print("sf rc",p.poll())
