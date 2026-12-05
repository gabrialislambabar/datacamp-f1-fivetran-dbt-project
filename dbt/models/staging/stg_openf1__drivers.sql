-- One row per driver per session, with a stable driver_id and team_id.
-- driver_id is built from the name because car numbers can be reused across seasons.
select
    meeting_key,
    session_key,
    driver_number,
    {{ slugify("first_name || ' ' || last_name") }} as driver_id,
    {{ slugify('team_name') }} as team_id,
    full_name,
    first_name,
    last_name,
    name_acronym,
    broadcast_name,
    headshot_url,
    team_name,
    team_colour
from {{ source('openf1', 'drivers') }}
where not coalesce(_fivetran_deleted, false)
