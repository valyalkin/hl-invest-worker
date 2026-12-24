-- Universe rules 2.0.0 and share classes (003 data-model.md "Changes to 002 tables",
-- research R-205, R-211, R-213, R-214). Additive: 002 builds keep working against it.

-- companies: market-cap size rule, liquidity rule, per-class share counts.
ALTER TABLE companies
  ADD COLUMN size_measure          varchar(16) NOT NULL DEFAULT 'PUBLIC_FLOAT',
  -- First universe run with market cap below the retain threshold; null when at or above.
  ADD COLUMN size_below_since      date        NULL,
  -- Same, for the typical daily traded value below the liquidity threshold.
  ADD COLUMN liquidity_below_since date        NULL,
  -- XBRL member whose splits apply to share facts; null = the primary listing's class.
  ADD COLUMN share_class_basis     varchar(96) NULL,
  -- Set by fundamentals-refresh after reading per-class counts; company market measures wait for
  -- it when the company needs class counts (R-210, analysis I1).
  ADD COLUMN class_facts_loaded_at timestamptz NULL,
  ADD CONSTRAINT ck_companies_size_measure CHECK (size_measure IN ('MARKET_CAP', 'PUBLIC_FLOAT'));

ALTER TABLE companies DROP CONSTRAINT ck_companies_inactive_reason;
ALTER TABLE companies ADD CONSTRAINT ck_companies_inactive_reason CHECK (
  inactive_reason IN ('NOT_LISTED', 'BELOW_SIZE_THRESHOLD', 'NOT_A_10K_FILER', 'NO_RECENT_ANNUAL_REPORT',
                      'EXCLUDED_TYPE', 'BELOW_LIQUIDITY_THRESHOLD'));

-- listings: every common class becomes a listing; the primary is the most traded (R-213).
ALTER TABLE listings
  ADD COLUMN security_type      varchar(24) NOT NULL DEFAULT 'COMMON_STOCK',
  -- XBRL class member from the cover page, when known.
  ADD COLUMN share_class_member varchar(96) NULL,
  -- e.g. "Class A", "Class C".
  ADD COLUMN share_class_label  varchar(64) NULL,
  -- e.g. BRK-B.US; null when the price provider does not list it.
  ADD COLUMN provider_symbol    varchar(24) NULL,
  -- Null = price history still loading (FR-027).
  ADD COLUMN history_loaded_at  timestamptz NULL,
  ADD COLUMN primary_reason     varchar(24) NOT NULL DEFAULT 'SEC_FIRST_LISTED',
  ADD CONSTRAINT ck_listings_security_type CHECK (security_type IN ('COMMON_STOCK')),
  ADD CONSTRAINT ck_listings_primary_reason CHECK (
    primary_reason IN ('SEC_FIRST_LISTED', 'MOST_TRADED', 'ONLY_LISTING'));

-- When the primary class changed and why (R-213). Insert only.
CREATE TABLE listing_primary_changes (
  id                  uuid          NOT NULL,
  company_id          uuid          NOT NULL,
  changed_on          date          NOT NULL,
  previous_listing_id uuid          NOT NULL,
  new_listing_id      uuid          NOT NULL,
  previous_adtv_usd   numeric(20,2) NULL,
  new_adtv_usd        numeric(20,2) NULL,
  rules_version       varchar(32)   NOT NULL,
  CONSTRAINT pk_listing_primary_changes PRIMARY KEY (id),
  CONSTRAINT fk_listing_primary_changes_company FOREIGN KEY (company_id) REFERENCES companies (id),
  CONSTRAINT fk_listing_primary_changes_previous FOREIGN KEY (previous_listing_id) REFERENCES listings (id),
  CONSTRAINT fk_listing_primary_changes_new FOREIGN KEY (new_listing_id) REFERENCES listings (id),
  CONSTRAINT ck_listing_primary_changes_different CHECK (previous_listing_id <> new_listing_id)
);

CREATE INDEX ix_listing_primary_changes_company ON listing_primary_changes (company_id, changed_on);

