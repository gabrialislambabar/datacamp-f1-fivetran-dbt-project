-- One row per team that has entered a car in a loaded Grand Prix session this season.
with appearances as (
    select
        d.team_id,
        d.team_name,
        d.team_colour,
        s.starts_at
    from {{ ref('stg_openf1__drivers') }} as d
    join {{ ref('stg_openf1__sessions') }} as s using (session_key)
)

select
    team_id,
    arg_max(team_name, starts_at) as team_name,
    arg_max(team_colour, starts_at) as team_colour
from appearances
group by team_id
