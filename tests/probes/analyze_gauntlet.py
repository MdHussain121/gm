"""Fit GM Elo from gauntlet summaries: levels (nominal Elo) + score p.
Model p_i = 1/(1+10^(-(G-E_i)/400)). Fit G by grid search minimising
sum n_i * (p_i - model_i)^2 / max(model_i(1-model_i),eps) approx (chi2-ish),
also report bracketing linear interpolation where p crosses 0.5.
Usage: python tests/probes/analyze_gauntlet.py tests/results/matches/gauntlet_1500/summary.json ... (with --elo 1500 per file via dir name gauntlet_<elo>)
"""
import json, math, sys
from pathlib import Path
rows=[]
for a in sys.argv[1:]:
    p=Path(a); d=json.loads(p.read_text())
    # nominal elo from dir name gauntlet_<int>
    elo=None
    for tok in p.parent.name.replace("_"," ").split():
        if tok.isdigit(): elo=int(tok)
    if elo is None: print("skip (no elo in dir name)",p); continue
    rows.append((elo,d))
    w,dr,l=d["wdl_a"]; n=d["n_games"]
    print(f"Elo {elo}: W/D/L={w}/{dr}/{l} n={n} p={d['p']:.3f} relElo={d['elo']:.1f}±{1.96*d['se_elo']:.1f} absGM={elo+d['elo']:.1f} crashes A={d['engine_a']['crashes']} B={d['engine_b']['crashes']}")
rows.sort()
def sse(G):
    s=0.0
    for e,d in rows:
        m=1/(1+10**(-(G-e)/400)); s+= d["n_games"]*(d["p"]-m)**2/max(m*(1-m),1e-6)
    return s
best=min((sse(G/10),G/10) for G in range(0,40001))
print(f"fit GM Elo (grid, chi2-weighted): {best[1]:.1f}")
# bracketing interpolation on p vs E (p decreasing in E)
for (e1,d1),(e2,d2) in zip(rows,rows[1:]):
    if d1["p"]>=0.5>=d2["p"] and d1["p"]!=d2["p"]:
        G=e1+(d1["p"]-0.5)*(e2-e1)/(d1["p"]-d2["p"])
        print(f"bracketing interpolation between {e1} (p={d1['p']:.3f}) and {e2} (p={d2['p']:.3f}): GM Elo = {G:.1f}")
# weighted mean of per-level absolute estimates (weights 1/se^2-clamped)
ws=[]; xs=[]
for e,d in rows:
    if d["se_elo"]>0 and 0<d["p"]<1:
        ws.append(1/d["se_elo"]**2); xs.append(e+d["elo"])
if ws:
    m=sum(w*x for w,x in zip(ws,xs))/sum(ws); se=math.sqrt(1/sum(ws))
    print(f"inverse-variance weighted mean of per-level absolute Elo: {m:.1f} ± {1.96*se:.1f} (95%)")
