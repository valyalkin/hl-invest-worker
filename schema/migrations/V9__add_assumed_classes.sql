-- Unlisted common classes counted one for one at the primary close (003 research R-210,
-- market-rules 1.3.0, clarify 2026-12-26). Additive: rows written before keep the defaults.
ALTER TABLE company_market_measures
  ADD COLUMN assumed_classes text[] NOT NULL DEFAULT '{}';

-- True when the latest row's assumed_classes is not empty, for the Companies list.
ALTER TABLE company_market_latest
  ADD COLUMN market_cap_assumed boolean NOT NULL DEFAULT false;
