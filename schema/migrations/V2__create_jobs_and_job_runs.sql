-- Scheduled worker jobs and their runs (data-model.md, research R-014).
-- `jobs` is reference data owned by migrations; `job_runs` is written only by hl-invest-worker.

CREATE TABLE jobs (
  id            uuid         NOT NULL,
  -- The worker's key: CLI argument, advisory lock, job_runs.job_name. The API uses `id`.
  name          varchar(64)  NOT NULL,
  display_name  varchar(255) NOT NULL,
  -- Kept at 2 x the chart's schedule interval; changing the interval needs a migration.
  stale_after   interval     NOT NULL,
  -- Equals the CronJob's activeDeadlineSeconds.
  max_duration  interval     NOT NULL,
  -- The clock for "stale with no runs yet".
  registered_at timestamptz  NOT NULL DEFAULT now(),
  CONSTRAINT pk_jobs PRIMARY KEY (id),
  CONSTRAINT uq_jobs_name UNIQUE (name),
  CONSTRAINT ck_jobs_name_slug CHECK (name ~ '^[a-z][a-z0-9-]*$'),
  CONSTRAINT ck_jobs_stale_after_positive CHECK (stale_after > interval '0'),
  CONSTRAINT ck_jobs_max_duration_positive CHECK (max_duration > interval '0')
);

INSERT INTO jobs (id, name, display_name, stale_after, max_duration)
VALUES ('3f6c1a9e-2b47-4d8a-9e15-7c0b2d4f6a18', 'heartbeat', 'Heartbeat', interval '48 hours', interval '1 hour');

CREATE TABLE job_runs (
  id               uuid         NOT NULL,
  job_name         varchar(64)  NOT NULL,
  status           varchar(16)  NOT NULL,
  started_at       timestamptz  NOT NULL,
  finished_at      timestamptz  NULL,
  records_fetched  integer      NOT NULL DEFAULT 0,
  records_rejected integer      NOT NULL DEFAULT 0,
  records_written  integer      NOT NULL DEFAULT 0,
  failure_reason   varchar(500) NULL,
  worker_version   varchar(64)  NOT NULL,
  CONSTRAINT pk_job_runs PRIMARY KEY (id),
  CONSTRAINT fk_job_runs_job FOREIGN KEY (job_name) REFERENCES jobs (name),
  CONSTRAINT ck_job_runs_status CHECK (status IN ('RUNNING', 'SUCCEEDED', 'FAILED')),
  CONSTRAINT ck_job_runs_finished_iff_not_running CHECK ((finished_at IS NULL) = (status = 'RUNNING')),
  CONSTRAINT ck_job_runs_finished_after_start CHECK (finished_at IS NULL OR finished_at >= started_at),
  CONSTRAINT ck_job_runs_reason_iff_failed CHECK ((failure_reason IS NOT NULL) = (status = 'FAILED')),
  CONSTRAINT ck_job_runs_fetched_non_negative CHECK (records_fetched >= 0),
  CONSTRAINT ck_job_runs_rejected_non_negative CHECK (records_rejected >= 0),
  CONSTRAINT ck_job_runs_written_non_negative CHECK (records_written >= 0)
);

-- History and latest run.
CREATE INDEX ix_job_runs_job_started ON job_runs (job_name, started_at DESC);
-- Last success.
CREATE INDEX ix_job_runs_job_succeeded ON job_runs (job_name, finished_at DESC) WHERE status = 'SUCCEEDED';
