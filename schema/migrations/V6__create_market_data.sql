-- Daily market data for listings and companies (003 data-model.md, research R-202..R-215).
-- Every table here is written only by hl-invest-worker: prices-daily (prices, actions, measures,
-- coverage) and fx-daily (fx_rates). The backend reads them. Prices are stored as traded, never
-- split-adjusted; adjustment happens on read with corporate_actions (R-202).

-- US trading days seen in the provider's daily bulk file (R-208). Insert only.
CREATE TABLE trading_days (
  market       varchar(8)  NOT NULL,
  trade_date   date        NOT NULL,
  source       varchar(16) NOT NULL,
  retrieved_at timestamptz NOT NULL,
  CONSTRAINT pk_trading_days PRIMARY KEY (market, trade_date),
  CONSTRAINT ck_trading_days_market CHECK (market IN ('US')),
  CONSTRAINT ck_trading_days_source CHECK (source IN ('EODHD'))
);

-- One listing, one trading day: the latest version of the bar (R-206). An update is allowed only
-- together with an insert of the replaced version into price_bar_revisions, in one transaction.
CREATE TABLE price_bars (
  listing_id   uuid          NOT NULL,
  trade_date   date          NOT NULL,
  open         numeric(18,6) NOT NULL,
  high         numeric(18,6) NOT NULL,
  low          numeric(18,6) NOT NULL,
  close        numeric(18,6) NOT NULL,
  volume       bigint        NOT NULL,
  currency     char(3)       NOT NULL,
  source       varchar(16)   NOT NULL,
  received_at  timestamptz   NOT NULL,
  -- 0 = original; +1 per provider correction.
  revision     smallint      NOT NULL DEFAULT 0,
  -- Name of the failed quality check (R-207); null = valid.
  check_failed varchar(32)   NULL,
  CONSTRAINT pk_price_bars PRIMARY KEY (listing_id, trade_date),
  CONSTRAINT fk_price_bars_listing FOREIGN KEY (listing_id) REFERENCES listings (id),
  CONSTRAINT ck_price_bars_source CHECK (source IN ('EODHD')),
  CONSTRAINT ck_price_bars_revision CHECK (revision >= 0)
);

-- The daily measure pass reads one date across all listings.
CREATE INDEX ix_price_bars_trade_date ON price_bars (trade_date);

-- Every replaced version of a bar (R-206, FR-006). Insert only.
CREATE TABLE price_bar_revisions (
  listing_id   uuid          NOT NULL,
  trade_date   date          NOT NULL,
  revision     smallint      NOT NULL,
  open         numeric(18,6) NOT NULL,
  high         numeric(18,6) NOT NULL,
  low          numeric(18,6) NOT NULL,
  close        numeric(18,6) NOT NULL,
  volume       bigint        NOT NULL,
  currency     char(3)       NOT NULL,
  source       varchar(16)   NOT NULL,
  received_at  timestamptz   NOT NULL,
  check_failed varchar(32)   NULL,
  replaced_at  timestamptz   NOT NULL,
  CONSTRAINT pk_price_bar_revisions PRIMARY KEY (listing_id, trade_date, revision),
  CONSTRAINT fk_price_bar_revisions_listing FOREIGN KEY (listing_id) REFERENCES listings (id),
  CONSTRAINT ck_price_bar_revisions_source CHECK (source IN ('EODHD'))
);

-- Splits and cash dividends per listing (R-202). Insert only; a changed provider value is a
-- coverage issue, not an overwrite. Spin-offs are not stored (known limit, analysis G3).
CREATE TABLE corporate_actions (
  id                uuid          NOT NULL,
  listing_id        uuid          NOT NULL,
  kind              varchar(16)   NOT NULL,
  -- Split: first day on the new basis. Dividend: ex-date.
  effective_date    date          NOT NULL,
  -- 4:1 -> 4/1; 1:10 reverse -> 1/10.
  ratio_numerator   numeric(12,0) NULL,
  ratio_denominator numeric(12,0) NULL,
  -- Per share, as traded.
  amount            numeric(18,6) NULL,
  currency          char(3)       NULL,
  source            varchar(16)   NOT NULL,
  retrieved_at      timestamptz   NOT NULL,
  CONSTRAINT pk_corporate_actions PRIMARY KEY (id),
  CONSTRAINT fk_corporate_actions_listing FOREIGN KEY (listing_id) REFERENCES listings (id),
  CONSTRAINT uq_corporate_actions_event UNIQUE (listing_id, kind, effective_date),
  CONSTRAINT ck_corporate_actions_kind CHECK (kind IN ('SPLIT', 'CASH_DIVIDEND')),
  CONSTRAINT ck_corporate_actions_source CHECK (source IN ('EODHD')),
  CONSTRAINT ck_corporate_actions_split CHECK (
    kind <> 'SPLIT'
    OR (ratio_numerator IS NOT NULL AND ratio_denominator IS NOT NULL AND ratio_numerator > 0
        AND ratio_denominator > 0 AND amount IS NULL AND currency IS NULL)),
  CONSTRAINT ck_corporate_actions_dividend CHECK (
    kind <> 'CASH_DIVIDEND'
    OR (amount IS NOT NULL AND currency IS NOT NULL AND ratio_numerator IS NULL AND ratio_denominator IS NULL))
);

