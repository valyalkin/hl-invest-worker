# Synthetic EDGAR fixtures

Hand-written cases the recorded companies do not cover (task T027). Same layout as the recorded
fixtures; CIKs 9000001-9000012 never collide with real filers. Values are small on purpose.

- `CIK0009000001` **fiscal-year-end-change**: December year end until 2023, then a 10-KT for Jan-Jun 2024 (6-month TRANSITION period), then June years
- `CIK0009000002` **negative-revenue**: FY2024 revenue is -5,000,000: a FAILED_CHECK gap (NON_NEGATIVE), never stored as a value
- `CIK0009000003` **unit-mismatch**: FY2024 revenue reported in `shares`: a FAILED_CHECK gap (UNIT_MATCHES)
- `CIK0009000004` **eur-reporter**: money facts in EUR and EPS in EUR/shares: stored with currency EUR, never converted
- `CIK0009000005` **two-currencies**: FY2024 revenue in both USD and EUR: a FAILED_CHECK gap (SINGLE_CURRENCY) for that period
- `CIK0009000006` **52-53-week**: years ending 2025-01-02 (53 weeks, fiscal 2024) and 2026-01-01 (52 weeks, fiscal 2025)
- `CIK0009000007` **restatement**: FY2023 revenue 1,000 in the 2024 10-K, restated to 950 in the 2025 10-K (two rows, RESTATEMENT)
- `CIK0009000008` **reverse-split**: FY2023 diluted shares 1,000,000,000, then 100,000,000 for FY2023 in the 2025 10-K (ratio 1/10: SPLIT, not RESTATEMENT)
- `CIK0009000009` **debt-total-only**: reports only `LongTermDebt` (5,000) and `LongTermDebtCurrent` (800): non-current debt is derived as 4,200 (FY2024 revenue 10,000 gives it a fiscal year)
- `CIK0009000010` **ticker-change**: `tickers/before` lists it as `OLDT`, `tickers/after` as `NEWT` (same listing, old ticker moves to history)
- `CIK0009000011` **no-public-float**: a 10-K filer absent from every EntityPublicFloat frame: size unknown
- `CIK0009000012` **foreign-filer**: latest annual form is `20-F` (an older 10-K exists): excluded as a foreign filer
