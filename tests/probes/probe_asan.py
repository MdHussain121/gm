import subprocess
EXE=r"tests\bin\gm_asanubsan_clang.exe"
def run_uci(cmds,timeout=30):
    try:
        r=subprocess.run([EXE],input="\n".join(cmds)+"\n",capture_output=True,text=True,timeout=timeout)
        return r.returncode,r.stdout,r.stderr
    except subprocess.TimeoutExpired as e:
        out=e.stdout.decode() if isinstance(e.stdout,bytes) else (e.stdout or "")
        err=e.stderr.decode() if isinstance(e.stderr,bytes) else (e.stderr or "")
        return "TIMEOUT",out,err
def run_cli(args,timeout=30):
    try:
        r=subprocess.run([EXE]+args,capture_output=True,text=True,timeout=timeout)
        return r.returncode,r.stdout,r.stderr
    except subprocess.TimeoutExpired as e:
        return "TIMEOUT","",""
# 1 long move list
moves=[]
cyc=["g1f3","g8f6","f3g1","f6g8"]
for i in range(2100): moves.append(cyc[i%4])
rc,out,err=run_uci(["position startpos moves "+" ".join(moves),"isready","quit"])
print(f"=== ASan longlist2100 rc={rc}\nSTDOUT tail={out[-200:]!r}\nSTDERR head={err[:2500]!r}")
# 2 phantom castling king e2 rook h1 rights K: perft2
rc,out,err=run_cli(["perft","2","4k3/8/8/8/8/8/4K3/7R w K - 0 1"])
print(f"=== ASan phantom perft2 rc={rc}\nOUT={out[:500]!r}\nERR={err[:2500]!r}")
# 3 phantom no rook
rc,out,err=run_cli(["perft","2","4k3/8/8/8/8/8/8/4K3 w K - 0 1"])
print(f"=== ASan phantom-norook perft2 rc={rc}\nOUT={out[:500]!r}\nERR={err[:1500]!r}")
# 4 illegal KQvK king-capture search
rc,out,err=run_uci(["position fen 8/8/4k3/8/8/3KQ3/8/8 w - - 0 1","go depth 2"])
print(f"=== ASan illegal-KQvK go2 rc={rc}\nOUT={out[:800]!r}\nERR={err[:2500]!r}")
# 5 ep invalid z9 perft
rc,out,err=run_cli(["perft","2","4k3/8/8/3Pp3/8/8/8/4K2k w - z9 0 1"])
print(f"=== ASan/UBSan ep-z9 perft2 rc={rc}\nOUT={out[:500]!r}\nERR={err[:2500]!r}")
# 6 no-kings with pieces search: white queen only vs empty - kingSq ctz(0)
rc,out,err=run_uci(["position fen 8/8/8/8/8/8/8/Q7 w - - 0 1","go depth 1"])
print(f"=== ASan nokings-Q go1 rc={rc}\nOUT={out[:500]!r}\nERR={err[:2000]!r}")
# 7 bad fen 'x' piece perft
rc,out,err=run_cli(["perft","2","4k3/8/8/8/8/8/8/x3K3 w - - 0 1"])
print(f"=== ASan badpiece-x perft2 rc={rc}\nOUT={out[:500]!r}\nERR={err[:2000]!r}")
