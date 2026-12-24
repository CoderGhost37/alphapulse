import json, sys, bt
from dataclasses import replace as R
B2=bt.Cfg("rank",mode="rank",trims=False,most_sales=None,most_buys=None,order_slots=None)
centers=[(10,10,40),(12,12,60),(12,20,60),(15,15,60),(20,20,60)]
mods=[("plain",{}),("invATR",dict(sizing="invatr")),("momW",dict(sizing="mom")),("bear gate",dict(regime="bear")),
("full gate",dict(regime="full")),("stop w40 wait",dict(stop=("w40",),stop_waits=True,cooldown=10)),
("stop 4ATR wait",dict(stop=("atr",4.0),stop_waits=True,cooldown=10)),("stop 5ATR wait",dict(stop=("atr",5.0),stop_waits=True,cooldown=10)),
("exit e200",dict(trend_exit="e200")),("exit rank only",dict(trend_exit="none")),("no LT wait",dict(young_wait=False)),
("raw score",dict(score="raw")),("paced 3s/2b",dict(most_sales=3,most_buys=2))]
out=open(sys.argv[1],'w')
for n,br,hr in centers:
  for label,kw in mods:
    c=R(B2,name=f"s{n} b{br} h{hr} | {label}",slots=n,buy_rank=br,hold_rank=hr,**kw)
    r,_=bt.run(c); r.update(slots=n,buy=br,hold=hr,mod=label)
    out.write(json.dumps({k:(float(v) if hasattr(v,'item') else v) for k,v in r.items()})+"\n"); out.flush()
