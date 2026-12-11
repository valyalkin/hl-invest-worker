-- The US company universe (002 data-model.md, research R-101..R-107). Written only by
-- hl-invest-worker's universe-refresh job; rows are never deleted (FR-006).

CREATE TABLE companies (
  id                         uuid          NOT NULL,
  cik                        integer       NOT NULL,
  name                       varchar(255)  NOT NULL,
  former_names               text[]        NOT NULL DEFAULT '{}',
  country                    char(2)       NOT NULL,
  reporting_standard         varchar(16)   NOT NULL,
  sic_code                   smallint      NULL,
  sic_description            varchar(255)  NULL,
  scorecard_model            varchar(16)   NOT NULL,
  cyclical                   boolean       NOT NULL,
  -- MMDD from submissions, e.g. 0927.
  fiscal_year_end            char(4)       NULL,
  -- Latest dei:EntityPublicFloat in USD and the quarter-end of its frame (research R-102).
  public_float               numeric(20,2) NULL,
  public_float_as_of         date          NULL,
  public_float_source        varchar(16)   NULL,
  status                     varchar(16)   NOT NULL,
  inactive_reason            varchar(32)   NULL,
  inactive_since             date          NULL,
  size_unknown               boolean       NOT NULL DEFAULT false,
  -- Consecutive annual floats below the retain threshold (research R-103).
  below_retain_count         smallint      NOT NULL DEFAULT 0,
  first_seen_at              timestamptz   NOT NULL,
  last_evaluated_at          timestamptz   NOT NULL,
  universe_rules_version     varchar(32)   NOT NULL,
  latest_annual_accession    varchar(20)   NULL,
  -- Written by fundamentals-refresh: the accession and rule version of the last full load.
  facts_loaded_accession     varchar(20)   NULL,
  facts_loaded_rules_version varchar(32)   NULL,
  facts_loaded_at            timestamptz   NULL,
  CONSTRAINT pk_companies PRIMARY KEY (id),
  CONSTRAINT ck_companies_cik_positive CHECK (cik > 0),
  CONSTRAINT ck_companies_reporting_standard CHECK (reporting_standard IN ('US_GAAP', 'IFRS')),
  CONSTRAINT ck_companies_scorecard_model CHECK (scorecard_model IN ('GENERAL', 'BANK', 'INSURANCE', 'REIT')),
  CONSTRAINT ck_companies_status CHECK (status IN ('ACTIVE', 'INACTIVE')),
  CONSTRAINT ck_companies_inactive_reason CHECK (
    inactive_reason IN ('NOT_LISTED', 'BELOW_SIZE_THRESHOLD', 'NOT_A_10K_FILER', 'NO_RECENT_ANNUAL_REPORT',
                        'EXCLUDED_TYPE')),
  CONSTRAINT ck_companies_reason_iff_inactive CHECK ((inactive_reason IS NOT NULL) = (status = 'INACTIVE')),
  CONSTRAINT ck_companies_since_iff_inactive CHECK ((inactive_since IS NOT NULL) = (status = 'INACTIVE')),
  -- Constitution III: a stored float always says where it came from.
  CONSTRAINT ck_companies_float_source CHECK (public_float_source IN ('EDGAR')),
  CONSTRAINT ck_companies_float_all_or_none CHECK (
    (public_float IS NULL AND public_float_as_of IS NULL AND public_float_source IS NULL)
    OR (public_float IS NOT NULL AND public_float_as_of IS NOT NULL AND public_float_source IS NOT NULL)),
  CONSTRAINT ck_companies_below_retain_count CHECK (below_retain_count >= 0)
);

CREATE UNIQUE INDEX uq_companies_cik ON companies (cik);
CREATE INDEX ix_companies_status_name ON companies (status, name);
CREATE INDEX ix_companies_status_float ON companies (status, public_float DESC);
CREATE INDEX ix_companies_lower_name ON companies (lower(name));

-- One listing per company in 002 (its primary, research R-106); room for share classes in 003.
CREATE TABLE listings (
  id           uuid        NOT NULL,
  company_id   uuid        NOT NULL,
  exchange_mic char(4)     NOT NULL,
  ticker       varchar(16) NOT NULL,
  currency     char(3)     NOT NULL,
  is_primary   boolean     NOT NULL,
  -- Position in the SEC tickers file (primary rule SEC_FIRST_LISTED).
  sec_order    smallint    NOT NULL,
  listed_from  date        NOT NULL,
  delisted_on  date        NULL,
  CONSTRAINT pk_listings PRIMARY KEY (id),
  CONSTRAINT fk_listings_company FOREIGN KEY (company_id) REFERENCES companies (id),
  CONSTRAINT ck_listings_exchange_mic CHECK (exchange_mic IN ('XNYS', 'XNAS'))
);

CREATE UNIQUE INDEX uq_listings_one_primary ON listings (company_id) WHERE is_primary AND delisted_on IS NULL;
CREATE UNIQUE INDEX uq_listings_company_ticker ON listings (company_id, ticker) WHERE delisted_on IS NULL;
CREATE INDEX ix_listings_lower_ticker ON listings (lower(ticker));

CREATE TABLE listing_ticker_history (
  listing_id uuid        NOT NULL,
  ticker     varchar(16) NOT NULL,
  valid_from date        NOT NULL,
  valid_to   date        NOT NULL,
  CONSTRAINT pk_listing_ticker_history PRIMARY KEY (listing_id, valid_to),
  CONSTRAINT fk_listing_ticker_history_listing FOREIGN KEY (listing_id) REFERENCES listings (id),
  CONSTRAINT ck_listing_ticker_history_dates CHECK (valid_to >= valid_from)
);

-- "Search a former ticker" (spec US1-AS2).
CREATE INDEX ix_listing_ticker_history_lower_ticker ON listing_ticker_history (lower(ticker));
