-- One row per driver who has taken part in a loaded Grand Prix session this season, including
-- stand-ins. Names and number are as of the driver's latest session.
with appearances as (
    select
        d.*,
        s.starts_at
    from {{ ref('stg_openf1__drivers') }} as d
    join {{ ref('stg_openf1__sessions') }} as s using (session_key)
)

select
    driver_id,
    arg_max(driver_number, starts_at) as driver_number,
    arg_max(full_name, starts_at) as full_name,
    arg_max(first_name, starts_at) as first_name,
    arg_max(last_name, starts_at) as last_name,
    arg_max(name_acronym, starts_at) as name_acronym,
    arg_max(broadcast_name, starts_at) as broadcast_name,
    arg_max(headshot_url, starts_at) as headshot_url,
    arg_max(team_id, starts_at) as latest_team_id,
    count(distinct team_id) as teams_this_season
from appearances
group by driver_id
