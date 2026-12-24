-- The two 003 jobs and the run outcome columns (003 data-model.md "jobs / job_runs", R-219, R-220).
-- Additive: older runs keep null in the new columns.

-- Daily jobs run on trading days only (Tue-Sat for prices, Mon-Fri for FX), so a long weekend
-- leaves up to 4 days between runs. 4 days is the trading-week exception to the 2 x interval rule
-- (R-220). max_duration equals the CronJob's activeDeadlineSeconds.
INSERT INTO jobs (id, name, display_name, stale_after, max_duration)
VALUES ('5b0f2c64-9d1e-4a37-8c6b-2e4f7a913d05', 'prices-daily', 'Prices daily',
        interval '4 days', interval '2 hours'),
       ('c3a87e12-46f0-4b9d-a5e2-71d8b0c6f294', 'fx-daily', 'FX daily',
        interval '4 days', interval '15 minutes');

-- The first per-class share count load reads full XBRL filings (R-211).
UPDATE jobs SET max_duration = interval '2 hours' WHERE name = 'fundamentals-refresh';

-- A run that ends early on purpose still succeeds, with the reason (R-219). OVER_HALF_BUDGET is a
-- warning: a normal daily run spent more than half the call budget (SC-012, analysis G5).
ALTER TABLE job_runs
  ADD COLUMN outcome_detail varchar(24) NULL,
  ADD COLUMN provider_calls integer     NULL,
  ADD CONSTRAINT ck_job_runs_outcome_detail CHECK (
    outcome_detail IN ('BUDGET_REACHED', 'NO_PROVIDER_KEY', 'OVER_HALF_BUDGET')),
  ADD CONSTRAINT ck_job_runs_outcome_detail_iff_succeeded CHECK (outcome_detail IS NULL OR status = 'SUCCEEDED'),
  ADD CONSTRAINT ck_job_runs_provider_calls CHECK (provider_calls >= 0);
