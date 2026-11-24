#!/usr/bin/env bash
# Parse two months, build the workbook for the later one and check it.
#   ./run_month.sh ../../.data/mf-consensus 2026-10 2026-09
#   ./run_month.sh --if-late ../../.data/mf-consensus 2026-10 2026-09
# --if-late builds only when a file for the month landed after the month's last build started.
# Before the month's first build it builds nothing, since the monthly run takes every file.
# Builds of one store take turns, so the Mac's rebuild and the monthly run never overlap.
set -euo pipefail
late=false
if [ "${1:-}" = "--if-late" ]; then
    late=true
    shift
fi
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
data="$1" month="$2" previous="$3"
cd "$here"
exec 9>>"$data/.run_month.lock"
flock 9
started="$data/.run_month-$month.started"
if $late; then
    if [ ! -e "$started" ]; then
        echo "No build of $month has run yet, so the monthly run takes the new files."
        exit 0
    fi
    if [ -z "$(find "$data/raw" -path "$data/raw/*/$month/*" -type f -newer "$started" -print -quit)" ]; then
        echo "Every file for $month was in its last build."
        exit 0
    fi
    echo "A file for $month landed after its last build started, so it builds again."
fi
# Written as the build starts, so a file that lands while it runs is newer and --if-late takes it.
touch "$started"
# Files saved by hand join the manifests, then every stored file must match its record.
uv run -q fetch_month.py --data "$data" --record
uv run -q fetch_month.py --data "$data" --verify
uv run -q parse_portfolios.py --data "$data" --month "$previous"
uv run -q parse_portfolios.py --data "$data" --month "$month"
uv run -q build_workbook.py --data "$data" --month "$month" --previous "$previous"
uv run -q check_workbook.py --data "$data" --month "$previous" --holdings-only
uv run -q check_workbook.py --data "$data" --month "$month" --previous "$previous"
