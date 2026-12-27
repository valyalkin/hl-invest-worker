-- Filed values the worker has found to be wrong in scale (003 T117): a filing that tagged
-- Berkshire's share count x 1,000,000, or an "in thousands" table read as units. Facts stay
-- append-only; an exclusion only stops a version from being any period's value. Insert only.
CREATE TABLE fact_exclusions (
  fact_id       uuid         PRIMARY KEY,
  reason        varchar(16)  NOT NULL,
  detail        varchar(200) NOT NULL,
  rules_version varchar(32)  NOT NULL,
  decided_at    timestamptz  NOT NULL,
  CONSTRAINT fk_fact_exclusions_fact FOREIGN KEY (fact_id)
    REFERENCES financial_facts (id) ON DELETE CASCADE,
  CONSTRAINT ck_fact_exclusions_reason CHECK (reason IN ('SCALE'))
);
