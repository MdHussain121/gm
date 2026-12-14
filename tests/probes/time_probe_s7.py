#!/usr/bin/env python3
"""Section 7 time-management probe. Fresh process per scenario, wall go->bestmove.
Usage: python tests/probes/time_probe_s7.py <label> [--quick] [--only a1,a2,...]
Writes tests/results/s7_<label>.json and prints table.
"""
import argparse, json, statistics, subprocess, sys, threading, time, queue, re
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent.parent
EXE=ROOT/"tests"/"bin"/("gm.exe" if sys.platform.startswith("win") else "gm")
if len(sys.argv)>1 and sys.argv[1].endswith(".exe"): EXE=Path(sys.argv[1])

class Eng:
    def __init__(self, exe):
        self.p=subprocess.Popen([str(exe)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1)
        self.q=queue.Queue(); threading.Thread(target=self._r,daemon=True).start()
    def _r(self):
        try:
            for l in self.p.stdout: self.q.put(l.rstrip("\n"))
        except Exception: pass
        self.q.put(None)
    def send(self,s):
        self.p.stdin.write(s+"\n"); self.p.stdin.flush()
    def wait(self,pred,timeout):
        lines=[]; t_end=time.time()+timeout
        while time.time()<t_end:
            if self.p.poll() is not None and self.q.empty(): break
            try: line=self.q.get(timeout=0.1)
            except queue.Empty: continue
            if line is None: break
            lines.append(line)
            if pred(line): return lines,True
        return lines,False
    def handshake(self):
        self.send("uci"); self.wait(lambda l:l=="uciok",8)
        self.send("isready"); self.wait(lambda l:l=="readyok",8)
    def kill(self):
        try:
            if self.p.poll() is None:
                self.send("quit"); self.p.wait(timeout=2)
        except Exception:
            try: self.p.kill()
            except Exception: pass
        return self.p.poll()

def legal_of(fen_moves_setup, bm):
    try:
        import chess
        b=chess.Board(fen_moves_setup) if fen_moves_setup.startswith(("8/","rnb","r3","6k","r1b","r4","rnbq","2b","3b","rnb2","8/8")) and "moves" not in fen_moves_setup else None
        return b is not None and chess.Move.from_uci(bm) in b.legal_moves
    except Exception: return None

def run_one(setup_cmds, go_cmd, timeout=8, wait_before_stop=None, immediate_stop=False, extra_setup=None, exe=None):
    """setup_cmds list (may include setoption). Returns dict."""
    e=Eng(exe or EXE); lat=None; lines=[]; ok=False; stop_lat=None; rc=None
    try:
        e.handshake()
        for c in setup_cmds: e.send(c)
        if extra_setup:
            for c in extra_setup: e.send(c)
        t0=time.time()
        e.send(go_cmd)
        if immediate_stop:
            e.send("stop")
            lines,ok=e.wait(pred_timeout(timeout),e) if False else e.wait(lambda l:l.startswith("bestmove"),timeout)
        elif wait_before_stop is not None:
            time.sleep(wait_before_stop)
            ts=time.time(); e.send("stop")
            lines,ok=e.wait(lambda l:l.startswith("bestmove"),timeout)
            stop_lat=(time.time()-ts)*1000
        else:
            lines,ok=e.wait(lambda l:l.startswith("bestmove"),timeout)
        lat=(time.time()-t0)*1000
        rc=e.p.poll()
    except Exception as ex:
        lines.append(f"EXC {ex!r}")
    finally:
        rc2=e.kill()
        if rc is None: rc=rc2
    bm=None
    for l in lines:
        if l.startswith("bestmove"): bm=l.split()[1] if len(l.split())>1 else ""
    infos=[l for l in lines if l.startswith("info depth")]
    scores=[]
    for l in infos:
        m=re.search(r"depth (\d+) score (\w+) (-?\d+) nodes (\d+).*? time (\d+)(?: pv (\S+))?",l)
        if m: scores.append((int(m.group(1)),m.group(2),int(m.group(3)),int(m.group(4)),int(m.group(5)),m.group(6)))
    return dict(latency_ms=(round(lat,1) if lat is not None else None), ok=ok, bestmove=bm, rc_before_kill=rc, infos=scores, n_info=len(infos), stop_latency_ms=round(stop_lat,1) if stop_lat is not None else None, raw_tail=lines[-3:])

def pred_timeout(x): return lambda l: False

def median_run(name, setup, go, reps=5, timeout=8, **kw):
    rs=[]
    for i in range(reps):
        r=run_one(setup,go,timeout=timeout,**kw); rs.append(r)
        print(f"  {name}#{i}: lat={r['latency_ms']} ok={r['ok']} bm={r['bestmove']} infos={r['infos'][-2:] if r['infos'] else []} stop_lat={r['stop_latency_ms']}",flush=True)
    lats=[r['latency_ms'] for r in rs if r['ok'] and r['latency_ms'] is not None]
    return dict(name=name,setup=setup,go=go,reps=reps,median_ms=round(statistics.median(lats),1) if lats else None, lats=[r['latency_ms'] for r in rs], all_ok=all(r['ok'] for r in rs), runs=rs)

START="position startpos"
KIWI="position fen r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"
SINGLE="position fen r3qb2/p3p3/n2pP3/2kQPp2/P4P1P/2P1K1p1/1BP3R1/3R2N1 b - - 1 46"  # python-chess (random-game search): only c5b6, 23 pieces
SINGLE_MATE="position fen 8/8/2Q5/7k/2R5/8/8/RK6 b - - 0 1"  # python-chess: only h5g5, but mate-1 (exits fast pre-fix)
MATE1="position fen 6k1/5ppp/8/8/8/8/8/4Q1K1 w - - 0 1"  # Qe8#

def expected_clock(t,inc,mtg):
    div=min(mtg,40) if mtg else 30
    soft=min(t//div+inc*3//4, t//3)
    hard=max(min(soft*4, t*2//5),5); soft=min(soft,hard)
    return soft,hard

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("label"); ap.add_argument("--quick",action="store_true"); ap.add_argument("--only",default="")
    a=ap.parse_args()
    only=set(a.only.split(",")) if a.only else None
    def want(x): return only is None or x in only
    R=5; Rlong=3 if a.quick else 5
    out={"label":a.label,"exe":str(EXE),"scenarios":[]}
    if want("a1"):
        for mt in (100,500,2000):
            out["scenarios"].append(median_run(f"A1 movetime{mt}",[START],f"go movetime {mt}",reps=Rlong,timeout=8))
    if want("a2"):
        cases=[
            ("clk10k", "go wtime 10000 btime 10000 winc 0 binc 0",10000,0,0),
            ("clk60k-inc1k","go wtime 60000 btime 60000 winc 1000 binc 1000",60000,1000,0),
            ("clk1k","go wtime 1000 btime 1000 winc 0 binc 0",1000,0,0),
            ("clk100","go wtime 100 btime 100 winc 0 binc 0",100,0,0),
            ("clk0","go wtime 0 btime 0 winc 0 binc 0",0,0,0),
            ("clk5k-mtg1","go wtime 5000 btime 5000 winc 0 binc 0 movestogo 1",5000,0,1),
            ("clk5k-mtg40","go wtime 5000 btime 5000 winc 0 binc 0 movestogo 40",5000,0,40),
            ("clk5k-black","go wtime 5000 btime 5000 winc 0 binc 0",5000,0,0),
        ]
        for nm,cmd,t,inc,mtg in cases:
            setup=[START] if "black" not in nm else ["position startpos moves e2e4"]
            s=median_run(f"A2 {nm} soft/hard={expected_clock(t,inc,mtg)} (pre-fix formula)",setup,cmd,reps=R,timeout=8)
            out["scenarios"].append(s)
    if want("a4"):
        out["scenarios"].append(median_run("A4 single-legal(23pc) movetime5000",[SINGLE],"go movetime 5000",reps=3,timeout=9))
        out["scenarios"].append(median_run("A4b single-legal-mate movetime5000",[SINGLE_MATE],"go movetime 5000",reps=1,timeout=8))
    if want("a6"):
        # tactical bench pos: depth6->7 score -581 -> -695 (drop 114cp, cumulative 9ms->30ms at depth12 scan)
        TACT="position fen 2rr1k1r/pp1bppbp/2n2np1/q7/3PP3/2N2N2/PP3PPP/R1BQ1RK1 w - - 0 1"
        out["scenarios"].append(median_run("A6 tactical clock1800 (soft60/hard240 pre)",[TACT],"go wtime 1800 btime 1800 winc 0 binc 0",reps=5,timeout=8))
        out["scenarios"].append(median_run("A6 tactical clock3000 (soft100/hard400 pre)",[TACT],"go wtime 3000 btime 3000 winc 0 binc 0",reps=5,timeout=8))
    if want("a5"):
        out["scenarios"].append(median_run("A5 kiwipete movetime5000",[KIWI],"go movetime 5000",reps=3,timeout=9))
    if want("a6scan"):
        fens={
         "startpos":START,
         "kiwipete":KIWI,
         "cpw4":"position fen r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1",
         "tactical":"position fen 2rr1k1r/pp1bppbp/2n2np1/q7/3PP3/2N2N2/PP3PPP/R1BQ1RK1 w - - 0 1",
         "endgame-rooks":"position fen 8/5k2/3p4/1p1Pp2p/pP2Pp1P/P4PP1/8/4K2R w K - 0 1",
         "queenless":"position fen rnb2rk1/pp1bppbp/2n2np1/8/3PP3/2N2N2/PP3PPP/R1BQ1RK1 w - - 0 1",
        }
        for nm,st in fens.items():
            out["scenarios"].append(median_run(f"A6scan {nm} depth12",[st],"go depth 12",reps=1,timeout=30))
        # also a movetime run on worst-drop pos discovered later manually; default kiwipete movetime
    if want("a7"):
        out["scenarios"].append(median_run("A7 infinite stop@500ms",[START],"go infinite",reps=3,timeout=8,wait_before_stop=0.5))
        rs=[]
        for i in range(3):
            r=run_one([START],"go depth 30",timeout=6,immediate_stop=True); rs.append(r)
            print(f"  A7race#{i}: lat={r['latency_ms']} ok={r['ok']} bm={r['bestmove']}",flush=True)
        out["scenarios"].append(dict(name="A7 immediate-stop race go depth30",reps=3,runs=rs,median_ms=statistics.median([r['latency_ms'] for r in rs if r['ok']]) if any(r['ok'] for r in rs) else None))
    if want("a8"):
        cases=["go wtime","go depth -1","go depth 0","go movetime -5","go wtime 1000 btime","go depth 2 banana 123","go nodes 100","go mate 1","go movetime 0","go depth 999"]
        for cmd in cases:
            rs=[]
            for i in range(2):
                r=run_one([START],cmd,timeout=3); rs.append(r)
                print(f"  A8 {cmd!r}#{i}: lat={r['latency_ms']} ok={r['ok']} bm={r['bestmove']} infos={r['n_info']}",flush=True)
                if not r['ok']:
                    # note hang; kill in run_one
                    pass
            out["scenarios"].append(dict(name=f"A8 {cmd}",reps=2,runs=rs))
    if want("a9"):
        out["scenarios"].append(median_run("A9 mate1 clock10k",[MATE1],"go wtime 10000 btime 10000 winc 0 binc 0",reps=3,timeout=8))
        out["scenarios"].append(median_run("A9 mate1 movetime5000",[MATE1],"go movetime 5000",reps=3,timeout=8))
        out["scenarios"].append(median_run("A9 single+mate? single movetime5000 (see A4)",[SINGLE],"go wtime 60000 btime 60000 winc 1000 binc 1000",reps=1,timeout=8))
    if want("bhash"):
        for val in ["999999999","99999999999999999999","abc","-5","0","4097","512"]:
            cmds=[f"setoption name Hash value {val}","isready","quit"]
            t0=time.time()
            try:
                r=subprocess.run([str(EXE)],input="\n".join(cmds)+"\n",capture_output=True,text=True,timeout=15)
                out["scenarios"].append(dict(name=f"B Hash={val}",rc=r.returncode,readyok="readyok" in r.stdout,secs=round(time.time()-t0,2),err=r.stderr[:200]))
                print(f"  B Hash={val}: rc={r.returncode} readyok={'readyok' in r.stdout}",flush=True)
            except subprocess.TimeoutExpired as e:
                out["scenarios"].append(dict(name=f"B Hash={val}",rc="TIMEOUT"))
    if want("blong"):
        cyc=["g1f3","g8f6","f3g1","f6g8"]
        for n in (600,1500,2100):
            moves=" ".join(cyc[i%4] for i in range(n))
            for suffix,label in [(["isready","go depth 1"],"go depth1"),(["isready"],"isready-only")]:
                if n==2100 and label=="go depth1": pass
                cmds=[f"position startpos moves {moves}"]+suffix+["quit"]
                t0=time.time()
                try:
                    r=subprocess.run([str(EXE)],input="\n".join(cmds)+"\n",capture_output=True,text=True,timeout=25)
                    bm=re.search(r"bestmove (\S+)",r.stdout)
                    out["scenarios"].append(dict(name=f"B long{n} {label}",rc=r.returncode,readyok="readyok" in r.stdout,bestmove=bm.group(1) if bm else None,secs=round(time.time()-t0,2),err=r.stderr[:300],tail=r.stdout[-200:]))
                    print(f"  B long{n} {label}: rc={r.returncode} readyok={'readyok' in r.stdout} bm={bm.group(1) if bm else None} secs={time.time()-t0:.1f}",flush=True)
                except subprocess.TimeoutExpired:
                    out["scenarios"].append(dict(name=f"B long{n} {label}",rc="TIMEOUT",secs=25))
                    print(f"  B long{n} {label}: TIMEOUT",flush=True)
    dest=ROOT/"tests"/"results"/f"s7_{a.label}.json"; dest.parent.mkdir(exist_ok=True); dest.write_text(json.dumps(out,indent=1))
    print(f"WROTE {dest}")
if __name__=="__main__": main()
