# Synthetic price series (003 task T024)

Hand-made series for the golden tests of drawdown, typical daily traded value, primary class,
bar checks and corrections. Unlike `tests/fixtures/eodhd/` these are not recorded from EODHD:
each one isolates a single behaviour with numbers that are easy to check by hand.

Every file is JSON with `description`, `symbol` (or `listings` for two classes), `bars`,
`splits` and `dividends`. Bars and corporate actions use EODHD's own row shapes (`/api/eod`,
`/api/splits`, `/api/div`), so they parse with `client.eodhd.payloads`. Prices are strings, as
traded, never split-adjusted. Dates are weekdays only (no holiday calendar) ending 2026-12-18.
Prices repeat a fixed 7-day wobble of at most ±1.5% where a series needs movement; nothing is
random.

| File | What it is | What it tests |
|---|---|---|
| `split_4_1.json` | Price ~400, 4:1 split on bar 200 (traded price drops to ~100, volume ×4) | Split-adjusted series is continuous: no false drawdown |
| `reverse_1_10.json` | Price ~2, 1:10 reverse split on bar 200 | Factor 1/10; no false jump |
| `crash_35.json` | Flat 100, then −35% over 20 days (trough 65 on bar 219), recovery to 90 | Drawdown −0.35 at the trough, −0.10 after |
| `halted.json` | No bars for 10 trading days (`missing_dates`), then resumes | Stale after 3 trading days; never delisted |
| `bad_tick.json` | Flat 50, one bar at 90 (+80%, `failed_dates`) | Fails `max_daily_move`; the 52-week high stays 50 |
| `correction.json` | 30 bars; `corrections` holds one bar sent again with close +2% | Revision 1, original kept in `price_bar_revisions` |
| `young_listing.json` | First bar 120 calendar days before the end | 52-week window `SINCE_LISTING` |
| `multi_class_close.json` | Classes A and B: A trades 8% more than B, then 12% more | No primary switch at +8%; a switch with a change row at +12% |
| `thin.json` | Close 20 × volume 300,000 | Typical daily traded value US$6M, below the US$10M threshold |

`tests/unit/fixtures/test_synthetic_prices.py` checks each property above, so a file edited by
hand cannot silently stop testing what this table says.
