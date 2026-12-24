import json, sys, bt
from dataclasses import replace as R
B=bt.BASE
cfgs=[B,
 R(B,name="A1 +full regime gate",regime="full"),
 R(B,name="A1b +bear-only gate",regime="bear"),
 R(B,name="A2a no trims",trims=False),
 R(B,name="A2b no trims + invATR",trims=False,sizing="invatr"),
 R(B,name="A2c full gate + no trims + invATR",trims=False,sizing="invatr",regime="full"),
]
for s in [("atr",2.5),("atr",3.0),("atr",4.0),("w40",)]:
    cfgs.append(R(B,name=f"A3 no trims+invATR+stop {s}",trims=False,sizing="invatr",stop=s,cooldown=10))
    cfgs.append(R(B,name=f"A3 full gate+no trims+invATR+stop {s}",trims=False,sizing="invatr",regime="full",stop=s,cooldown=10))
out=open(sys.argv[1],'w')
for c in cfgs:
    r,_=bt.run(c); out.write(json.dumps({k:(float(v) if hasattr(v,'item') else v) for k,v in r.items()})+"\n"); out.flush()
