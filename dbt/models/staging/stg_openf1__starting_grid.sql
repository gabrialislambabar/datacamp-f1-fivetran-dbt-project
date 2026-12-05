-- One row per driver per Grand Prix grid. session_key here is the qualifying session.
select
    meeting_key,
    session_key as qualifying_session_key,
    driver_number,
    position as grid_position,
    lap_duration as qualifying_lap_seconds
from {{ source('openf1', 'starting_grid') }}
where not coalesce(_fivetran_deleted, false)
