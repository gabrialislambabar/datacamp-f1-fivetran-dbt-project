-- One row per driver per Grand Prix race: the race result with the starting grid alongside, so
-- places gained is one column. Grand Prix only; Sprint results and points are not loaded, so
-- points here are Grand Prix points, not championship totals.
with results as (
    select
        r.*,
        d.driver_id
    from {{ ref('stg_openf1__session_result') }} as r
    left join {{ ref('stg_openf1__drivers') }} as d
        on d.session_key = r.race_session_key
        and d.driver_number = r.driver_number
),

grids as (
    select
        g.meeting_key,
        g.grid_position,
        g.qualifying_lap_seconds,
        d.driver_id
    from {{ ref('stg_openf1__starting_grid') }} as g
    left join {{ ref('stg_openf1__drivers') }} as d
        on d.session_key = g.qualifying_session_key
        and d.driver_number = g.driver_number
)

select
    races.race_id,
    races.round_number,
    races.race_starts_at as race_date,
    results.driver_id,
    -- The team the driver raced for at this Grand Prix (drivers can change team mid-season).
    team.team_id,
    results.race_session_key,
    grids.grid_position,
    grids.qualifying_lap_seconds,
    results.finish_position,
    -- The Charger: grid minus finish, only when the driver has both.
    case when results.is_classified and grids.grid_position is not null
        then grids.grid_position - results.finish_position
    end as places_gained,
    results.is_classified,
    results.did_not_finish,
    results.did_not_start,
    results.is_disqualified,
    results.laps_completed,
    results.points,
    results.race_time_seconds,
    results.gap_to_leader
from results
join {{ ref('dim_races') }} as races on races.race_id = results.meeting_key
-- Team at this race, taken from the driver's appearance in the race session.
left join {{ ref('stg_openf1__drivers') }} as team
    on team.session_key = results.race_session_key
    and team.driver_number = results.driver_number
left join grids
    on grids.meeting_key = results.meeting_key
    and grids.driver_id = results.driver_id
