import subprocess
EXE=r"tests\bin\gm_baseline.exe"
def run_cli(args,timeout=10):
    try:
        r=subprocess.run([EXE]+args,capture_output=True,text=True,timeout=timeout)
        return r.returncode,r.stdout,r.stderr
    except subprocess.TimeoutExpired as e:
        return "TIMEOUT",(e.stdout or b"").decode() if isinstance(e.stdout,bytes) else (e.stdout or ""), ""
def run_uci(cmds,timeout=10):
    try:
        r=subprocess.run([EXE],input="\n".join(cmds)+"\n",capture_output=True,text=True,timeout=timeout)
        return r.returncode,r.stdout,r.stderr
    except subprocess.TimeoutExpired as e:
        out=e.stdout.decode() if isinstance(e.stdout,bytes) else (e.stdout or "")
        return "TIMEOUT",out,""
tests=[
 ("perft KQvK d3",["perft","3","8/8/4k3/8/8/3KQ3/8/8 w - - 0 1"]),
 ("perft KQvK d4",["perft","4","8/8/4k3/8/8/3KQ3/8/8 w - - 0 1"]),
 ("uci KQvK depth1",["position fen 8/8/4k3/8/8/3KQ3/8/8 w - - 0 1","go depth 1"]),
 ("uci KQvK depth2",["position fen 8/8/4k3/8/8/3KQ3/8/8 w - - 0 1","go depth 2"]),
 ("uci KQvK alt pos depth3",["position fen 8/8/8/8/8/8/4k3/3QK3 w - - 0 1","go depth 3"]),
 ("uci KQvK black to move",["position fen 8/8/4k3/8/8/3KQ3/8/8 b - - 0 1","go depth 3"]),
 ("uci KRvK depth3",["position fen 8/8/4k3/8/8/3KR3/8/8 w - - 0 1","go depth 3"]),
 ("uci KQvK depth3 then isready race",["position fen 8/8/4k3/8/8/3KQ3/8/8 w - - 0 1","go depth 3","quit"]),
]
for label,args in tests:
    if args[0]=="perft":
        rc,out,err=run_cli(args)
    else:
        rc,out,err=run_uci(args)
    print(f"=== {label} rc={rc} err={err[:200]!r}\n{out[:1500]}")
