#!/usr/bin/env python3
"""Throwaway AMFI fetch and inspect script for the Phase 0 format spike.

Stdlib only. Network subcommands save the raw body under --out (default ./raw)
and print status, redirect chain, headers and the IST time of the fetch.
`analyze` works offline on any saved NAVAll.txt or fixture.

    python3 spikes/amfi/fetch.py navall
    python3 spikes/amfi/fetch.py history --from 01-Nov-2026 --to 05-Nov-2026 --mf 3
    python3 spikes/amfi/fetch.py history-day --date 30-Oct-2026
    python3 spikes/amfi/fetch.py ter --month 11-2026
    python3 spikes/amfi/fetch.py analyze spikes/amfi/fixtures/navall-sample.txt
"""
import argparse
import collections
import datetime as dt
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (compatible; research-spike)"
NAVALL_URL = "https://www.amfiindia.com/spages/NAVAll.txt"
HISTORY_URL = "https://portal.amfiindia.com/DownloadNAVHistoryReport_Po.aspx"
TER_URL = "https://www.amfiindia.com/api/populate-te-rdata-revised"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
TYPE_LINE = re.compile(r"^(Open Ended|Close Ended|Interval Fund) Schemes ?\(")
ISIN = re.compile(r"^IN[A-Z0-9]{10}$")


class _LogRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self):
        self.chain = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.chain.append((code, req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def get(url, out_dir, name, follow=True):
    import os

    handler = _LogRedirects()
    handlers = [handler] if follow else [handler, _NoRedirect()]
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    now = dt.datetime.now(IST)
    try:
        resp = opener.open(req, timeout=120)
    except urllib.error.HTTPError as e:
        resp = e
    body = resp.read()
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, name)
    with open(path, "wb") as f:
        f.write(body)
    print(f"fetched at {now:%Y-%m-%d %H:%M:%S} IST")
    print(f"requested {url}")
    for code, src, dst in handler.chain:
        print(f"redirect {code} {src} -> {dst}")
    print(f"final {getattr(resp, 'url', url)} status {resp.status if hasattr(resp, 'status') else resp.code}")
    for k, v in resp.headers.items():
        print(f"  {k}: {v}")
    print(f"saved {len(body)} bytes to {path}")
    return body


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def analyze(path):
    raw = open(path, "rb").read()
    text = raw.decode("utf-8")
    crlf, lf = raw.count(b"\r\n"), raw.count(b"\n")
    print(f"bytes {len(raw)} crlf {crlf} lf {lf} utf8 ok")
    lines = text.split("\r\n")
    print("header:", lines[0])
    ncols = lines[0].count(";")
    rows, kinds = [], collections.Counter()
    for l in lines[1:]:
        if l.strip() == "":
            kinds["blank_or_space_only"] += 1
        elif l.count(";") == ncols:
            rows.append(l.split(";"))
        elif TYPE_LINE.match(l):
            kinds["category_line"] += 1
        elif ";" not in l:
            kinds["amc_line"] += 1
        else:
            kinds["unexpected"] += 1
            print("unexpected line:", repr(l))
    print("line kinds", dict(kinds), "data rows", len(rows))
    dates = [dt.datetime.strptime(r[ncols], "%d-%b-%Y").date() for r in rows]
    if dates:
        latest = max(dates)
        stale = sum(1 for d in dates if d < latest)
        print(f"latest date {latest}, rows older than latest {stale}")
    print("isin1 dash", sum(1 for r in rows if r[1] == "-"))
    print("isin2 not ISIN-shaped", collections.Counter(r[2] for r in rows if not ISIN.match(r[2])).most_common(6))
    print("nav zero", sum(1 for r in rows if float(r[ncols - 1]) == 0))
    print("duplicate scheme codes", len(rows) - len({r[0] for r in rows}))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", default="raw", help="directory for saved raw files (default ./raw)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("navall", help="fetch NAVAll.txt, following redirects")
    h = sub.add_parser("history", help="NAV history for one fund house and a date window")
    h.add_argument("--from", dest="frm", required=True, help="DD-Mon-YYYY")
    h.add_argument("--to", required=True, help="DD-Mon-YYYY")
    h.add_argument("--mf", required=True, help="AMC id, e.g. 3 for Aditya Birla Sun Life")
    h.add_argument("--tp", choices=["1", "2", "3"], help="1 open ended, 2 close ended, 3 interval")
    d = sub.add_parser("history-day", help="all schemes for a single date (no mf, no todt)")
    d.add_argument("--date", required=True, help="DD-Mon-YYYY")
    t = sub.add_parser("ter", help="TER workbook for one month, all AMCs and categories")
    t.add_argument("--month", required=True, help="MM-YYYY")
    a = sub.add_parser("analyze", help="offline counts for a NAVAll.txt style file")
    a.add_argument("file")
    args = p.parse_args()

    if args.cmd == "navall":
        get(NAVALL_URL, args.out, "NAVAll.txt")
    elif args.cmd == "history":
        q = {"frmdt": args.frm, "todt": args.to, "mf": args.mf}
        if args.tp:
            q["tp"] = args.tp
        get(f"{HISTORY_URL}?{urllib.parse.urlencode(q)}", args.out, f"history-{args.mf}-{args.frm}-{args.to}.txt", follow=False)
    elif args.cmd == "history-day":
        get(f"{HISTORY_URL}?{urllib.parse.urlencode({'frmdt': args.date})}", args.out, f"history-all-{args.date}.txt", follow=False)
    elif args.cmd == "ter":
        q = {"MF_ID": "All", "Month": args.month, "strCat": "-1", "strType": "-1", "excel": "true"}
        get(f"{TER_URL}?{urllib.parse.urlencode(q)}", args.out, f"ter-{args.month}.xlsx")
    else:
        analyze(args.file)


if __name__ == "__main__":
    sys.exit(main())
