"""Data quality checks on the tables built by src/ingest.py.

Run:  python -m src.quality

Each check returns a Check(name, passed, detail). The script prints a short
data summary, then every check, and exits with code 1 if any check fails, so
a scheduled refresh stops instead of training on broken data.
"""

import sys
from collections import namedtuple

import duckdb

from src import config

Check = namedtuple("Check", ["name", "passed", "detail"])


def scalar(con, sql):
    return con.execute(sql).fetchone()[0]


def check_no_missing_months(con):
    """A gap in the monthly series would silently break lag features later."""
    missing = scalar(
        con,
        """
        WITH bounds AS (SELECT min(month) AS lo, max(month) AS hi FROM store_category_month),
        expected AS (
            SELECT unnest(generate_series(lo, hi, INTERVAL 1 MONTH))::DATE AS month FROM bounds
        )
        SELECT count(*) FROM expected
        WHERE month NOT IN (SELECT DISTINCT month FROM store_category_month)
        """,
    )
    return Check("no missing months", missing == 0, f"{missing} missing months")


def check_no_null_keys(con):
    nulls = scalar(
        con,
        """
        SELECT count(*) FROM clean_sales
        WHERE order_id IS NULL OR ordered_on IS NULL OR store_no IS NULL
           OR sales_dollars IS NULL OR sales_bottles IS NULL
        """,
    )
    return Check("no null keys or amounts", nulls == 0, f"{nulls:,} rows with nulls")


def check_no_duplicate_lines(con):
    """The raw export repeats rows; cleaning must remove every exact duplicate."""
    duplicates = scalar(
        con, "SELECT count(*) - (SELECT count(*) FROM (SELECT DISTINCT * FROM clean_sales)) FROM clean_sales"
    )
    return Check("no duplicate lines", duplicates == 0, f"{duplicates:,} duplicates left")


def check_reused_invoice_numbers(con, max_share=0.01):
    """Invoice numbers were reused in 2022, which is why order_id adds store and date.
    This check watches that the reuse stays rare; a jump would mean the source changed."""
    share = scalar(
        con,
        """
        SELECT avg(reused::INT) FROM (
            SELECT count(DISTINCT store_no) > 1 OR count(DISTINCT ordered_on) > 1 AS reused
            FROM clean_sales GROUP BY invoice_no
        )
        """,
    )
    return Check("reused invoice numbers below 1%", share < max_share, f"{share:.2%} of invoice numbers")


def check_returns_share(con, max_share=0.01):
    """Returns (negative bottles) are normal, but a spike means a data problem."""
    share = scalar(con, "SELECT avg((sales_bottles < 0)::INT) FROM clean_sales")
    return Check("returns below 1% of lines", share < max_share, f"{share:.3%} of lines are returns")


def check_sign_consistency(con, min_share=0.999):
    """Dollars and bottles should move together: a return is negative in both."""
    share = scalar(con, "SELECT avg((sign(sales_dollars) = sign(sales_bottles))::INT) FROM clean_sales")
    return Check("dollars and bottles have the same sign", share >= min_share, f"{share:.4%} of lines agree")


def check_unknown_category_share(con, max_share=0.005):
    share = scalar(
        con,
        """
        SELECT coalesce(sum(sales_dollars) FILTER (WHERE category_family = 'Unknown'), 0) / sum(sales_dollars)
        FROM clean_sales
        """,
    )
    return Check("unknown category below 0.5% of sales", share < max_share, f"{share:.3%} of sales")


def check_totals_reconcile(con, tolerance=1e-9):
    """Aggregation must not lose or double-count money."""
    lines = scalar(con, "SELECT sum(sales_dollars) FROM clean_sales")
    monthly = scalar(con, "SELECT sum(sales_dollars) FROM store_category_month")
    daily = scalar(con, "SELECT sum(sales_dollars) FROM store_orders")
    worst = max(abs(monthly - lines), abs(daily - lines)) / abs(lines)
    return Check("table totals match line total", worst < tolerance, f"max relative gap {worst:.1e}")


ALL_CHECKS = [
    check_no_missing_months,
    check_no_null_keys,
    check_no_duplicate_lines,
    check_reused_invoice_numbers,
    check_returns_share,
    check_sign_consistency,
    check_unknown_category_share,
    check_totals_reconcile,
]


def print_summary(con):
    raw_rows = scalar(con, "SELECT count(*) FROM raw_sales")
    clean_rows = scalar(con, "SELECT count(*) FROM clean_sales")
    first, last, months = con.execute(
        "SELECT min(month), max(month), count(DISTINCT month) FROM store_category_month"
    ).fetchone()
    stores = scalar(con, "SELECT count(*) FROM stores")
    sales = scalar(con, "SELECT sum(sales_dollars) FROM clean_sales")
    orders = scalar(con, "SELECT count(DISTINCT order_id) FROM clean_sales")
    print("DATA SUMMARY")
    print(f"  raw rows            {raw_rows:>14,}")
    print(f"  duplicates removed  {raw_rows - clean_rows:>14,}  ({(raw_rows - clean_rows) / raw_rows:.1%})")
    print(f"  clean order lines   {clean_rows:>14,}")
    print(f"  orders              {orders:>14,}")
    print(f"  stores              {stores:>14,}")
    print(f"  months              {months:>14}  ({first:%Y-%m} to {last:%Y-%m})")
    print(f"  total sales         ${sales / 1e9:>13.2f}B")
    print("  sales by category family:")
    rows = con.execute(
        """
        SELECT category_family, sum(sales_dollars) / (SELECT sum(sales_dollars) FROM clean_sales)
        FROM clean_sales GROUP BY 1 ORDER BY 2 DESC
        """
    ).fetchall()
    for family, share in rows:
        print(f"    {family:<34}{share:>6.1%}")


def run_checks(con):
    results = [check(con) for check in ALL_CHECKS]
    print("\nQUALITY CHECKS")
    for r in results:
        print(f"  {'PASS' if r.passed else 'FAIL'}  {r.name:<42} {r.detail}")
    return all(r.passed for r in results)


def main():
    with duckdb.connect(str(config.DB_PATH), read_only=True) as con:
        con.execute("SET enable_progress_bar = false")
        print_summary(con)
        all_passed = run_checks(con)
    print("\nAll checks passed." if all_passed else "\nSome checks FAILED.")
    sys.exit(0 if all_passed else 1)


if __name__ == "__main__":
    main()