-- Shares outstanding per class from the cover page of full XBRL filings (R-211). Insert only.
CREATE TABLE class_share_counts (
  id               uuid          NOT NULL,
  company_id       uuid          NOT NULL,
  accession_number varchar(20)   NOT NULL,
  filed_on         date          NOT NULL,
  -- e.g. us-gaap:CommonClassAMember, goog:CapitalClassCMember.
  class_member     varchar(96)   NOT NULL,
  -- Null for an unlisted class (Alphabet class B).
  trading_symbol   varchar(16)   NULL,
  shares           numeric(20,0) NOT NULL,
  -- The cover-page date of the count.
  as_of            date          NOT NULL,
  source           varchar(16)   NOT NULL,
  retrieved_at     timestamptz   NOT NULL,
  CONSTRAINT pk_class_share_counts PRIMARY KEY (id),
  CONSTRAINT fk_class_share_counts_company FOREIGN KEY (company_id) REFERENCES companies (id),
  CONSTRAINT fk_class_share_counts_filing FOREIGN KEY (accession_number) REFERENCES filings (accession_number),
  CONSTRAINT uq_class_share_counts_member UNIQUE (company_id, accession_number, class_member),
  CONSTRAINT ck_class_share_counts_shares_positive CHECK (shares > 0),
  CONSTRAINT ck_class_share_counts_source CHECK (source IN ('EDGAR'))
);

-- Values expressed in equivalents of one class (Visa, Berkshire, R-211). Rows stay append-only.
ALTER TABLE financial_facts ADD COLUMN share_class_basis varchar(96) NULL;

-- The review list of each universe run (FR-014). Never-admitted companies appear only here.
-- Insert only.
CREATE TABLE universe_run_changes (
  id             uuid          NOT NULL,
  job_run_id     uuid          NOT NULL,
  cik            integer       NOT NULL,
  -- Null for NOT_ADMITTED: such a company is never stored in companies.
  company_id     uuid          NULL,
  name           varchar(255)  NOT NULL,
  kind           varchar(24)   NOT NULL,
  -- SIZE_MARKET_CAP, SIZE_PUBLIC_FLOAT, LIQUIDITY, PRIMARY_MOST_TRADED, ...
  rule           varchar(32)   NULL,
  -- USD.
  measured_value numeric(22,2) NULL,
  threshold      numeric(22,2) NULL,
  -- For the KEPT_* kinds.
  below_since    date          NULL,
  CONSTRAINT pk_universe_run_changes PRIMARY KEY (id),
  CONSTRAINT fk_universe_run_changes_run FOREIGN KEY (job_run_id) REFERENCES job_runs (id),
  CONSTRAINT fk_universe_run_changes_company FOREIGN KEY (company_id) REFERENCES companies (id),
  CONSTRAINT ck_universe_run_changes_cik_positive CHECK (cik > 0),
  CONSTRAINT ck_universe_run_changes_kind CHECK (
    kind IN ('ADMITTED', 'NOT_ADMITTED', 'KEPT_BELOW_SIZE', 'KEPT_BELOW_LIQUIDITY', 'DROPPED', 'REACTIVATED',
             'PRIMARY_CHANGED')),
  CONSTRAINT ck_universe_run_changes_company_iff_admitted_before CHECK ((company_id IS NULL) = (kind = 'NOT_ADMITTED'))
);

CREATE INDEX ix_universe_run_changes_run_kind ON universe_run_changes (job_run_id, kind);

-- The Metrics guide gains the market measures (R__fact_definitions.sql).
ALTER TABLE fact_definitions DROP CONSTRAINT ck_fact_definitions_statement_group;
ALTER TABLE fact_definitions ADD CONSTRAINT ck_fact_definitions_statement_group CHECK (
  statement_group IN ('INCOME_STATEMENT', 'BALANCE_SHEET', 'CASH_FLOW', 'SHARES', 'FINANCIALS', 'REIT', 'MARKET'));
ALTER TABLE fact_definitions DROP CONSTRAINT ck_fact_definitions_unit_kind;
ALTER TABLE fact_definitions ADD CONSTRAINT ck_fact_definitions_unit_kind CHECK (
  unit_kind IN ('MONEY', 'SHARES', 'PER_SHARE', 'PRICE', 'RATIO'));
