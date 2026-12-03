# Phase 1: Data Pipeline

**Goal:** turn the raw Iowa order exports into clean, trusted monthly tables that
the forecasting and account-health phases can use without re-checking the data.

## Flow

```
Iowa Data Hub (one zip of CSV parts per year)
    │  src/ingest.py: stream download, record SHA-256 and row count in manifest.json
    ▼
data/raw/sales_YYYY.parquet  (13 needed columns, fixed types)
    │  keep complete months only
    ▼
DuckDB: raw_sales (view)
    │  sql/build_tables.sql
    ▼
clean_sales · store_category_month · store_orders · stores
    │  src/quality.py
    ▼
8 quality checks (exit code 1 if any fails)
```

## Source

- Iowa Data Hub, "Iowa Liquor Sales, YYYY" datasets 1255 to 1263 (2018 to 2026), CC BY 4.0.
- Each row is one product line of a wholesale order from the state to a licensed retailer.
- The portal moved to a new platform in mid-2026. The old API is gone, so the data
  comes from the per-year file downloads. Dataset IDs are listed in `src/config.py`.

## Decisions

| Decision | Why |
|---|---|
| Start in 2018, not 2012 | 8+ years covers several seasonal cycles and the 2020 shock; older years add download time without helping a next-month forecast. |
| One Parquet file per year; only the current year is re-downloaded | Closed years never change. A monthly refresh downloads ~450 MB instead of ~4 GB. Parquet is ~12x smaller than the CSV (351 MB for all years). |
| Fixed column types on read | Without them DuckDB guesses types per file, and a store number read as a number in one year and as text in another breaks joins. |
| Only complete months | A month counts as complete if its last order date is at most 3 days before the month end. A half-published month would look like a sales crash to the model. |
| Net sales (returns kept as negative lines) | That is what the distributor books. Returns are 0.05% of lines. |
| Monthly grain for forecasting | The business plans monthly, and daily store orders are mostly noise. |
| 10 category families instead of ~55 category names | Names change over time (see below). Families stay stable across all years. |

## Data problems found and how they are handled

All four were found by profiling the data and checking it against the publisher's catalog, not assumed in advance.

1. **Exact duplicate rows in the export.**
   - The 2020, 2021, 2022 and 2025 files contain rows repeated in every column: 1,920,778 rows, 7.9% of the download.
   - After `SELECT DISTINCT`, the row count of each year matches the count shown on the Iowa Data Hub exactly for 2018 to 2024.
   - 2025 and 2026 end 7 and 14 rows below the catalog count. Those are lines that are identical in every kept column, and they are dropped too (under 0.001% of rows).

2. **The invoice ID format changed in September 2025.**
   - Up to August 2025: invoice number + a 5-character line suffix (`INV-85375000013`).
   - From September 2025: the invoice number alone (`INV-868250`).
   - The suffix is stripped to get `invoice_no`. The numbering continues across the change (`INV-853750` in August, `INV-868250` in September), and the ratio of orders to store-days stays the same: 1.54 in 2024, 1.55 after the change.

3. **Invoice numbers were reused in 2022.**
   - 2,456 invoice numbers (0.27%) appear for two different stores on two different dates.
   - A unique order is therefore `invoice_no + store_no + ordered_on`.
   - A quality check keeps measuring the reuse rate so that a change at the source is noticed.

4. **Bottle cost and retail price are blank before mid-2025**, and the 2025–2026 values do not always multiply out to `sales_dollars` (often about 3% higher).
   - These columns are not used. All money figures come from `sales_dollars`.

## Category families

The rules run in order; the first match wins. "WHISKEY LIQUEUR" must reach the liqueur rule before the whiskey rule. A word-boundary match for gin stops "NEUTRAL GRAIN SPIRITS" from counting as gin.

| Family | Share of sales 2018–2026 |
|---|---|
| Whiskey | 32.1% |
| Vodka | 22.1% |
| Liqueurs & Schnapps | 15.2% |
| Rum | 9.2% |
| Tequila & Mezcal | 8.7% |
| Brandy | 4.1% |
| Specialty Packs & Special Orders | 3.0% |
| Gin | 2.2% |
| Cocktails & RTD | 1.9% |
| Other Spirits | 1.5% |
| Unknown (no category in source) | 0.03% |

## Output tables

| Table | Grain | Rows | Used in |
|---|---|---|---|
| `clean_sales` | order line | 22,288,440 | everything below |
| `store_category_month` | store × family × month | 1,363,642 | forecasting |
| `store_orders` | store × order date | 628,533 | account health (reorder gaps) |
| `stores` | store | 3,055 | app, labels |

Data facts that shape the next phases:
- **Sparsity:** 29,618 store × family series exist. On average a series has sales in 46 of the 106 months, and 61% have sales in fewer than half of the months. Store-level forecasts will need to handle many zero months.
- **Active accounts:** about 1,750 stores order in a typical month. Active stores per year grew from 1,637 in 2018 to over 2,200 in 2025.
- **Yearly sales:** $334M (2018), $397M (2020), $447M (2024), $425M (2025). 2026 has 10 months so far ($340M).

## Quality checks (result on the full data)

| Check | Result |
|---|---|
| No missing months | 0 missing |
| No null keys or amounts | 0 rows |
| No duplicate lines after cleaning | 0 |
| Reused invoice numbers below 1% | 0.27% |
| Returns below 1% of lines | 0.053% |
| Dollars and bottles have the same sign | 99.998% of lines |
| Unknown category below 0.5% of sales | 0.030% |
| Table totals match the line total | max relative gap 1.6e-12 |

## Tests

17 pytest tests in `tests/test_phase1.py`. They use a few hand-made rows that
reproduce each real problem above (duplicates, both invoice formats, a reused
invoice number, renamed categories, a return). They also cover the complete-month
rule, the re-download rule, the Parquet conversion, clear errors for a web page or a cut-off download instead of a zip, automatic retries, and every quality check
failing on bad data. No internet or real data is needed.

## Limits

- The duplicate fix assumes that rows identical in every column are export errors.
  This is confirmed by the catalog row counts for 2018–2024. For 2025–2026 it
  removes 21 rows that might be genuine.
- The complete-month rule (3 days) is a heuristic. A month whose last days have
  no orders, for example around holidays, could be wrongly dropped until the next refresh.
- Category families are rule-based on names. A brand-new category name would fall
  into "Other Spirits" until a rule is added.
