import subprocess, json, time, os
EXE=r"tests\bin\gm_baseline.exe"
CASES=[
 ("startpos", "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", [(1,20),(2,400),(3,8902),(4,197281),(5,4865609),(6,119060324)]),
 ("kiwipete", "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1", [(1,48),(2,2039),(3,97862),(4,4085603),(5,193690690)]),
 ("cpw3", "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1", [(1,14),(2,191),(3,2812),(4,43238),(5,674624),(6,11030083)]),
 ("cpw4", "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1", [(1,6),(2,264),(3,9467),(4,422333),(5,15833292)]),
 ("cpw5", "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8", [(1,44),(2,1486),(3,62379),(4,2103487),(5,89941105)]),
 ("cpw6", "r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10", [(1,46),(2,2079),(3,89890),(4,3894594),(5,164075551)]),
 ("ep_small", "8/8/8/3Pp3/8/8/8/K6k w - e6 0 1", [(1,5)]),
 ("promo_push", "8/P7/8/8/8/8/k6K/8 w - - 0 1", [(1,9)]),
 ("promo_capture", "1r6/P7/8/8/8/8/k6K/8 w - - 0 1", [(1,13)]),
]
results=[]
t0=time.time()
for name,fen,depths in CASES:
    for d,exp in depths:
        t=time.time()
        r=subprocess.run([EXE,"perft",str(d),fen],capture_output=True,text=True,timeout=300)
        dt=time.time()-t
        out=r.stdout.strip()
        got=None
        if "perft = " in out:
            got=int(out.split("perft = ")[1].split()[0])
        ok = (got==exp and r.returncode==0)
        print(f"{name} d{d} expected={exp} actual={got} rc={r.returncode} {'PASS' if ok else 'FAIL'} {dt:.2f}s",flush=True)
        results.append({"pos":name,"depth":d,"fen":fen,"expected":exp,"actual":got,"rc":r.returncode,"ok":ok,"secs":round(dt,3),"stdout":out})
print(f"total {time.time()-t0:.1f}s")
os.makedirs("tests/results",exist_ok=True)
json.dump({"exe":EXE,"cases":results},open("tests/results/perft_baseline.json","w"),indent=1)
