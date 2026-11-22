# Data layer test: 10 companies

Mode: **replay** (capture taken 2026-11-22T11:39:08+00:00)  
Run: 20261122T124315Z-80c0da

Pipeline: ok=10 partial=0 failed=0  
Stale after immediate re-check (should be only failed/partial): []

## Results

| symbol     | why_chosen                                         | result   | fin_tag          | layout   | latest_basis   |   year_end_month |   annual_years | fy_range   |   facts |   price_points | price_last         |
|:-----------|:---------------------------------------------------|:---------|:-----------------|:---------|:---------------|-----------------:|---------------:|:-----------|--------:|---------------:|:-------------------|
| TCS        | IT services, consolidated, clean history           | PASS     | non_financial    | standard | consolidated   |                3 |             12 | 2015-2026  |    1575 |            522 | 2026-11-20 2376.20 |
| HDFCBANK   | bank (lender layout, deposits)                     | PASS     | financial_lender | lender   | consolidated   |                3 |             12 | 2015-2026  |    1208 |            522 | 2026-11-20 846.00  |
| BAJFINANCE | NBFC (lender layout)                               | PASS     | financial_lender | lender   | consolidated   |                3 |             12 | 2015-2026  |    1435 |            522 | 2026-11-20 1122.00 |
| RELIANCE   | conglomerate, large capex                          | PASS     | non_financial    | standard | consolidated   |                3 |             12 | 2015-2026  |    1557 |            522 | 2026-11-20 1377.50 |
| M&M        | '&' in symbol (URL encoding)                       | PASS     | non_financial    | standard | consolidated   |                3 |             12 | 2015-2026  |    1689 |            522 | 2026-11-20 3545.00 |
| ABB        | December year-end; gappy balance sheet             | WARN     | non_financial    | standard | consolidated   |               12 |              4 | 2011-2025  |     700 |            522 | 2026-11-20 6934.50 |
| IRFC       | lender, no consolidated data -> '(S)' columns      | PASS     | financial_lender | lender   | standalone     |                3 |             12 | 2015-2026  |    1176 |            304 | 2026-11-20 83.74   |
| VAML       | new listing, mixed standalone/consolidated columns | FAIL     | non_financial    | standard | consolidated   |                3 |              2 | 2025-2026  |     226 |            111 | 2026-11-20 365.55  |
| SUNPHARMA  | pharma, inventories + receivables                  | PASS     | non_financial    | standard | consolidated   |                3 |             12 | 2015-2026  |    1605 |            522 | 2026-11-20 1884.90 |
| LICI       | insurer -> financial_other                         | PASS     | financial_other  | standard | consolidated   |                3 |             10 | 2017-2026  |    1049 |            236 | 2026-11-20 410.70  |

## Issues and warnings

**ABB** (WARN)
- WARN: only 4 annual P&L years

**VAML** (FAIL)
- FAIL: missing balance-sheet/Fixed Assets/Gross Block
- FAIL: missing cash-flow/Cash from Investing Activity/Fixed assets purchased
- WARN: only 2 annual P&L years

## Requests (audit log)

| kind     |   http_status |   n |
|:---------|--------------:|----:|
| chart    |           200 |  10 |
| page     |           200 |  10 |
| schedule |           200 | 106 |
