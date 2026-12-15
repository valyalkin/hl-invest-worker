-- Annual financial facts from SEC EDGAR with provenance (002 data-model.md, research R-108..R-117).
-- fact_definitions is reference text filled by R__fact_definitions.sql; the rest is written only by
-- hl-invest-worker's fundamentals-refresh job.

CREATE TABLE fact_definitions (
  key             varchar(48)   NOT NULL,
  name            varchar(96)   NOT NULL,
  statement_group varchar(24)   NOT NULL,
  sort_order      smallint      NOT NULL,
  -- One line, the hover text on the company page.
  short_meaning   varchar(200)  NOT NULL,
  explanation     text          NOT NULL,
  feeds           text          NOT NULL,
  -- Mirrors not_applicable in the worker's fact-rules.yaml, which is the source (research R-114).
  scorecards      varchar(16)[] NOT NULL,
  unit_kind       varchar(16)   NOT NULL,
  is_optional     boolean       NOT NULL,
  CONSTRAINT pk_fact_definitions PRIMARY KEY (key),
  CONSTRAINT ck_fact_definitions_key CHECK (key ~ '^[a-z][a-z0-9_]*$'),
  CONSTRAINT ck_fact_definitions_statement_group CHECK (
    statement_group IN ('INCOME_STATEMENT', 'BALANCE_SHEET', 'CASH_FLOW', 'SHARES', 'FINANCIALS', 'REIT')),
  CONSTRAINT ck_fact_definitions_unit_kind CHECK (unit_kind IN ('MONEY', 'SHARES', 'PER_SHARE')),
  CONSTRAINT ck_fact_definitions_scorecards CHECK (
    cardinality(scorecards) > 0 AND scorecards <@ ARRAY['GENERAL', 'BANK', 'INSURANCE', 'REIT']::varchar(16)[])
);

-- Insert-only (ON CONFLICT DO NOTHING).
CREATE TABLE filings (
  accession_number varchar(20) NOT NULL,
  company_id       uuid        NOT NULL,
  form             varchar(10) NOT NULL,
  filed_on         date        NOT NULL,
  period_end       date        NULL,
  -- Constitution III: provider the filing was retrieved from.
  source           varchar(16) NOT NULL,
  CONSTRAINT pk_filings PRIMARY KEY (accession_number),
  CONSTRAINT fk_filings_company FOREIGN KEY (company_id) REFERENCES companies (id),
  CONSTRAINT ck_filings_form CHECK (form IN ('10-K', '10-K/A', '10-KT', '10-KT/A')),
  CONSTRAINT ck_filings_source CHECK (source IN ('EDGAR'))
);

CREATE INDEX ix_filings_company_filed ON filings (company_id, filed_on DESC);

-- Append-only: never updated or deleted (FR-011). A row is inserted only when its period is new or
-- its value differs from the latest stored row for that period (research R-110).
CREATE TABLE financial_facts (
  id               uuid          NOT NULL,
  company_id       uuid          NOT NULL,
  fact_key         varchar(48)   NOT NULL,
  period_kind      varchar(12)   NOT NULL,
  fiscal_year      smallint      NOT NULL,
  -- Null for instant (balance-sheet) facts.
  period_start     date          NULL,
  period_end       date          NOT NULL,
  value            numeric(28,6) NOT NULL,
  -- As reported, never converted: ISO 4217 code, shares, or <code>/shares.
  unit             varchar(16)   NOT NULL,
  currency         char(3)       NULL,
  concept          varchar(160)  NOT NULL,
  is_fallback      boolean       NOT NULL,
  -- Input concepts of a derived value (rule derive); null otherwise.
  derived_from     text[]        NULL,
  accession_number varchar(20)   NOT NULL,
  -- Copy of the filing date for the point-in-time (as-of) index.
  filed_on         date          NOT NULL,
  source           varchar(16)   NOT NULL,
  retrieved_at     timestamptz   NOT NULL,
  rules_version    varchar(32)   NOT NULL,
  change_kind      varchar(16)   NOT NULL,
  CONSTRAINT pk_financial_facts PRIMARY KEY (id),
  CONSTRAINT fk_financial_facts_company FOREIGN KEY (company_id) REFERENCES companies (id),
  CONSTRAINT fk_financial_facts_definition FOREIGN KEY (fact_key) REFERENCES fact_definitions (key),
  CONSTRAINT fk_financial_facts_filing FOREIGN KEY (accession_number) REFERENCES filings (accession_number),
  CONSTRAINT ck_financial_facts_period_kind CHECK (period_kind IN ('ANNUAL', 'TRANSITION')),
  CONSTRAINT ck_financial_facts_period_order CHECK (period_start IS NULL OR period_end >= period_start),
  CONSTRAINT ck_financial_facts_source CHECK (source IN ('EDGAR')),
  CONSTRAINT ck_financial_facts_change_kind CHECK (change_kind IN ('ORIGINAL', 'RESTATEMENT', 'SPLIT'))
);

