import subprocess
EXE=r"tests\bin\gm_baseline.exe"
def run_uci(cmds,timeout=8):
    try:
        r=subprocess.run([EXE],input="\n".join(cmds)+"\n",capture_output=True,text=True,timeout=timeout)
        return r.returncode,r.stdout,r.stderr
    except subprocess.TimeoutExpired as e:
        out=e.stdout.decode() if isinstance(e.stdout,bytes) else (e.stdout or "")
        return "TIMEOUT",out,""
def run_cli(args,timeout=8):
    try:
        r=subprocess.run([EXE]+args,capture_output=True,text=True,timeout=timeout)
        return r.returncode,r.stdout,r.stderr
    except subprocess.TimeoutExpired as e:
        return "TIMEOUT","",""

cases=[
 ("bad fen empty board field",["position fen x w - - 0 1","d","quit"]),
 ("bad fen no kings",["position fen 8/8/8/8/8/8/8/8 w - - 0 1","d","go depth 1"]),
 ("bad fen 9 pawns rank",["position fen 9/8/4k3/8/8/8/8/4K3 w - - 0 1","d","quit"]),
 ("bad fen ep z9",["position fen 4k3/8/8/8/8/8/8/4K3 w - z9 0 1","d","quit"]),
 ("bad fen ep file i",["position fen 4k3/8/8/3Pp3/8/8/8/4K2k w - i6 0 1","d","quit"]),
 ("bad fen halfmove alpha",["position fen 4k3/8/8/8/8/8/8/4K3 w - - abc def","d","quit"]),
 ("bad fen side x",["position fen 4k3/8/8/8/8/8/8/4K3 x - - 0 1","d","go depth 1"]),
 ("fen missing fields",["position fen 4k3/8/8/8/8/8/8/4K3","d","quit"]),
 ("fen empty",["position fen","d","quit"]),
 ("position only",["position","d","quit"]),
 ("position fen moves immediate illegal",["position fen 4k3/8/8/8/8/8/8/4K3 w - - 0 1 moves e1e2 e2e3","d","quit"]),
 ("go depth 0",["position startpos","go depth 0"]),
 ("go depth -1",["position startpos","go depth -1"]),
 ("go depth abc",["position startpos","go depth abc"]),
 ("go movetime 0",["position startpos","go movetime 0"]),
 ("go movetime -5",["position startpos","go movetime -5"]),
 ("go banana",["position startpos","go banana split"]),
 ("setoption Hash 999999999",["setoption name Hash value 999999999","isready","quit"]),
 ("setoption Hash 0",["setoption name Hash value 0","isready","quit"]),
 ("setoption Hash -5",["setoption name Hash value -5","isready","quit"]),
 ("setoption Hash abc",["setoption name Hash value abc","isready","quit"]),
 ("setoption other",["setoption name Threads value 4","isready","quit"]),
 ("ucinewgame then go",["ucinewgame","go depth 1"]),
 ("empty lines",["","","isready","quit"]),
 ("stop without go",["stop","isready","quit"]),
 ("quit mid search depth big?",["position startpos","go depth 30","stop","isready","quit"]),
]
for label,cmds in cases:
    rc,out,err=run_uci(cmds)
    print(f"=== {label} rc={rc} err={err[:150]!r}")
    print(out[:900].replace("\n"," | "))
print("\n--- CLI ---")
for label,args in [
 ("perft -1",["perft","-1"]),
 ("perft 0",["perft","0"]),
 ("perft abc",["perft","abc"]),
 ("perft",["perft"]),
 ("perft no fen depth2 badfen",["perft","2","garbage"]),
 ("unknown argv",["banana"]),
]:
    rc,out,err=run_cli(args,timeout=6)
    print(f"=== {label} rc={rc} err={err[:150]!r} out={out[:300]!r}")
