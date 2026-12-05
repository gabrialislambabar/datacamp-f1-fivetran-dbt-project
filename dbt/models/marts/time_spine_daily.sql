{{ config(materialized='table') }}

-- One row per day, used by MetricFlow as the time spine for time-based metric queries.
-- Cover the season plus a margin either side.
with days as (
    select unnest(
        generate_series(date '2023-01-01', date '2026-12-31', interval 1 day)
    ) as date_day
)

select cast(date_day as date) as date_day
from days
