# dbt project (`f1`)

Models the OpenF1 data landed by `connectors/openf1/` into facts and dimensions for The Charger,
the fantasy category that scores places gained from starting grid to finish.

Runs on dbt v2's built-in DuckDB. `profiles.yml` attaches the connector's local output
(`../connectors/openf1/files/warehouse.db`) read-only as `raw`, and writes the models to
`dbt/f1.duckdb`.

## Layers

Staging (views, one per source table, renamed and typed):

| Model | One row is |
|---|---|
| `stg_openf1__sessions` | a session in the season |
| `stg_openf1__starting_grid` | a driver's grid slot (keyed by the qualifying session) |
| `stg_openf1__session_result` | a driver's race classification |
| `stg_openf1__drivers` | a driver in a session, with `driver_id` and `team_id` |

Marts (tables):

| Model | Grain | Notes |
|---|---|---|
| `dim_races` | one row per Grand Prix weekend | includes cancelled races; `round_number` counts only races that go ahead |
| `dim_drivers` | one row per driver this season | stable `driver_id` from the name; `latest_team_id` |
| `dim_teams` | one row per team | `team_id`, name and colour |
| `fct_race_results` | one row per driver per Grand Prix | race result + starting grid, with `places_gained` |
| `standings_charger` | one row per driver per round | running total of `places_gained` and the rank after each round |

`places_gained = grid_position - finish_position`. A race doesn't count when the driver has no
classified finish (early retirement, non-start, disqualification). Sprints are not loaded, so
`points` on the fact table are Grand Prix points only.

## Semantic layer

`fct_race_results` is a semantic model, and `dim_drivers` / `dim_teams` are semantic dimensions, so
metrics can be sliced by driver name, acronym, team or round. The headline metric is
**`average_places_gained`** — mean places gained per Grand Prix by driver. `total_places_gained`
(The Charger itself) and `races_scored` are defined alongside it.

`models/marts/time_spine_daily.sql` is registered as the MetricFlow time spine, which MetricFlow
requires once a time dimension exists. `agg_time_dimension` is set per metric rather than at model
level: dbt 2.0 rejects it on `semantic_model` and only reads it from the metric.

Validate and query it with the local MetricFlow CLI:

```bash
mf validate-configs                        # semantic + warehouse validation
mf list metrics                            # metrics and the dimensions they accept
mf query --metrics average_places_gained --group-by driver__full_name --order "-average_places_gained"
```

`mf` needs the `dbt-duckdb` adapter installed alongside `dbt-metricflow`, because MetricFlow loads
profiles through the Python adapter registry (dbt v2's own CLI does not).

## Run it

From this folder, with the repo-root venv active (dbt v2 is on PATH from its own installer):

```bash
source ../.venv/bin/activate     # for duckdb/metricflow tooling, optional for dbt itself
dbt build --profiles-dir .       # 9 models + 32 data tests
dbt parse --profiles-dir .       # regenerates target/semantic_manifest.json
```

`dbt build` must run after the connector's `fivetran debug`, because the models read
`../connectors/openf1/files/warehouse.db`.
