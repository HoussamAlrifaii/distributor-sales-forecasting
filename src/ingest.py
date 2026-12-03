"""Download Iowa liquor sales and build the monthly tables in DuckDB.

Run:  python -m src.ingest

Flow:
1. For each year, download the zip of CSV parts from the Iowa Data Hub.
2. Convert it to one Parquet file per year (smaller, typed, fast to query).
3. Load all years into DuckDB, keep complete months only, run sql/build_tables.sql.

Closed years are downloaded once. The current year is re-downloaded every
run because the state appends a new month to it each month.
"""

import calendar
import hashlib
import json
import shutil
import zipfile
from datetime import datetime, timedelta

import duckdb
import requests

from src import config


def sha256_of(path):
    """Fingerprint a file so a later run can tell if the source data changed."""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parquet_path(year):
    return config.RAW_DIR / f"sales_{year}.parquet"


def needs_download(year, current_year):
    """Closed years never change; the current year grows every month."""
    return year == current_year or not parquet_path(year).exists()


def download_file(url, target):
    """Stream to disk: a yearly file is ~500 MB, too big to hold in memory."""
    with requests.get(url, stream=True, timeout=600) as response:
        response.raise_for_status()
        content_type = response.headers.get("Content-Type", "unknown")
        downloaded_mb = 0
        with open(target, "wb") as f:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                f.write(chunk)
                downloaded_mb += len(chunk) / 1024 / 1024
                # Show progress so a slow connection does not look frozen.
                print(f"\r  {downloaded_mb:,.0f} MB downloaded", end="", flush=True)
        print()
    check_is_zip(target, content_type)


def check_is_zip(path, content_type):
    """Fail with a clear message if the download is not a complete zip file.

    Two things can go wrong without any HTTP error:
    - a firewall or company proxy answers with a web page instead of the data;
    - the connection is closed early, leaving a cut-off zip (it starts with "PK"
      but cannot be opened).
    """
    if zipfile.is_zipfile(path):
        return
    with open(path, "rb") as f:
        start = f.read(300)
    size_mb = path.stat().st_size / 1024 / 1024
    path.unlink()
    if start.startswith(b"PK"):
        raise RuntimeError(f"Download incomplete: the connection ended after {size_mb:,.0f} MB.")
    raise RuntimeError(
        f"Download is not a zip file ({size_mb:,.1f} MB, Content-Type: {content_type}). "
        f"The network probably returned a web page instead of the data. First bytes:\n"
        + start.decode("utf-8", errors="replace")
    )


def download_with_retries(url, target, attempts=config.DOWNLOAD_ATTEMPTS):
    """The server cannot resume a download, so a failed attempt restarts from zero."""
    for attempt in range(1, attempts + 1):
        try:
            download_file(url, target)
            return
        except (requests.RequestException, RuntimeError) as error:
            print(f"  attempt {attempt}/{attempts} failed: {error}", flush=True)
            if attempt == attempts:
                raise


def csv_zip_to_parquet(zip_path, parquet_file):
    """Unzip the CSV parts and write only the columns we need, with fixed types.

    Fixed types matter: without them DuckDB guesses per file, and a store
    number read as text in one year and as a number in another breaks joins.
    """
    extract_dir = zip_path.with_suffix("")
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(extract_dir)

    columns = ", ".join(config.RAW_COLUMNS)
    types = "{" + ", ".join(f"'{c}': '{t}'" for c, t in config.RAW_COLUMNS.items()) + "}"
    csv_glob = (extract_dir / "*.csv").as_posix()
    duckdb.execute("SET enable_progress_bar = false")
    duckdb.execute(
        f"""
        COPY (
            SELECT {columns}
            FROM read_csv('{csv_glob}', header = true, types = {types}, union_by_name = true)
        ) TO '{parquet_file.as_posix()}' (FORMAT parquet)
        """
    )
    row_count = duckdb.execute(f"SELECT count(*) FROM '{parquet_file.as_posix()}'").fetchone()[0]
    shutil.rmtree(extract_dir)
    return row_count


def download_year(year, manifest):
    """Download one year, convert it, and record what was downloaded."""
    url = config.DOWNLOAD_URL.format(dataset_id=config.DATASET_IDS[year])
    zip_path = config.RAW_DIR / f"sales_{year}.zip"

    print(f"{year}: downloading ...", flush=True)
    download_with_retries(url, zip_path)
    rows = csv_zip_to_parquet(zip_path, parquet_path(year))

    manifest[str(year)] = {
        "url": url,
        "sha256": sha256_of(zip_path),
        "rows": rows,
        "downloaded_at": datetime.now().isoformat(timespec="seconds"),
    }
    zip_path.unlink()  # the Parquet file replaces the zip
    print(f"{year}: {rows:,} rows", flush=True)


def last_complete_month(max_order_date, max_gap_days=config.COMPLETE_MONTH_MAX_GAP_DAYS):
    """Return the first day of the latest month we can trust as complete.

    Example: data ending 2026-10-30 -> October is complete (gap 1 day).
             data ending 2026-10-15 -> October is partial, so September.
    """
    days_in_month = calendar.monthrange(max_order_date.year, max_order_date.month)[1]
    month_end = max_order_date.replace(day=days_in_month)
    month_start = max_order_date.replace(day=1)
    if (month_end - max_order_date).days <= max_gap_days:
        return month_start
    return (month_start - timedelta(days=1)).replace(day=1)


def build_tables(con, raw_glob):
    """Expose complete months as `raw_sales`, then run the SQL that builds the tables."""
    max_date = con.execute(f"SELECT max(ordered_on) FROM read_parquet('{raw_glob}')").fetchone()[0]
    last_month = last_complete_month(max_date)
    print(f"Latest order date {max_date}; using months up to {last_month:%Y-%m}")

    con.execute(
        f"""
        CREATE OR REPLACE VIEW raw_sales AS
        SELECT * FROM read_parquet('{raw_glob}')
        WHERE ordered_on < date_add(DATE '{last_month}', INTERVAL 1 MONTH)
        """
    )
    con.execute(config.BUILD_TABLES_SQL.read_text())


def load_manifest():
    if config.MANIFEST_PATH.exists():
        return json.loads(config.MANIFEST_PATH.read_text())
    return {}


def main():
    config.RAW_DIR.mkdir(parents=True, exist_ok=True)
    current_year = max(config.DATASET_IDS)
    manifest = load_manifest()

    for year in sorted(config.DATASET_IDS):
        if needs_download(year, current_year):
            download_year(year, manifest)
            # Save after every year so a crash keeps the progress made so far.
            config.MANIFEST_PATH.write_text(json.dumps(manifest, indent=2))
        else:
            print(f"{year}: already downloaded, skipping")

    raw_glob = (config.RAW_DIR / "sales_*.parquet").as_posix()
    with duckdb.connect(str(config.DB_PATH)) as con:
        con.execute("SET enable_progress_bar = false")
        build_tables(con, raw_glob)
        for table in ["clean_sales", "store_category_month", "store_orders", "stores"]:
            n = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            print(f"{table}: {n:,} rows")


if __name__ == "__main__":
    main()
