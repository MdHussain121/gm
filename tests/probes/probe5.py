import subprocess, time
EXE=r"tests\bin\gm_baseline.exe"
def run_uci(cmds,timeout=15):
    try:
        r=subprocess.run([EXE],input="\n".join(cmds)+"\n",capture_output=True,text=True,timeout=timeout)
        return r.returncode,r.stdout,r.stderr
    except subprocess.TimeoutExpired as e:
        out=e.stdout.decode() if isinstance(e.stdout,bytes) else (e.stdout or "")
        return "TIMEOUT",out,""
# long move lists (bug1 histKeys[2048])
for nplies in (2040, 2050, 2100, 3000):
    moves=[]
    cyc=["g1f3","g8f6","f3g1","f6g8"]
    for i in range(nplies): moves.append(cyc[i%4])
    rc,out,err=run_uci(["position startpos moves "+" ".join(moves),"d","isready","quit"],timeout=20)
    print(f"longlist plies={nplies} rc={rc} err={err[:200]!r} out_tail={out[-300:]!r}")
# hash options sane
for v in ("1","128","4096","4097","100000"):
    rc,out,err=run_uci([f"setoption name Hash value {v}","isready","quit"],timeout=10)
    print(f"Hash {v} rc={rc} err={err[:120]!r} out={out[:120]!r}")
