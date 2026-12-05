-- One row per session. Timestamps are UTC.
select
    session_key,
    meeting_key,
    year as season,
    session_name,
    session_type,
    date_start as starts_at,
    date_end as ends_at,
    location,
    country_name,
    country_code,
    circuit_short_name as circuit_name,
    coalesce(is_cancelled, false) as is_cancelled
from {{ source('openf1', 'sessions') }}
where not coalesce(_fivetran_deleted, false)
