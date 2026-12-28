-- Debt counted as zero for a company reviewed as debt-free (003 T117, market-rules 1.6.0).
-- Additive: rows written before keep the default.
ALTER TABLE company_market_measures
  ADD COLUMN debt_reviewed_none boolean NOT NULL DEFAULT false;

ALTER TABLE company_market_latest
  ADD COLUMN debt_reviewed_none boolean NOT NULL DEFAULT false;
