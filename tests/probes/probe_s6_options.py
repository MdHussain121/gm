"""Section 6 proof: fresh-process UCI depth-10 startpos node counts, default vs RfpMargin=200.
Also lists advertised options. Run: python tests/probes/probe_s6_options.py tests/bin/gm6_default.exe"""
import subprocess, threading, queue, time, sys, re
exe = sys.argv[1] if len(sys.argv) > 1 else "tests/bin/gm6_default.exe"
def run(extra):
    p = subprocess.Popen([exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    q = queue.Queue()
    def rd():
        for l in p.stdout: q.put(l.rstrip())
        q.put(None)
    threading.Thread(target=rd, daemon=True).start()
    def send(s): p.stdin.write(s+"\n"); p.stdin.flush()
    def wait(pred, timeout=30):
        lines=[]; end=time.time()+timeout
        while time.time()<end:
            try: l=q.get(timeout=0.2)
            except queue.Empty: continue
            if l is None: break
            lines.append(l)
            if pred(l): return lines
        return lines
    send("uci"); lines = wait(lambda l: l=="uciok")
    opts = [l for l in lines if l.startswith("option name")]
    send("isready"); wait(lambda l: l=="readyok")
    if extra: send(extra); send("isready"); wait(lambda l: l=="readyok")
    send("position startpos"); send("go depth 10")
    lines = wait(lambda l: l.startswith("bestmove"))
    infos = [l for l in lines if l.startswith("info depth 10")]
    send("quit"); time.sleep(0.2)
    try: p.wait(timeout=2)
    except Exception: p.kill()
    return opts, (infos[-1] if infos else "NOINFO"), [l for l in lines if l.startswith("bestmove")]
opts_def, res_def, bm_def = run(None)
print("OPTIONS:")
for o in opts_def: print(" ", o)
print("default      :", res_def, bm_def)
opts_r, res_r, bm_r = run("setoption name RfpMargin value 200")
print("RfpMargin=200:", res_r, bm_r)
def nodes(s):
    m = re.search(r"\bnodes (\d+)", s); return int(m.group(1)) if m else None
nd, nr = nodes(res_def), nodes(res_r)
if nd and nr: print(f"nodes default={nd} RfpMargin200={nr} delta={nr-nd} ({100.0*(nr-nd)/nd:.1f}%)")