-- Daily measures per listing (FR-007, FR-009, R-209). Insert only: never recomputed (R-206).
CREATE TABLE listing_market_measures (
  listing_id       uuid          NOT NULL,
  trade_date       date          NOT NULL,
  close            numeric(18,6) NOT NULL,
  -- Split-adjusted to trade_date's basis.
  high_52w         numeric(18,6) NOT NULL,
  high_52w_date    date          NOT NULL,
  -- close / high_52w - 1, never above 0.
  drawdown         numeric(9,6)  NOT NULL,
  high_window_kind varchar(16)   NOT NULL,
  -- Typical daily traded value: median close x volume over 63 trading days; null with < 21 bars.
  adtv_usd         numeric(20,2) NULL,
  computed_at      timestamptz   NOT NULL,
  rules_version    varchar(32)   NOT NULL,
  CONSTRAINT pk_listing_market_measures PRIMARY KEY (listing_id, trade_date),
  CONSTRAINT fk_listing_market_measures_listing FOREIGN KEY (listing_id) REFERENCES listings (id),
  CONSTRAINT ck_listing_market_measures_window CHECK (high_window_kind IN ('FULL', 'SINCE_LISTING')),
  CONSTRAINT ck_listing_market_measures_drawdown CHECK (drawdown <= 0 AND drawdown >= -1),
  CONSTRAINT ck_listing_market_measures_adtv CHECK (adtv_usd IS NULL OR adtv_usd >= 0)
);

-- Daily measures per company (FR-008, FR-008a, R-210). Insert only.
CREATE TABLE company_market_measures (
  company_id          uuid          NOT NULL,
  trade_date          date          NOT NULL,
  -- Null only when no class has both shares and a price.
  market_cap          numeric(22,2) NULL,
  market_cap_currency char(3)       NOT NULL,
  market_cap_partial  boolean       NOT NULL,
  -- XBRL class members left out; empty when not partial.
  missing_classes     text[]        NOT NULL DEFAULT '{}',
  -- Oldest share-count date used.
  shares_as_of        date          NULL,
  shares_accessions   text[]        NOT NULL DEFAULT '{}',
  enterprise_value    numeric(22,2) NULL,
  ev_status           varchar(16)   NOT NULL,
  ev_reason           varchar(32)   NULL,
  total_debt          numeric(22,2) NULL,
  cash                numeric(22,2) NULL,
  debt_fiscal_year    smallint      NULL,
  cash_fiscal_year    smallint      NULL,
  primary_listing_id  uuid          NOT NULL,
  computed_at         timestamptz   NOT NULL,
  rules_version       varchar(32)   NOT NULL,
  CONSTRAINT pk_company_market_measures PRIMARY KEY (company_id, trade_date),
  CONSTRAINT fk_company_market_measures_company FOREIGN KEY (company_id) REFERENCES companies (id),
  CONSTRAINT fk_company_market_measures_primary FOREIGN KEY (primary_listing_id) REFERENCES listings (id),
  CONSTRAINT ck_company_market_measures_currency CHECK (market_cap_currency IN ('USD')),
  CONSTRAINT ck_company_market_measures_ev_status CHECK (ev_status IN ('VALUE', 'UNAVAILABLE', 'NOT_MEANINGFUL')),
  CONSTRAINT ck_company_market_measures_ev_reason CHECK (
    ev_reason IN ('NO_TOTAL_DEBT', 'NO_CASH', 'NO_MARKET_CAP', 'BANK', 'INSURANCE')),
  CONSTRAINT ck_company_market_measures_ev_iff_value CHECK ((enterprise_value IS NOT NULL) = (ev_status = 'VALUE')),
  CONSTRAINT ck_company_market_measures_reason_iff_not_value CHECK ((ev_reason IS NULL) = (ev_status = 'VALUE')),
  CONSTRAINT ck_company_market_measures_partial CHECK (market_cap_partial OR cardinality(missing_classes) = 0)
);

