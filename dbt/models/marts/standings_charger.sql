-- The Charger standings: one row per driver and round, with the running total of places gained
-- after that round and the driver's rank. Only rounds with race results loaded appear.
--
-- A race counts (scores its places gained) only when the driver is classified: retirement before
-- classification, a non-start or a disqualification score nothing. Ties share a rank with no
-- tie-break.
with results as (
    select * from {{ ref('fct_race_results') }}
),

by_round as (
    select
        round_number,
        driver_id,
        cast(sum(places_gained) as integer) as round_value,
        cast(count(places_gained) as integer) as races_counted
    from results
    group by 1, 2
),

first_round as (
    select driver_id, min(round_number) as first_round_number
    from results
    group by 1
),

-- A row for every driver in every round from their first race on, so their running total
-- carries through rounds they missed.
spine as (
    select
        rounds.race_id,
        rounds.round_number,
        first_round.driver_id
    from {{ ref('dim_races') }} as rounds
    join first_round on rounds.round_number >= first_round.first_round_number
    where rounds.has_results and rounds.round_number is not null
),

running as (
    select
        spine.round_number,
        spine.race_id,
        spine.driver_id,
        by_round.round_value,
        cast(sum(coalesce(by_round.round_value, 0)) over (
            partition by spine.driver_id order by spine.round_number
        ) as integer) as value,
        cast(sum(coalesce(by_round.races_counted, 0)) over (
            partition by spine.driver_id order by spine.round_number
        ) as integer) as races_counted
    from spine
    left join by_round
        on by_round.round_number = spine.round_number
        and by_round.driver_id = spine.driver_id
)

select
    'The Charger' as category,
    round_number,
    race_id,
    driver_id,
    round_value,
    value,
    races_counted,
    -- Ties share a rank (1, 2, 2, 4).
    rank() over (partition by round_number order by value desc) as rank
from running
