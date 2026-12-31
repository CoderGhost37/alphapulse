import json, sys, bt
from dataclasses import replace as R
W=bt.Cfg("v2",mode="rank",trims=False,most_sales=None,most_buys=None,order_slots=None,regime="bear",slots=12,buy_rank=15,hold_rank=60)
V=[{},
 dict(high_from=-1.0),dict(high_from=-3.0),dict(high_from=-5.0),dict(high_from=-10.0),
 dict(high_to=-3.0),dict(high_to=-5.0),dict(high_to=-10.0),dict(high_to=-20.0),dict(no_banks=True),
 dict(limit_pct=-3.0),dict(limit_pct=-2.0),dict(limit_pct=-1.0),dict(limit_pct=0.0),dict(limit_pct=0.5),dict(limit_pct=2.0),dict(limit_pct=3.0),dict(limit_pct=5.0),dict(limit_pct=None),
 dict(same_day=True)]
out=open(sys.argv[1],'w')
for kw in V:
  c=R(W,name="v2 "+(",".join(f"{k}={v}" for k,v in kw.items()) or "as built"),**kw)
  for tag,s,e in [("whole","2006-06-01",None),("h1","2006-06-01","2016-05-31"),("h2","2016-06-01",None)]:
    r,_=bt.run(c,start=s,end=e); r["tag"]=tag
    out.write(json.dumps({k:(float(v) if hasattr(v,'item') else v) for k,v in r.items()})+"\n"); out.flush()
