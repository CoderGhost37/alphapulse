"""Export the app's within-sector company scores for every Nifty 500 company, by ISIN.

Run it with the backend's environment and a database that holds fundamentals:

    DATABASE_URL=postgresql+psycopg://.../tier_a_verify \\
        uv run --project ../../backend python fundamentals.py --data ../../.data/mf-consensus --month 2026-10

It only reads. The scores are the funnel's Tier A metrics (`alphapulse.companies`), each
a Z against the company's own sector, so a bank is judged against banks. For each company
it also writes how many Tier A metrics its sector's set weighs, which of them have no score
and why, and the Tier B KPIs the app has no value for yet. Writes
parsed/<month>/fundamentals.csv, which build_workbook.py joins to the base list.
"""

import argparse
import csv
import pathlib
import sys
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.companies import scores
from alphapulse.db import create_db_engine
from alphapulse.models import Instrument, Sector
from alphapulse.settings import Settings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=pathlib.Path, required=True)
    parser.add_argument("--month", required=True)
    args = parser.parse_args()

    at = datetime.now(IST)
    engine = create_db_engine(Settings())
    rows = []
    metric_ids: list[str] = []
    with Session(engine) as session:
        isins = dict(session.execute(select(Instrument.id, Instrument.isin)).all())
        for sector in session.scalars(select(Sector).order_by(Sector.code)):
            scored = scores.sector_companies(session, sector.code, at)
            ranked = sum(1 for company in scored.companies if company.rank is not None)
            # A recommendation needs every Tier A metric the sector's set weighs.
            required = [entry for entry in scored.metric_set.entries if entry.metric is not None and entry.weight > 0]
            not_on_file = [entry.label for entry in scored.metric_set.entries if entry.metric is None]
            for company in scored.companies:
                values = {}
                for metric_id, score in company.scores.items():
                    if metric_id not in metric_ids:
                        metric_ids.append(metric_id)
                    values[metric_id] = "" if score.raw is None else str(score.raw)
                missing = [f"{entry.label}: {company.scores[entry.id].reason}" for entry in required if company.scores[entry.id].z is None]
                rows.append(
                    {
                        "isin": isins[company.instrument_id],
                        "symbol": company.symbol or "",
                        "name": company.name,
                        "sector": sector.name,
                        "industry_group": sector.nse_industry,
                        "composite_z": "" if company.composite is None else str(company.composite),
                        "sector_rank": company.rank or "",
                        "sector_ranked": ranked,
                        "metrics_used": company.metrics_used,
                        "partial": int(company.partial),
                        "required": len(required),
                        "missing": " | ".join(missing),
                        "not_on_file": " | ".join(not_on_file),
                        **values,
                    }
                )
    out = args.data / "parsed" / args.month / "fundamentals.csv"
    with out.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["isin", "symbol", "name", "sector", "industry_group", "composite_z", "sector_rank", "sector_ranked", "metrics_used", "partial", "required", "missing", "not_on_file", *metric_ids], restval="")
        writer.writeheader()
        writer.writerows(rows)
    print(f"wrote {out}: {len(rows)} companies, {sum(1 for row in rows if row['composite_z'])} with a composite score, as known at {at:%Y-%m-%d %H:%M} IST")
    return 0


if __name__ == "__main__":
    sys.exit(main())
