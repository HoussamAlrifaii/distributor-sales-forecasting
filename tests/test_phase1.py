"""Phase 1 tests: download helpers, the SQL tables and the quality checks.

Every test runs on a few hand-made rows, so the suite needs no internet and
no real data. The rows reproduce the real problems found in the source:
duplicate rows, two invoice ID formats, reused invoice numbers, renamed categories.
"""

import zipfile
from datetime import date

import duckdb
import pytest

from src import config, ingest, quality

COLUMNS = list(config.RAW_COLUMNS)


def line(invoice_id, ordered_on, store_no, category_name, bottles=12, dollars=120.0):
    """One raw order line with only the fields the tests care about filled in."""
    return {
        "invoice_id": invoice_id,
        "ordered_on": ordered_on,
        "store_no": store_no,
        "store_name": f"STORE {store_no}",
        "store_city": "DES MOINES",
        "county_name": "POLK",
        "category_name": category_name,
        "vendor_name": "VENDOR",
        "item_no": "1",
        "im_desc": "ITEM",
        "sales_bottles": bottles,
        "sales_dollars": dollars,
        "sales_liters": bottles * 0.75,
    }


def build_db(lines):
    """Load lines as `raw_sales` into an in-memory DuckDB and run the real SQL file."""
    con = duckdb.connect()
    types = ", ".join(f"{c} {t}" for c, t in config.RAW_COLUMNS.items())
    con.execute(f"CREATE TABLE raw_sales ({types})")
    placeholders = ", ".join("?" for _ in COLUMNS)
    con.executemany(
        f"INSERT INTO raw_sales VALUES ({placeholders})", [[row[c] for c in COLUMNS] for row in lines]
    )
    con.execute(config.BUILD_TABLES_SQL.read_text())
    return con


@pytest.fixture
def clean_db():
    lines = [
        # Old format (invoice + line suffix): two lines of the same order.
        line("INV-45310800001", date(2022, 3, 6), "2521", "AMERICAN VODKAS"),
        line("INV-45310800002", date(2022, 3, 6), "2521", "WHISKEY LIQUEUR"),
        # Same invoice number reused months later by another store: a different order.
        line("INV-45310800003", date(2022, 4, 27), "4083", "STRAIGHT BOURBON WHISKIES"),
        # Exact duplicate of the first line, as found in the yearly exports.
        line("INV-45310800001", date(2022, 3, 6), "2521", "AMERICAN VODKAS"),
        # New format (invoice only): two lines, one order.
        line("INV-868250", date(2022, 5, 2), "2521", "IMPORTED DRY GINS"),
        line("INV-868250", date(2022, 5, 2), "2521", "NEUTRAL GRAIN SPIRITS"),
        # A return.
        line("INV-868251", date(2022, 5, 3), "4083", "SPICED RUM", bottles=-2, dollars=-20.0),
    ]
    return build_db(lines)


# ---------- ingest helpers ----------

@pytest.mark.parametrize(
    "max_date, expected",
    [
        (date(2026, 10, 30), date(2026, 10, 1)),  # 1 day before month end: complete
        (date(2026, 10, 15), date(2026, 9, 1)),   # half month: use the previous one
        (date(2026, 1, 10), date(2025, 12, 1)),   # rolls back across the year boundary
    ],
)
def test_last_complete_month(max_date, expected):
    assert ingest.last_complete_month(max_date) == expected


