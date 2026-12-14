import subprocess, threading, queue, time, sys
EXE=r"tests\bin\gm_baseline.exe"
class Eng:
    def __init__(self):
        self.p=subprocess.Popen([EXE],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1)
        self.q=queue.Queue()
        threading.Thread(target=self._r,daemon=True).start()
    def _r(self):
        for line in self.p.stdout: self.q.put(line.rstrip("\n"))
    def send(self,s): print(">>",s); self.p.stdin.write(s+"\n"); self.p.stdin.flush()
    def wait(self,pred,timeout=10):
        out=[]; end=time.time()+timeout
        while time.time()<end:
            try: line=self.q.get(timeout=max(0.1,end-time.time()))
            except queue.Empty: break
            print("<<",line); out.append(line)
            if pred(line): return out
        return out
    def close(self):
        try: self.send("quit")
        except Exception: pass
        try: self.p.wait(timeout=3)
        except Exception: self.p.kill()
        print("rc=",self.p.poll())

def interact(label, cmds, timeout=10):
    print(f"\n===== {label} =====")
    e=Eng()
    bm=None
    for c in cmds:
        e.send(c)
        if c.startswith("go "):
            e.wait(lambda l: l.startswith("bestmove"), timeout=timeout)
        elif c=="isready":
            e.wait(lambda l: l=="readyok", timeout=5)
    e.close()

# repetition: knight shuffle x2 from startpos (3fold at root)
interact("rep 3fold root", [
 "position startpos moves g1f3 g8f6 f3g1 f6g8 g1f3 g8f6 f3g1 f6g8",
 "go depth 3"])
# repetition only 2fold
interact("rep 2fold root", [
 "position startpos moves g1f3 g8f6 f3g1 f6g8",
 "go depth 3"])
# halfmove 100 non-mate
interact("half=100", ["position fen rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 100 51","go depth 2"])
interact("half=99 nonmate", ["position fen rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 99 51","go depth 2"])
# insufficient materials
for label,fen in [
 ("KNvK","8/8/4k3/8/8/3KN3/8/8 w - - 0 1"),
 ("KNNvK","8/8/4k3/8/8/3KNN2/8/8 w - - 0 1"),
 ("KBvKB same-colour","8/8/4k3/8/4b3/3KB3/8/8 w - - 0 1"),
 ("KBvKB opp-colour","8/8/4k3/8/3b4/3KB3/8/8 w - - 0 1"),
 ("KQvK","8/8/4k3/8/8/3KQ3/8/8 w - - 0 1"),
]:
    interact(label,[f"position fen {fen}","go depth 3"])
# phantom castling: rights but no rook / king not on e1
interact("phantom castle no rook", ["position fen 4k3/8/8/8/8/8/8/4K3 w K - 0 1","d","go depth 1"])
interact("phantom castle king e2 rook h1", ["position fen 4k3/8/8/8/8/8/4K3/7R w K - 0 1","d","go depth 1"])
