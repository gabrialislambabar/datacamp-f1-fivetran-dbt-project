-- One row per driver per Grand Prix race.
select
    meeting_key,
    session_key as race_session_key,
    driver_number,
    position as finish_position,
    position is not null as is_classified,
    coalesce(dnf, false) as did_not_finish,
    coalesce(dns, false) as did_not_start,
    coalesce(dsq, false) as is_disqualified,
    number_of_laps as laps_completed,
    points,
    duration as race_time_seconds,
    gap_to_leader
from {{ source('openf1', 'session_result') }}
where not coalesce(_fivetran_deleted, false)
