import json, sys, bt
import numpy as np, pandas as pd
from dataclasses import replace as R
W=bt.Cfg("W: v2 t2 s12 b15 h60 bear",mode="rank",trims=False,most_sales=None,most_buys=None,order_slots=None,regime="bear",slots=12,buy_rank=15,hold_rank=60)
out=open(sys.argv[1],'w')
def emit(c,tag,start="2006-06-01",end=None,**kw):
  r,v=bt.run(c,start=start,end=end); r.update(tag=tag,**kw)
  out.write(json.dumps({k:(float(v) if hasattr(v,'item') else v) for k,v in r.items()})+"\n"); out.flush(); return v
# thirds
for s,e in [("2006-06-01","2012-12-31"),("2013-01-01","2019-12-31"),("2020-01-01",None)]:
  for c in [bt.BASE,W]: emit(c,"third",s,e)
# rolling 10y windows, a start each June
for y in range(2006,2017):
  for c in [bt.BASE,W]: emit(c,"roll10",f"{y}-06-01",f"{y+10}-05-31")
# neighbours
for kw in [dict(slots=10),dict(slots=15),dict(hold_rank=40),dict(hold_rank=80),dict(hold_rank=100),dict(buy_rank=20),dict(buy_rank=10),dict(regime="none"),dict(score="t3"),dict(young_wait=False),dict(sizing="invatr"),dict(stop=("atr",4.0),stop_waits=True,cooldown=10),dict(most_sales=3,most_buys=2)]:
  emit(R(W,name="W "+",".join(f"{k}={v}" for k,v in kw.items()),**kw),"nbr")
# slippage 0.5%
bt.SLIP=0.005
for c in [bt.BASE,W]: emit(R(c,name=c.name+" slip0.5%"),"slip")
bt.SLIP=0.002
# yearly returns, whole
vb=emit(bt.BASE,"whole"); vw=emit(W,"whole")
n5=pd.Series(bt.N500,index=bt.DAYS)
yr=pd.DataFrame({"base":vb.resample("YE").last().pct_change(),"v2":vw.resample("YE").last().pct_change(),"n500":n5[vb.index].resample("YE").last().pct_change()})
yr.to_csv("years.csv")
s0=bt.DAYS.searchsorted(pd.Timestamp("2006-06-01")); a=n5.iloc[s0]; b=n5.iloc[-1]; yrs=(bt.DAYS[-1]-bt.DAYS[s0]).days/365.25
print("n500 cagr", ((b/a)**(1/yrs)-1)*100, "mdd", ((n5.iloc[s0:]/n5.iloc[s0:].cummax())-1).min()*100)
pd.DataFrame({"base":vb,"v2":vw,"n500":n5[vb.index]/n5[vb.index].iloc[0]*600000}).to_csv("curves.csv")
