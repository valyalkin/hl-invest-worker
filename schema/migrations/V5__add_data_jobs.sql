-- The two 002 data jobs (data-model.md "jobs and job_runs"). Additive: the 001 heartbeat leaves
-- rule_set_version null.

ALTER TABLE job_runs ADD COLUMN rule_set_version varchar(48) NULL;

-- Weekly jobs: stale after 2 x the weekly interval; max_duration equals the CronJob's
-- activeDeadlineSeconds.
INSERT INTO jobs (id, name, display_name, stale_after, max_duration)
VALUES ('b76c17a6-cf4a-489a-b32d-0579a8aa9be5', 'universe-refresh', 'Universe refresh',
        interval '14 days', interval '1 hour'),
       ('218f6bd5-8777-4b65-916a-01b288574511', 'fundamentals-refresh', 'Fundamentals refresh',
        interval '14 days', interval '1 hour');
