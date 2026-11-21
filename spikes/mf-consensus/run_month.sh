#!/usr/bin/env bash
# Parse two months, build the workbook for the later one and check it.
#   ./run_month.sh ../../.data/mf-consensus 2026-10 2026-09
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
data="$1" month="$2" previous="$3"
cd "$here"
# Files saved by hand join the manifests, then every stored file must match its record.
uv run -q fetch_month.py --data "$data" --record
uv run -q fetch_month.py --data "$data" --verify
uv run -q parse_portfolios.py --data "$data" --month "$previous"
uv run -q parse_portfolios.py --data "$data" --month "$month"
uv run -q build_workbook.py --data "$data" --month "$month" --previous "$previous"
uv run -q check_workbook.py --data "$data" --month "$previous" --holdings-only
uv run -q check_workbook.py --data "$data" --month "$month" --previous "$previous"
