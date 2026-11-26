#!/usr/bin/env bash
# Build and check one month, or a range in chronological order under the same lock.
#   ./run_month.sh ../../.data/mf-consensus 2026-10 2026-09
#   ./run_month.sh --if-late ../../.data/mf-consensus 2026-10 2026-09
#   ./run_month.sh --through 2026-10 ../../.data/mf-consensus 2026-01
set -euo pipefail
late=false
through=
case "${1:-}" in
    --if-late) late=true; shift ;;
    --through) through="$2"; shift 2 ;;
esac
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
data="$1" month="$2" previous="${3:-}"
through="${through:-$month}"
if [[ ! "$month" =~ ^[0-9]{4}-(0[1-9]|1[0-2])$ ||
      ! "$through" =~ ^[0-9]{4}-(0[1-9]|1[0-2])$ || "$through" < "$month" ]]; then
    echo "Use YYYY-MM and a range end at or after the first month." >&2
    exit 2
fi
cd "$here"
run_spike() {
    uv run -q --no-project --with openpyxl --with xlrd --with pyxlsb --with xlsxwriter \
        python -I "$here/run_isolated.py" "$@"
}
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
# A file that lands after this marker triggers an --if-late rebuild.
touch "$started"
run_spike fetch_month.py --data "$data" --record
run_spike fetch_month.py --data "$data" --verify

if [ -n "$previous" ]; then
    run_spike parse_portfolios.py --data "$data" --month "$previous" --jobs 1
    run_spike check_workbook.py --data "$data" --month "$previous" --holdings-only
fi
while true; do
    comparison=()
    if [ -n "$previous" ]; then
        comparison=(--previous "$previous")
    fi
    run_spike parse_portfolios.py --data "$data" --month "$month" --jobs 1
    run_spike build_workbook.py --data "$data" --month "$month" "${comparison[@]}"
    run_spike check_workbook.py --data "$data" --month "$month" "${comparison[@]}"
    if [ "$month" = "$through" ]; then
        break
    fi
    previous="$month"
    month="$(date -d "$month-01 +1 month" +%Y-%m)"
    touch "$data/.run_month-$month.started"
done