def test_only_current_year_is_redownloaded(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RAW_DIR", tmp_path)
    (tmp_path / "sales_2024.parquet").touch()
    assert not ingest.needs_download(2024, current_year=2026)  # closed year, already on disk
    assert ingest.needs_download(2025, current_year=2026)      # missing
    assert ingest.needs_download(2026, current_year=2026)      # current year, always refreshed


def test_csv_zip_to_parquet_keeps_needed_columns_with_fixed_types(tmp_path):
    csv_text = (
        "invoice_id,ordered_on,store_no,store_name,store_address,store_city,county_name,"
        "category_name,vendor_name,item_no,im_desc,state_bottle_retail,sales_bottles,"
        "sales_dollars,sales_liters\n"
        "INV-1,2026-01-02,5444,SHOP,1 MAIN ST,AMES,STORY,AMERICAN VODKAS,DIAGEO,88296,X,,12,150.0,9.0\n"
    )
    zip_path = tmp_path / "sales_2026.zip"
    with zipfile.ZipFile(zip_path, "w") as z:
        z.writestr("part_0001.csv", csv_text)

    parquet_file = tmp_path / "sales_2026.parquet"
    assert ingest.csv_zip_to_parquet(zip_path, parquet_file) == 1

    con = duckdb.connect()
    rows = con.execute(f"DESCRIBE SELECT * FROM '{parquet_file.as_posix()}'").fetchall()
    schema = {name: dtype for name, dtype, *_ in rows}
    assert list(schema) == COLUMNS                 # unneeded columns dropped
    assert schema["store_no"] == "VARCHAR"         # store number stays text in every year
    assert schema["ordered_on"] == "DATE"


def test_html_instead_of_zip_gives_clear_error(tmp_path):
    fake = tmp_path / "sales_2018.zip"
    fake.write_text("<html>Access denied by proxy</html>")
    with pytest.raises(RuntimeError, match="web page"):
        ingest.check_is_zip(fake, "text/html")
    assert not fake.exists()  # the bad file is removed so the next run retries


def test_cut_off_zip_is_reported_as_incomplete(tmp_path):
    full = tmp_path / "full.zip"
    with zipfile.ZipFile(full, "w") as z:
        z.writestr("part_0001.csv", "a,b\n" * 10_000)
    cut = tmp_path / "cut.zip"
    cut.write_bytes(full.read_bytes()[:500])  # same start ("PK"), missing the end
    with pytest.raises(RuntimeError, match="Download incomplete"):
        ingest.check_is_zip(cut, "application/zip")


def test_download_is_retried_after_a_failure(tmp_path, monkeypatch):
    calls = []

    def flaky_download(url, target):
        calls.append(url)
        if len(calls) < 3:
            raise RuntimeError("Download incomplete")

    monkeypatch.setattr(ingest, "download_file", flaky_download)
    ingest.download_with_retries("http://example", tmp_path / "x.zip", attempts=3)
    assert len(calls) == 3  # two failures, then success


# ---------- SQL tables ----------

def test_exact_duplicates_are_removed(clean_db):
    assert clean_db.execute("SELECT count(*) FROM raw_sales").fetchone()[0] == 7
    assert clean_db.execute("SELECT count(*) FROM clean_sales").fetchone()[0] == 6


def test_category_families(clean_db):
    families = dict(clean_db.execute("SELECT DISTINCT category_name, category_family FROM clean_sales").fetchall())
    assert families["AMERICAN VODKAS"] == "Vodka"
    assert families["WHISKEY LIQUEUR"] == "Liqueurs & Schnapps"  # liqueur rule wins over whiskey
    assert families["STRAIGHT BOURBON WHISKIES"] == "Whiskey"
    assert families["IMPORTED DRY GINS"] == "Gin"
    assert families["NEUTRAL GRAIN SPIRITS"] == "Other Spirits"  # "GRAIN" must not match gin
    assert families["SPICED RUM"] == "Rum"


def test_order_ids_handle_both_formats_and_reused_numbers(clean_db):
    invoice_numbers = {r[0] for r in clean_db.execute("SELECT invoice_no FROM clean_sales").fetchall()}
    assert invoice_numbers == {"INV-453108", "INV-868250", "INV-868251"}
    # INV-453108 is two different orders (reused number), INV-868250 is one order with two lines.
    assert clean_db.execute("SELECT count(DISTINCT order_id) FROM clean_sales").fetchone()[0] == 4


def test_monthly_table_counts_orders_not_lines(clean_db):
    row = clean_db.execute(
        "SELECT n_orders, n_lines FROM store_category_month WHERE store_no = '2521' AND month = '2022-05-01'"
        " AND category_family = 'Gin'"
    ).fetchone()
    assert row == (1, 1)
    may_orders = clean_db.execute(
        "SELECT sum(n_orders) FROM store_orders WHERE store_no = '2521' AND ordered_on = '2022-05-02'"
    ).fetchone()[0]
    assert may_orders == 1  # two lines, one order


# ---------- quality checks ----------

def test_all_checks_pass_on_healthy_data():
    con = build_db([
        line("INV-1", date(2024, 1, 5), "1", "AMERICAN VODKAS"),
        line("INV-2", date(2024, 2, 5), "1", "SPICED RUM"),
        line("INV-3", date(2024, 3, 5), "2", "IMPORTED DRY GINS"),
    ])
    failed = [c.name for c in (check(con) for check in quality.ALL_CHECKS) if not c.passed]
    assert failed == []


def test_reused_invoice_number_is_measured(clean_db):
    # 1 of the 3 invoice numbers in the fixture is reused.
    result = quality.check_reused_invoice_numbers(clean_db)
    assert result.detail == "33.33% of invoice numbers"


def test_missing_month_is_detected():
    con = build_db([
        line("INV-1", date(2024, 1, 5), "1", "AMERICAN VODKAS"),
        line("INV-2", date(2024, 3, 5), "1", "AMERICAN VODKAS"),  # February has no sales
    ])
    result = quality.check_no_missing_months(con)
    assert not result.passed
    assert result.detail == "1 missing months"


def test_null_amount_is_detected():
    con = build_db([line("INV-1", date(2024, 1, 5), "1", "AMERICAN VODKAS", dollars=None)])
    assert not quality.check_no_null_keys(con).passed


def test_sign_mismatch_is_detected():
    con = build_db([line("INV-1", date(2024, 1, 5), "1", "AMERICAN VODKAS", bottles=-3, dollars=30.0)])
    assert not quality.check_sign_consistency(con).passed