CREATE UNIQUE INDEX uq_financial_facts_row
  ON financial_facts (company_id, fact_key, period_end, period_start, accession_number) NULLS NOT DISTINCT;
-- The as-of query (research R-116).
CREATE INDEX ix_financial_facts_as_of ON financial_facts (company_id, fact_key, period_end, filed_on DESC);

-- The current gap set, replaced per company with its facts.
CREATE TABLE fact_gaps (
  company_id       uuid          NOT NULL,
  fact_key         varchar(48)   NOT NULL,
  fiscal_year      smallint      NOT NULL,
  reason           varchar(16)   NOT NULL,
  check_name       varchar(32)   NULL,
  raw_value        numeric(28,6) NULL,
  raw_unit         varchar(16)   NULL,
  accession_number varchar(20)   NULL,
  rules_version    varchar(32)   NOT NULL,
  CONSTRAINT pk_fact_gaps PRIMARY KEY (company_id, fact_key, fiscal_year),
  CONSTRAINT fk_fact_gaps_company FOREIGN KEY (company_id) REFERENCES companies (id),
  CONSTRAINT fk_fact_gaps_definition FOREIGN KEY (fact_key) REFERENCES fact_definitions (key),
  CONSTRAINT ck_fact_gaps_reason CHECK (reason IN ('NOT_REPORTED', 'NO_MAPPED_LINE', 'FAILED_CHECK')),
  CONSTRAINT ck_fact_gaps_check_iff_failed CHECK ((check_name IS NOT NULL) = (reason = 'FAILED_CHECK'))
);

CREATE TABLE company_coverage (
  company_id               uuid        NOT NULL,
  -- {"revenue": 19, ...} for the scorecard's core facts.
  core_years               jsonb       NOT NULL,
  min_core_years           smallint    NOT NULL,
  gaps_not_reported        integer     NOT NULL,
  gaps_no_mapped_line      integer     NOT NULL,
  gaps_failed_check        integer     NOT NULL,
  first_fiscal_year        smallint    NULL,
  last_fiscal_year         smallint    NULL,
  last_fiscal_year_end     date        NULL,
  last_annual_filed_on     date        NULL,
  fundamentals_stale_after date        NULL,
  rules_version            varchar(32) NOT NULL,
  computed_at              timestamptz NOT NULL,
  CONSTRAINT pk_company_coverage PRIMARY KEY (company_id),
  CONSTRAINT fk_company_coverage_company FOREIGN KEY (company_id) REFERENCES companies (id),
  CONSTRAINT ck_company_coverage_min_core_years CHECK (min_core_years >= 0),
  CONSTRAINT ck_company_coverage_gaps_not_reported CHECK (gaps_not_reported >= 0),
  CONSTRAINT ck_company_coverage_gaps_no_mapped_line CHECK (gaps_no_mapped_line >= 0),
  CONSTRAINT ck_company_coverage_gaps_failed_check CHECK (gaps_failed_check >= 0)
);

CREATE INDEX ix_company_coverage_min_core_years ON company_coverage (min_core_years);
CREATE INDEX ix_company_coverage_stale_after ON company_coverage (fundamentals_stale_after);
