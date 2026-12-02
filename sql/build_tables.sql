-- Builds the analysis tables from `raw_sales` (complete months only, created by src/ingest.py).
--
-- Tables:
--   clean_sales           one row per order line, duplicates removed, category family added
--   store_category_month  store x category family x month: the table we forecast
--   store_orders          store x order date: used to measure how regularly each store reorders
--   stores                one row per store with its latest name and location


-- 1. clean_sales
-- The yearly exports contain exact duplicate rows (identical in every column).
-- After DISTINCT, each year's row count matches the count shown on the Iowa Data Hub.
-- The invoice ID format changed in Sep 2025 and numbers were reused in 2022,
-- so we derive one stable order_id.
-- Category names changed over time (e.g. "IMPORTED CORDIALS & LIQUEURS" became
-- "IMPORTED CORDIALS & LIQUEUR" in 2025), so we group ~55 names into 10 stable families.
-- Order of the CASE matters: "WHISKEY LIQUEUR" must hit the liqueur rule before the whiskey rule.
CREATE OR REPLACE TABLE clean_sales AS
WITH deduplicated AS (
    SELECT DISTINCT * FROM raw_sales
)
SELECT
    *,
    -- Until Aug 2025 invoice_id = invoice + 5-character line suffix ("INV-85375000013");
    -- from Sep 2025 it is the invoice alone ("INV-868250"). Strip the suffix so
    -- order counts mean the same thing in every year.
    CASE WHEN length(invoice_id) >= 15 THEN left(invoice_id, length(invoice_id) - 5)
         ELSE invoice_id
    END AS invoice_no,
    -- Invoice numbers were reused in 2022 (same number, different store and date),
    -- so a unique order is invoice number + store + date.
    concat_ws('|', invoice_no, store_no, ordered_on) AS order_id,
    date_trunc('month', ordered_on)::DATE AS month,
    CASE
        WHEN category_name IS NULL                                        THEN 'Unknown'
        WHEN category_name LIKE '%SPECIAL ORDER%'
          OR category_name LIKE '%TEMPORARY%'                             THEN 'Specialty Packs & Special Orders'
        WHEN regexp_matches(category_name, 'LIQUEUR|CORDIAL|SCHNAPPS|TRIPLE SEC') THEN 'Liqueurs & Schnapps'
        WHEN category_name LIKE '%VODKA%'                                 THEN 'Vodka'
        WHEN regexp_matches(category_name, 'WHISK|BOURBON|SCOTCH')        THEN 'Whiskey'
        WHEN regexp_matches(category_name, 'TEQUILA|MEZCAL')              THEN 'Tequila & Mezcal'
        WHEN regexp_matches(category_name, '\bRUM\b')                     THEN 'Rum'
        WHEN regexp_matches(category_name, '\bGINS?\b')                   THEN 'Gin'
        WHEN category_name LIKE '%BRANDIES%'                              THEN 'Brandy'
        WHEN category_name LIKE '%COCKTAILS%'                             THEN 'Cocktails & RTD'
        ELSE 'Other Spirits'
    END AS category_family
FROM deduplicated;


-- 2. store_category_month
-- Sales are net of returns (negative lines are kept), which is what the distributor books.
CREATE OR REPLACE TABLE store_category_month AS
SELECT
    store_no,
    category_family,
    month,
    sum(sales_dollars)          AS sales_dollars,
    sum(sales_bottles)          AS bottles,
    sum(sales_liters)           AS liters,
    count(DISTINCT order_id)    AS n_orders,
    count(*)                    AS n_lines
FROM clean_sales
GROUP BY store_no, category_family, month;


-- 3. store_orders
CREATE OR REPLACE TABLE store_orders AS
SELECT
    store_no,
    ordered_on,
    sum(sales_dollars)          AS sales_dollars,
    count(DISTINCT order_id)    AS n_orders
FROM clean_sales
GROUP BY store_no, ordered_on;


-- 4. stores: stores get renamed, so keep the name used on the most recent order.
CREATE OR REPLACE TABLE stores AS
SELECT
    store_no,
    arg_max(store_name, ordered_on)  AS store_name,
    arg_max(store_city, ordered_on)  AS store_city,
    arg_max(county_name, ordered_on) AS county_name,
    min(ordered_on)                  AS first_order,
    max(ordered_on)                  AS last_order
FROM clean_sales
GROUP BY store_no;
