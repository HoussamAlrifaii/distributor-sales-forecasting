"""Project settings: every path and constant lives here, so no other module hard-codes them."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Data never goes into git (see .gitignore).
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
DB_PATH = DATA_DIR / "sales.duckdb"
MANIFEST_PATH = RAW_DIR / "manifest.json"

SQL_DIR = ROOT / "sql"
BUILD_TABLES_SQL = SQL_DIR / "build_tables.sql"

# Iowa Data Hub publishes one dataset per year (licence: CC BY 4.0).
# Dataset IDs come from https://data.iowa.gov/catalog/dataset/<id>.
DOWNLOAD_URL = "https://data.iowa.gov/api/dataset-download?path=datasets%2F{dataset_id}%2Frows.csv"
DATASET_IDS = {
    2018: 1255,
    2019: 1256,
    2020: 1257,
    2021: 1258,
    2022: 1259,
    2023: 1260,
    2024: 1261,
    2025: 1262,
    2026: 1263,
}

# A cut-off download cannot be resumed (the server does not support it), so it is retried from zero.
DOWNLOAD_ATTEMPTS = 3

# A month counts as complete only if its last order date is this close to
# the month end. A half-published month would look like a sales crash.
COMPLETE_MONTH_MAX_GAP_DAYS = 3

# Columns we keep from the raw CSV and their types; the rest is dropped to save
# disk space. Bottle cost and retail price are dropped on purpose: they are
# blank in the source for every order before mid-2025.
RAW_COLUMNS = {
    "invoice_id": "VARCHAR",
    "ordered_on": "DATE",
    "store_no": "VARCHAR",
    "store_name": "VARCHAR",
    "store_city": "VARCHAR",
    "county_name": "VARCHAR",
    "category_name": "VARCHAR",
    "vendor_name": "VARCHAR",
    "item_no": "VARCHAR",
    "im_desc": "VARCHAR",
    "sales_bottles": "BIGINT",
    "sales_dollars": "DOUBLE",
    "sales_liters": "DOUBLE",
}
