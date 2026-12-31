"""Iteration 6's second half: the council's two fill findings. A placed buy keeps its slot, and
what a filled buy pays, for v2 and the rule it replaced. Run as `grid7.py out.jsonl`."""
import json
import sys
from dataclasses import replace as R
from multiprocessing import Pool

import bt

W = bt.Cfg("v2", mode="rank", trims=False, most_sales=None, most_buys=None, order_slots=None, regime="bear", slots=12, buy_rank=15, hold_rank=60)
V1 = R(bt.BASE, name="v1")
SPANS = [("whole", "2006-06-01", None), ("h1", "2006-06-01", "2016-05-31"), ("h2", "2016-06-01", None)]
LIMITS = [dict(limit_pct=x) for x in (-3.0, -2.0, -1.0, 0.0, 0.5, 2.0, 3.0, 5.0)]
HIGHS = [dict(high_from=-1.0), dict(high_from=-3.0), dict(high_to=-3.0)]
RUNS = [R(W, name="v2 slot kept " + (",".join(f"{a}={b}" for a, b in kw.items()) or "as built"), reserve=True, **kw) for kw in ({}, *LIMITS, *HIGHS)]
RUNS += [R(c, name=f"{c.name} slot kept fill={f}", reserve=True, fill=f) for f in ("limit", "close") for c in (V1, W)]
RUNS += [R(W, name=f"v2 slot kept fill={f} high_from=-1.0", reserve=True, fill=f, high_from=-1.0) for f in ("limit", "close")]


def one(job):
    cfg, (tag, start, end) = job
    found, _ = bt.run(cfg, start=start, end=end)
    return {k: (float(v) if hasattr(v, "item") else v) for k, v in found.items()} | {"tag": tag}


if __name__ == "__main__":
    only = sys.argv[2] if len(sys.argv) > 2 else ""
    jobs = [(c, s) for c in RUNS if only in c.name for s in SPANS]
    with Pool(2) as pool, open(sys.argv[1], "a") as out:
        for row in pool.imap(one, jobs):
            out.write(json.dumps(row) + "\n")
