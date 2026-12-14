import json,statistics
def load(p):
 d=json.load(open(p)); return {s['name']:s for s in d['scenarios']}
B={}; B.update(load('tests/results/s7_before.json')); B.update(load('tests/results/s7_before2.json')); B.update(load('tests/results/s7_beforeB.json'))
A={}; A.update(load('tests/results/s7_after.json')); A.update(load('tests/results/s7_after2.json'))
def med(s):
 if not s: return '-'
 if 'median_ms' in s and s['median_ms'] is not None: return s['median_ms']
 lats=[r['latency_ms'] for r in s.get('runs',[]) if r.get('ok') and r.get('latency_ms') is not None]
 return round(statistics.median(lats),1) if lats else ('TIMEOUT' if s.get('runs') else '-')
def bm(s):
 if not s: return '-'
 for r in s.get('runs',[]):
  if r.get('bestmove'): return r['bestmove']
 return '-'
def lastinfo(s):
 if not s: return '-'
 for r in s.get('runs',[]):
  if r.get('infos'): return r['infos'][-1]
 return '-'
names=sorted(set(B)|set(A), key=lambda x:(list(B).index(x) if x in B else 999))
for n in names:
 print(f"{n}\n  before med={med(B.get(n))} bm={bm(B.get(n))} last={lastinfo(B.get(n))}\n  after  med={med(A.get(n))} bm={bm(A.get(n))} last={lastinfo(A.get(n))}")
