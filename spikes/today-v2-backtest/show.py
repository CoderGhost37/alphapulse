import json,sys
rows=[]
for f in sys.argv[1:]:
  try: rows+=[json.loads(l) for l in open(f)]
  except FileNotFoundError: pass
rows.sort(key=lambda r:-r['cagr'])
for r in rows: print(f"{r['name'][:56]:56} cagr {r['cagr']:6} mdd {r['mdd']:6} cal {r['calmar']:5} sh {r['sharpe']:5} tr/y {r['trades_yr']:5} LT% {r['lt_share']:5} x{r['multiple']:6} held {r['avg_held']:4} cash {r['avg_cash']:4} stops {r['stops']}")
