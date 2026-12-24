import json, sys, bt
from dataclasses import replace as R
B2=bt.Cfg("rank",mode="rank",trims=False,most_sales=None,most_buys=None,order_slots=None,regime="bear")
P=[("whole","2006-06-01",None),("h1","2006-06-01","2016-05-31"),("h2","2016-06-01",None)]
out=open(sys.argv[1],'w')
def emit(c,**kw):
  for p,s,e in P:
    r,_=bt.run(c,start=s,end=e); r.update(period=p,**kw)
    out.write(json.dumps({k:(float(v) if hasattr(v,'item') else v) for k,v in r.items()})+"\n"); out.flush()
emit(bt.BASE,slots=20,buy=20,hold=0,score="live",gate="none")
emit(R(bt.BASE,name="A1b live + bear gate",regime="bear"),slots=20,buy=20,hold=0,score="live",gate="bear")
for sc in ["t3","t2"]:
  for n in [10,12,15]:
    for br in sorted({n,15,20} - {x for x in (10,12) if x<n}):
      if br<n: continue
      for hr in [40,60]:
        emit(R(B2,name=f"{sc} s{n} b{br} h{hr} bear",score=sc,slots=n,buy_rank=br,hold_rank=hr),slots=n,buy=br,hold=hr,score=sc,gate="bear")
