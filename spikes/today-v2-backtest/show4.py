import json, collections
rows=[json.loads(l) for l in open('g4.jsonl')]
by=collections.defaultdict(dict)
for r in rows: by[r['name']][r['period']]=r
out=[]
for n,d in by.items():
  if len(d)<3: continue
  w,a,b=d['whole'],d['h1'],d['h2']
  out.append((min(a['cagr'],b['cagr']),n,w,a,b))
out.sort(key=lambda x:-x[2]['cagr'])
print(f"{'name':28} {'whole':>6} {'mdd':>6} {'h1':>6} {'h1dd':>6} {'h2':>6} {'h2dd':>6} {'min':>6} tr/y LT%")
for m,n,w,a,b in out:
  print(f"{n[:28]:28} {w['cagr']:6} {w['mdd']:6} {a['cagr']:6} {a['mdd']:6} {b['cagr']:6} {b['mdd']:6} {m:6} {w['trades_yr']:5} {w['lt_share']}")
