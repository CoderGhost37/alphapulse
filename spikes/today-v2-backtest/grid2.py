import json, sys, bt
from dataclasses import replace as R
B2=bt.Cfg("rank",mode="rank",trims=False,most_sales=None,most_buys=None,order_slots=None)
out=open(sys.argv[1],'w')
for sc in ["t2","t3"]:
  for n in [10,12,15,20]:
    for br in sorted({n, max(n,15), 20}):
      for hr in [40,60,100]:
        c=R(B2,name=f"rank {sc} slots{n} buy{br} hold{hr}",score=sc,slots=n,buy_rank=br,hold_rank=hr)
        r,_=bt.run(c); r.update(slots=n,buy=br,hold=hr,score=sc)
        out.write(json.dumps({k:(float(v) if hasattr(v,'item') else v) for k,v in r.items()})+"\n"); out.flush()
