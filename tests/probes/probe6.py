import subprocess, threading, queue, time, chess
EXE=r"tests\bin\gm_baseline.exe"
class Eng:
    def __init__(self):
        self.p=subprocess.Popen([EXE],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1)
        self.q=queue.Queue()
        threading.Thread(target=self._r,daemon=True).start()
        self.buf=[]
    def _r(self):
        for line in self.p.stdout: self.q.put(line.rstrip("\n"))
    def send(self,s):
        self.p.stdin.write(s+"\n"); self.p.stdin.flush()
    def wait(self,pred,timeout=15):
        out=[]; end=time.time()+timeout
        while time.time()<end:
            try: line=self.q.get(timeout=max(0.05,end-time.time()))
            except queue.Empty: break
            self.buf.append(line); out.append(line)
            if pred(line): return out,True
        return out,False
    def drain(self,secs=0.3):
        time.sleep(secs); out=[]
        while not self.q.empty(): out.append(self.q.get_nowait())
        self.buf+=out; return out
    def close(self):
        try: self.send("quit")
        except Exception: pass
        try: self.p.wait(timeout=3)
        except Exception: self.p.kill()
        return self.p.poll()

def go_case(label,fen,depth,timeout=20):
    e=Eng(); e.send(f"position fen {fen}"); e.send(f"go depth {depth}")
    lines,ok=e.wait(lambda l:l.startswith("bestmove"),timeout)
    infos=[l for l in lines if l.startswith("info")]
    print(f"{label}: ok={ok} finalinfo={infos[-1] if infos else None} bestmove={[l for l in lines if l.startswith('bestmove')]}")
    e.close()

mates=[
 ("M1 backrank","6k1/5ppp/8/8/8/8/8/4Q1K1 w - - 0 1",4,["e1e8"]),
 ("M1 scholar","r1bqkbnr/pppp1ppp/2n5/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4",4,["h5f7"]),
 ("M1 smothered","6rk/6pp/7N/8/8/8/8/K7 w - - 0 1",4,["h6f7"]),
 ("M1 fool black","rnbqkbnr/pppp1ppp/8/4p3/6P1/5P2/PPPPP2P/RNBQKBNR b KQkq - 0 2",4,["d8h4"]),
 ("M1 promo","6k1/P4ppp/8/8/8/8/8/4K3 w - - 0 1",4,["a7a8q","a7a8r"]),
 ("M2 deflect","2rr2k1/5ppp/8/8/8/3Q4/8/3R2K1 w - - 0 1",6,["d3d8"]),
 ("M2 philidor smothered","5rrk/6pp/4Q2N/8/8/8/8/K7 w - - 0 1",6,["e6g8"]),
 ("M3 triple deflect","2rr2k1/1n3ppp/8/Q7/8/3Q4/8/3R2K1 w - - 0 1",8,["a5d8","d3d8"]),
]
for label,fen,d,win in mates:
    b=chess.Board(fen); assert b.status()==0, (label,b.status())
    go_case(label,fen,d)

draws=[
 ("KBvKB same-colour dark","3b2k1/8/4k3/8/8/8/8/2B1K3 w - - 0 1",3),
 ("KBvKB opp-colour","2b3k1/8/4k3/8/8/8/8/2B1K3 w - - 0 1",3),
 ("KQvK legal","8/8/4k3/8/8/3K4/8/Q7 w - - 0 1",3),
 ("checkmated at root","rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3",2),
 ("stalemate","7k/5Q2/7K/8/8/8/8/8 b - - 0 1",2),
]
for label,fen,d in draws:
    b=chess.Board(fen); print(label,"status",b.status(),"insufficient",b.is_insufficient_material(),"checkmate",b.is_checkmate(),"stalemate",b.is_stalemate(),flush=True)
    go_case(label,fen,d)

# phantom perft oracles
def pyperft(fen,d):
    b=chess.Board(fen)
    def rec(bd,k):
        if k==0: return 1
        t=0
        for m in bd.legal_moves:
            bd.push(m); t+=rec(bd,k-1); bd.pop()
        return t
    return rec(b,0)
for label,fen in [
 ("phantom-norook","4k3/8/8/8/8/8/8/4K3 w K - 0 1"),
 ("phantom-kingnothome","4k3/8/8/8/8/8/4K3/7R w K - 0 1"),
]:
    print(label,"pyperft2",pyperft(fen,2),"status",chess.Board(fen).status(),flush=True)
    r=subprocess.run([EXE,"perft","2",fen],capture_output=True,text=True,timeout=15)
    print(label,"engine rc",r.returncode,"out",r.stdout.strip(),"err",r.stderr[:200],flush=True)

# stop race x3: go depth 30 then immediate stop (no sleep)
for trial in range(3):
    e=Eng(); e.send("position startpos"); e.send("go depth 30"); e.send("stop")
    lines,ok=e.wait(lambda l:l.startswith("bestmove"),timeout=6)
    print(f"stop-race trial{trial}: bestmove_within_6s={ok} lines={len(lines)} last={lines[-1] if lines else None}")
    e.close()
# go mate 1 on startpos: expect no bestmove in 3s, then stop rescues
e=Eng(); e.send("position startpos"); e.send("go mate 1")
lines,ok=e.wait(lambda l:l.startswith("bestmove"),timeout=3)
print(f"go-mate-startpos: bestmove_within_3s={ok} infos={len([l for l in lines if l.startswith('info')])} lastinfo={(lines[-1] if lines else '')}")
t=time.time(); e.send("stop"); lines2,ok2=e.wait(lambda l:l.startswith("bestmove"),timeout=6)
print(f" after stop: ok={ok2} dt={time.time()-t:.2f}s lines2={lines2}")
e.close()
# go ponder: bestmove before stop?
e=Eng(); e.send("position startpos"); e.send("go ponder depth 2")
lines,ok=e.wait(lambda l:l.startswith("bestmove"),timeout=3)
print(f"go-ponder: bestmove_before_stop={ok} lines={lines}")
e.close()