-- One row per company for the Companies list and its sorts (SC-010). Upserted at the end of each
-- prices-daily run.
CREATE TABLE company_market_latest (
  company_id         uuid          NOT NULL,
  trade_date         date          NOT NULL,
  primary_listing_id uuid          NOT NULL,
  close              numeric(18,6) NOT NULL,
  currency           char(3)       NOT NULL,
  drawdown           numeric(9,6)  NOT NULL,
  high_52w           numeric(18,6) NOT NULL,
  high_52w_date      date          NOT NULL,
  high_window_kind   varchar(16)   NOT NULL,
  market_cap         numeric(22,2) NULL,
  market_cap_partial boolean       NOT NULL,
  enterprise_value   numeric(22,2) NULL,
  ev_status          varchar(16)   NOT NULL,
  ev_reason          varchar(32)   NULL,
  -- Of the most-traded listing.
  adtv_usd           numeric(20,2) NULL,
  updated_at         timestamptz   NOT NULL,
  CONSTRAINT pk_company_market_latest PRIMARY KEY (company_id),
  CONSTRAINT fk_company_market_latest_company FOREIGN KEY (company_id) REFERENCES companies (id),
  CONSTRAINT fk_company_market_latest_primary FOREIGN KEY (primary_listing_id) REFERENCES listings (id),
  CONSTRAINT ck_company_market_latest_window CHECK (high_window_kind IN ('FULL', 'SINCE_LISTING')),
  CONSTRAINT ck_company_market_latest_ev_status CHECK (ev_status IN ('VALUE', 'UNAVAILABLE', 'NOT_MEANINGFUL')),
  CONSTRAINT ck_company_market_latest_ev_iff_value CHECK ((enterprise_value IS NOT NULL) = (ev_status = 'VALUE')),
  CONSTRAINT ck_company_market_latest_reason_iff_not_value CHECK ((ev_reason IS NULL) = (ev_status = 'VALUE'))
);

CREATE INDEX ix_company_market_latest_drawdown ON company_market_latest (drawdown);
CREATE INDEX ix_company_market_latest_market_cap ON company_market_latest (market_cap DESC);
CREATE INDEX ix_company_market_latest_enterprise_value ON company_market_latest (enterprise_value DESC);

-- Price data health per listing, replaced each prices-daily run (FR-021, R-207, R-208). "Stale" is
-- decided at read time against trading_days (R-208).
CREATE TABLE price_coverage (
  listing_id          uuid         NOT NULL,
  first_bar_date      date         NULL,
  last_bar_date       date         NULL,
  last_valid_bar_date date         NULL,
  years               numeric(4,1) NOT NULL DEFAULT 0,
  -- Trading days without a bar between the first and last bar.
  gap_days            integer      NOT NULL DEFAULT 0,
  failed_bars         integer      NOT NULL DEFAULT 0,
  corrections_30d     integer      NOT NULL DEFAULT 0,
  history_status      varchar(24)  NOT NULL,
  -- A split with no matching SPLIT change in share facts within 15 months, or the reverse.
  split_mismatch      boolean      NOT NULL DEFAULT false,
  -- provider_symbol differs from <current ticker>.US after a ticker change (R-205, analysis G2).
  symbol_pending      boolean      NOT NULL DEFAULT false,
  computed_at         timestamptz  NOT NULL,
  CONSTRAINT pk_price_coverage PRIMARY KEY (listing_id),
  CONSTRAINT fk_price_coverage_listing FOREIGN KEY (listing_id) REFERENCES listings (id),
  CONSTRAINT ck_price_coverage_history_status CHECK (history_status IN ('LOADING', 'LOADED', 'NOT_IN_PRICE_PROVIDER')),
  CONSTRAINT ck_price_coverage_counts CHECK (
    years >= 0 AND gap_days >= 0 AND failed_bars >= 0 AND corrections_30d >= 0)
);

-- ECB reference rates against EUR, as published (FR-017, R-215). Insert only (ON CONFLICT DO NOTHING).
CREATE TABLE fx_rates (
  base         char(3)       NOT NULL,
  quote        char(3)       NOT NULL,
  rate_date    date          NOT NULL,
  rate         numeric(18,8) NOT NULL,
  source       varchar(16)   NOT NULL,
  retrieved_at timestamptz   NOT NULL,
  CONSTRAINT pk_fx_rates PRIMARY KEY (base, quote, rate_date),
  CONSTRAINT ck_fx_rates_base CHECK (base IN ('EUR')),
  CONSTRAINT ck_fx_rates_source CHECK (source IN ('ECB')),
  CONSTRAINT ck_fx_rates_rate_positive CHECK (rate > 0)
);
