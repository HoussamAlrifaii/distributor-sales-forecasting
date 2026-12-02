# OrderPulse: Distributor Sales Forecasting

Demand forecasting and account health for a wholesale distributor, built on
**22.3 million real order lines** (Iowa wholesale spirits orders, 2018 to 2026).

Iowa is the sole wholesale distributor of spirits to its licensed retailers;
about 1,750 of them place orders in a typical month. Every order is published as open data and a new month
is added each month. This makes it a realistic B2B sales setting: one
distributor, many retail accounts, monthly planning.

The project answers three business questions:

1. **Forecast:** how much will we sell next month, by category family and by store?
2. **Accounts:** which stores are ordering less, or later than usual, and should be called this week?
3. **Trust:** were last month's forecasts right, and is the model getting worse over time?

> Status: in progress. Phase 1 (data pipeline) is complete.

## Data

| | |
|---|---|
| Source | [Iowa Data Hub, Iowa Liquor Sales](https://data.iowa.gov/catalog?q=liquor%20sales) (one dataset per year), Iowa Alcoholic Beverages Division |
| Licence | CC BY 4.0 |
| Period used | Jan 2018 to Oct 2026 (106 complete months) |
| Size | 24.2M raw rows, 22.3M after removing exact duplicates; 906,732 orders; 3,055 stores; $3.60B in sales |

Details of the cleaning decisions and every quality check: [Phase 1](docs/phases/PHASE_1_DATA.md).

## Run it

Requires Python 3.11+ and about 3 GB of free disk space.

```bash
python -m venv .venv
.venv\Scripts\Activate.ps1          # Windows PowerShell
python -m pip install -r requirements.txt

python -m src.ingest                # download (~4 GB, streamed) and build tables in data/sales.duckdb
python -m src.quality               # data summary and quality checks
python -m pytest                    # tests, no internet or data needed
```

Re-running `src.ingest` downloads only the current year again, because closed years never change.

## Project structure

```
src/config.py          all paths, dataset IDs and settings
src/ingest.py          download -> Parquet -> DuckDB tables
src/quality.py         data quality checks (exit code 1 on failure)
sql/build_tables.sql   cleaning and monthly tables
tests/                 pytest suite
docs/phases/           one document per phase
```

## Roadmap

| Phase | Content | Status |
|---|---|---|
| 1 | Data pipeline: download, cleaning, monthly tables, quality checks | Done |
| 2 | Forecasting: baselines, rolling-origin backtest, global model | Planned |
| 3 | Account health: reorder gaps, churn risk, call list | Planned |
| 4 | Experiment tracking and forecast monitoring | Planned |
| 5 | Streamlit app and final documentation | Planned |
