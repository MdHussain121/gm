import subprocess
def uci(cmds, timeout=10):
    p=subprocess.Popen([r"tests\bin\gm_baseline.exe"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        out,err=p.communicate("\n".join(cmds)+"\n", timeout=timeout)
        return p.returncode, out, err
    except subprocess.TimeoutExpired:
        p.kill(); out,err=p.communicate(); return "TIMEOUT", out, err

for label,cmds in [
 ("board startpos", ["uci","isready","position startpos","d","quit"]),
 ("board fen", ["position fen r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1","d","quit"]),
 ("go depth2 (quit right after - race?)", ["position startpos","go depth 2"]),
 ("mate in1 backrank halfmove99", ["position fen 6k1/5ppp/8/8/8/8/8/4Q1K1 w - - 99 50","go depth 3"]),
 ("mate normal", ["position fen 6k1/5ppp/8/8/8/8/8/4Q1K1 w - - 0 1","go depth 3"]),
 ("unknown", ["foobar hello","isready","quit"]),
 ("ponder", ["position startpos","go ponder depth 2"]),
 ("go nodes", ["position startpos","go nodes 100"]),
 ("go mate", ["position fen 6k1/5ppp/8/8/8/8/8/4Q1K1 w - - 0 1","go mate 1"]),
 ("stalemate", ["position fen 7k/5Q2/7K/8/8/8/8/8 b - - 0 1","go depth 2"]),
 ("KvK", ["position fen 8/8/4k3/8/8/3K4/8/8 w - - 0 1","go depth 2"]),
 ("KBvK", ["position fen 8/8/4k3/8/8/3KB3/8/8 w - - 0 1","go depth 3"]),
]:
    rc,out,err=uci(cmds, timeout=8)
    print(f"=== {label} rc={rc} err={err[:300]!r}")
    print(out[:2500])
