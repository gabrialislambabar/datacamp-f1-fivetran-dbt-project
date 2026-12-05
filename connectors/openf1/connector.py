# Built using Connector SDK AI Plugin
# Plugin: fivetran-connector-sdk (claude-code) | Version: 2026.12.3.1
"""OpenF1 connector: loads what the fantasy category "The Charger" scores — places gained
from starting grid to finish — for one Formula 1 season. It syncs the session calendar, each
Grand Prix's starting grid (which OpenF1 attaches to the qualifying session), each Grand Prix's
race result, and the drivers in those sessions.

Source: https://openf1.org (unofficial, free for historical data, no auth).
See the Technical Reference documentation (https://fivetran.com/docs/connector-sdk/technical-reference)
and the Best Practices documentation (https://fivetran.com/docs/connector-sdk#connectordevelopmentbestpractices) for details
"""

# For reading configuration from a JSON file
import json

# For pacing requests and backing off between retries
import time

# For deciding whether a session has finished and when a weekend is settled
from datetime import datetime, timedelta, timezone

# For HTTP calls to the OpenF1 API (pre-installed in the Fivetran runtime)
import requests

# Import required classes from fivetran_connector_sdk
from fivetran_connector_sdk import Connector

# For enabling Logs in your connector code
from fivetran_connector_sdk import Logging as log

# For supporting Data operations like upsert(), update(), delete() and checkpoint()
from fivetran_connector_sdk import Operations as op


__BASE_URL = "https://api.openf1.org/v1"
# OpenF1's free tier allows 3 requests/second and 30 requests/minute. Space requests just
# under the per-minute cap so a full-season backfill stays within it.
__REQUEST_SPACING_SECONDS = 2.1
__MAX_ATTEMPTS = 5
__REQUEST_TIMEOUT_SECONDS = 60
# Live data (from a session until ~30 minutes after it) needs a paid plan, so only ask for a
# session once it is safely over.
__AFTER_SESSION_BUFFER = timedelta(minutes=45)
# Results can still change after the race (penalties, disqualifications), so a weekend is
# re-fetched on every sync until this long after the race, then marked complete.
__SETTLE_PERIOD = timedelta(days=3)
# A finished session still returning 404 after this long is worth a dashboard warning.
__MISSING_DATA_WARNING_AFTER = timedelta(hours=24)
__CHECKPOINT_INTERVAL_SECONDS = 60

__last_request_at = 0.0


def validate_configuration(configuration: dict):
    """
    Validate the configuration dictionary to ensure it contains all required parameters.
    This function is called at the start of the update method to ensure that the connector has all necessary configuration values.
    Args:
        configuration: a dictionary that holds the configuration settings for the connector.
    Raises:
        ValueError: if any required configuration parameter is missing.
    """
    year = str(configuration.get("year", "")).strip()
    if not year.isdigit() or int(year) < 2023:
        raise ValueError("Configuration 'year' must be a season from 2023 onwards, e.g. \"2026\".")
    # Optional: limit the sync to some race weekends, as a comma-separated list of meeting keys.
    for key in parse_meeting_keys(configuration):
        if key <= 0:
            raise ValueError(f"Configuration 'meeting_keys' has an invalid meeting key: {key}")


def parse_meeting_keys(configuration: dict):
    """
    Read the optional 'meeting_keys' setting (a comma-separated string, since configuration
    values must be flat strings) into a set of integers. Empty or missing means every Grand
    Prix in the season.
    Args:
        configuration: a dictionary that holds the configuration settings for the connector.
    Returns:
        A set of meeting keys (empty set means no filter).
    Raises:
        ValueError: if a value isn't an integer.
    """
    raw = str(configuration.get("meeting_keys", "") or "").strip()
    if not raw:
        return set()
    try:
        return {int(part) for part in raw.split(",") if part.strip()}
    except ValueError:
        raise ValueError(
            "Configuration 'meeting_keys' must be comma-separated integers, e.g. \"1300,1301\"."
        )


def schema(configuration: dict):
    """
    Define the schema function which lets you configure the schema your connector delivers.
    See the technical reference documentation for more details on the schema function:
    https://fivetran.com/docs/connector-sdk/technical-reference/connector-sdk-methods#schema
    Args:
        configuration: a dictionary that holds the configuration settings for the connector.
    """

    # Only columns whose type must be forced are declared; the rest are inferred so the
    # schema can evolve with the API.
    return [
        {
            # One row per session (practice, qualifying, sprint, race) in the season.
            "table": "sessions",
            "primary_key": ["session_key"],
            "columns": {
                "session_key": "INT",
                "meeting_key": "INT",
                "date_start": "UTC_DATETIME",
                "date_end": "UTC_DATETIME",
            },
        },
        {
            # One row per driver per grid. The grid hangs off the QUALIFYING session, not the
            # race: join it to the race through meeting_key.
            "table": "starting_grid",
            "primary_key": ["session_key", "driver_number"],
            "columns": {
                "session_key": "INT",
                "meeting_key": "INT",
                "driver_number": "INT",
                "position": "INT",  # null when the source sends text; raw value in position_text
                "position_text": "STRING",
                "lap_duration": "DOUBLE",
            },
        },
        {
            # One row per driver per Grand Prix race. position is null for drivers who weren't
            # classified (dnf/dns/dsq).
            "table": "session_result",
            "primary_key": ["session_key", "driver_number"],
            "columns": {
                "session_key": "INT",
                "meeting_key": "INT",
                "driver_number": "INT",
                "position": "INT",
                "position_text": "STRING",
                "gap_to_leader": "STRING",  # seconds, "+1 LAP" text, or null
                "duration": "DOUBLE",
            },
        },
        {
            # One row per driver per session (qualifying and race), for names and teams.
            "table": "drivers",
            "primary_key": ["session_key", "driver_number"],
            "columns": {
                "session_key": "INT",
                "meeting_key": "INT",
                "driver_number": "INT",
            },
        },
    ]


def update(configuration: dict, state: dict):
    """
    Define the update function, which is a required function, and is called by Fivetran during each sync.
    See the technical reference documentation for more details on the update function
    https://fivetran.com/docs/connector-sdk/technical-reference/connector-sdk-methods#update
    Args:
        configuration: A dictionary containing connection details
        state: A dictionary containing state information from previous runs
        The state dictionary is empty for the first sync or for any full re-sync
    """

    # Validate the configuration to ensure it contains all required values.
    validate_configuration(configuration=configuration)

    year = int(configuration["year"])
    wanted_meetings = parse_meeting_keys(configuration)

    # State: the race weekends that are finished, loaded and past the settle period. They are
    # skipped on later syncs; every other weekend is (re)fetched. Empty on the first sync and
    # after a full re-sync.
    complete_meetings = set(state.get("complete_meetings", []))
    now = datetime.now(timezone.utc)

    try:
        http = requests.Session()

        # The calendar is small (about 130 sessions a season), so it's reloaded in one call each sync.
        sessions = fetch_rows(http, "sessions", {"year": year}) or []
        if wanted_meetings:
            sessions = [s for s in sessions if s.get("meeting_key") in wanted_meetings]
        for session in sessions:
            # The 'upsert' operation inserts the row, or updates it if the primary key exists.
            op.upsert(table="sessions", data=normalize_session(session))
        log.info(f"sessions: {len(sessions)} rows for {year}")

        weekends = grand_prix_weekends(sessions)
        unknown = wanted_meetings - {w["meeting_key"] for w in weekends}
        if unknown:
            op.warning(f"meeting_keys with no Grand Prix race in {year}: {sorted(unknown)}")
        to_sync = [w for w in weekends if w["meeting_key"] not in complete_meetings]
        log.info(
            f"{len(weekends)} Grand Prix weekends, {len(weekends) - len(to_sync)} already complete, "
            f"{len(to_sync)} to fetch"
        )

        last_checkpoint = time.monotonic()
        for index, weekend in enumerate(to_sync, start=1):
            if sync_weekend(http, weekend, now):
                complete_meetings.add(weekend["meeting_key"])
            log.info(f"weekend {index}/{len(to_sync)} done: meeting {weekend['meeting_key']}")
            # Checkpoint on a time cadence (not after every weekend) so a long backfill can
            # resume without flushing too often.
            if time.monotonic() - last_checkpoint >= __CHECKPOINT_INTERVAL_SECONDS:
                op.checkpoint(state={"complete_meetings": sorted(complete_meetings)})
                last_checkpoint = time.monotonic()

        # Final checkpoint: saves state and tells Fivetran it is safe to write to the destination.
        op.checkpoint(state={"complete_meetings": sorted(complete_meetings)})
        log.info(f"Sync finished; {len(complete_meetings)} weekends complete")

    except Exception as e:
        # In case of an exception, raise a runtime error
        raise RuntimeError(f"Failed to sync data: {str(e)}")


def grand_prix_weekends(sessions: list):
    """
    Group sessions into Grand Prix weekends: the race (session_name 'Race'; sprints are also
    session_type 'Race', so the name is what tells them apart) and the qualifying session that
    sets its starting grid. Testing weekends have no race and are left out, as are cancelled
    sessions.
    Args:
        sessions: session rows from the OpenF1 sessions endpoint.
    Returns:
        A list of dicts with meeting_key, qualifying (or None) and race, oldest race first.
    """
    by_meeting = {}
    for session in sessions:
        if session.get("is_cancelled"):
            continue
        name = session.get("session_name")
        if name in ("Race", "Qualifying"):
            by_meeting.setdefault(session["meeting_key"], {})[name] = session
    weekends = [
        {"meeting_key": key, "qualifying": found.get("Qualifying"), "race": found["Race"]}
        for key, found in by_meeting.items()
        if "Race" in found
    ]
    return sorted(weekends, key=lambda w: w["race"]["date_start"])


def sync_weekend(http: requests.Session, weekend: dict, now: datetime):
    """
    Load one Grand Prix weekend: the starting grid and drivers once qualifying is over (so the
    grid is there before the race), then the race result and drivers once the race is over.
    Args:
        http: the shared requests session.
        weekend: a dict from grand_prix_weekends().
        now: the sync start time (UTC).
    Returns:
        True when the weekend is complete: grid and result loaded and the race is past the
        settle period, so later syncs can skip it.
    """
    qualifying, race = weekend["qualifying"], weekend["race"]
    grid_loaded = qualifying is None  # no qualifying session listed: nothing to wait for
    result_loaded = False

    if qualifying is not None and has_ended(qualifying, now):
        grid = fetch_rows(http, "starting_grid", {"session_key": qualifying["session_key"]})
        if grid is None:
            report_missing("starting_grid", qualifying, now)
        else:
            for row in grid:
                op.upsert(table="starting_grid", data=normalize_positioned(row))
            grid_loaded = True
        upsert_drivers(http, qualifying)

    if has_ended(race, now):
        result = fetch_rows(http, "session_result", {"session_key": race["session_key"]})
        if result is None:
            report_missing("session_result", race, now)
        else:
            for row in result:
                op.upsert(table="session_result", data=normalize_result(row))
            result_loaded = True
        upsert_drivers(http, race)

    settled = now - parse_utc(race["date_end"]) > __SETTLE_PERIOD
    return grid_loaded and result_loaded and settled


def upsert_drivers(http: requests.Session, session: dict):
    """
    Load the drivers (name, acronym, team) taking part in one session. A missing list is
    logged, not warned about: the grid and result carry driver_number regardless.
    Args:
        http: the shared requests session.
        session: a session row.
    """
    rows = fetch_rows(http, "drivers", {"session_key": session["session_key"]})
    if rows is None:
        log.info(f"drivers: none yet for session {session['session_key']}")
        return
    for row in rows:
        op.upsert(table="drivers", data=row)


def fetch_rows(http: requests.Session, endpoint: str, params: dict):
    """
    GET one OpenF1 endpoint, paced and with retries. OpenF1 has no pagination; one call
    returns every matching row.
    - 404 means "No results found" (for example, a session that hasn't happened yet) and
      returns None rather than raising.
    - 429, 5xx, timeouts and connection errors are retried with exponential backoff,
      honouring Retry-After.
    - Any other 4xx fails the sync: the request itself is wrong.
    Args:
        http: the shared requests session.
        endpoint: the endpoint name, e.g. 'session_result'.
        params: query filters, e.g. {'session_key': 11428}.
    Returns:
        A list of row dicts, or None when the API has no rows for the filter.
    """
    global __last_request_at
    url = f"{__BASE_URL}/{endpoint}"
    for attempt in range(1, __MAX_ATTEMPTS + 1):
        # Pace every request, retries included, to stay polite to a free public API.
        wait = __REQUEST_SPACING_SECONDS - (time.monotonic() - __last_request_at)
        if wait > 0:
            time.sleep(wait)
        __last_request_at = time.monotonic()
        backoff = min(2**attempt, 60)
        try:
            response = http.get(url, params=params, timeout=__REQUEST_TIMEOUT_SECONDS)
        except (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
            requests.exceptions.ChunkedEncodingError,
        ) as e:
            if attempt == __MAX_ATTEMPTS:
                raise RuntimeError(f"{endpoint} {params}: failed after {attempt} attempts: {e}")
            log.warning(f"{endpoint} {params}: {type(e).__name__}, retry {attempt} in {backoff}s")
            time.sleep(backoff)
            continue

        status = response.status_code
        if status == 200:
            return response.json()
        if status == 404:
            return None
        if status == 429 or status >= 500:
            if attempt == __MAX_ATTEMPTS:
                raise RuntimeError(f"{endpoint} {params}: HTTP {status} after {attempt} attempts")
            retry_after = response.headers.get("Retry-After", "")
            delay = int(retry_after) if retry_after.isdigit() else backoff
            log.warning(f"{endpoint} {params}: HTTP {status}, retry {attempt} in {delay}s")
            time.sleep(delay)
            continue
        raise RuntimeError(f"{endpoint} {params}: HTTP {status}: {response.text[:200]}")
    raise RuntimeError(f"{endpoint} {params}: no response")


def report_missing(endpoint: str, session: dict, now: datetime):
    """
    Note that a finished session has no data yet. Shortly after a session that's normal (the
    API publishes a few minutes after the official results); a day later it's surfaced on the
    dashboard. Either way the weekend stays incomplete and is fetched again next sync.
    Args:
        endpoint: the endpoint that returned 404.
        session: the session row.
        now: the sync start time (UTC).
    """
    message = (
        f"{endpoint}: no rows yet for {session.get('location')} "
        f"{session.get('session_name')} (session {session['session_key']})"
    )
    if now - parse_utc(session["date_end"]) > __MISSING_DATA_WARNING_AFTER:
        op.warning(message)
    else:
        log.info(message)


def has_ended(session: dict, now: datetime):
    """
    True once a session's scheduled end plus a buffer has passed. Before that the API either
    has nothing or serves live data, which needs a paid plan.
    Args:
        session: a session row with date_end.
        now: the sync start time (UTC).
    """
    return now >= parse_utc(session["date_end"]) + __AFTER_SESSION_BUFFER


def parse_utc(value: str):
    """
    Parse an OpenF1 ISO-8601 timestamp (e.g. '2026-11-29T16:00:00+00:00') as UTC.
    Args:
        value: the timestamp string.
    """
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def normalize_session(row: dict):
    """
    Format a session row's timestamps as UTC '%Y-%m-%dT%H:%M:%SZ'; other fields pass through.
    Args:
        row: a session row.
    """
    row = dict(row)
    for field in ("date_start", "date_end"):
        if row.get(field):
            row[field] = parse_utc(row[field]).strftime("%Y-%m-%dT%H:%M:%SZ")
    return row


def to_int_or_none(value):
    """
    Return value as an int when it is a whole number (or a string holding one), else None.
    Args:
        value: any JSON value.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def normalize_positioned(row: dict):
    """
    Keep position typed as an integer. The source sometimes sends text instead of a number
    (for example "RT"); that becomes position = null, with the raw value kept in position_text.
    Args:
        row: a starting_grid or session_result row.
    """
    row = dict(row)
    raw = row.get("position")
    row["position_text"] = None if raw is None else str(raw)
    row["position"] = to_int_or_none(raw)
    return row


def normalize_result(row: dict):
    """
    Type a race result row. gap_to_leader mixes numbers, "+N LAP(S)" text and null, so it is
    kept as text. duration is the race time in seconds, or null (lapped cars, non-finishers);
    anything that isn't a number becomes null.
    Args:
        row: a session_result row.
    """
    row = normalize_positioned(row)
    gap = row.get("gap_to_leader")
    row["gap_to_leader"] = None if gap is None else str(gap)
    duration = row.get("duration")
    is_number = isinstance(duration, (int, float)) and not isinstance(duration, bool)
    row["duration"] = float(duration) if is_number else None
    return row


# Create the connector object using the schema and update functions
connector = Connector(update=update, schema=schema)

# Check if the script is being run as the main module.
# This is Python's standard entry method allowing your script to be run directly from the command line or IDE 'run' button.
#
# IMPORTANT: The recommended way to test your connector is using the Fivetran debug command:
#   fivetran debug
#
# This local testing block is provided as a convenience for quick debugging during development,
# such as using IDE debug tools (breakpoints, step-through debugging, etc.).
# Note: This method is not called by Fivetran when executing your connector in production.
# Always test using 'fivetran debug' prior to finalizing and deploying your connector.
if __name__ == "__main__":
    # Open the configuration.json file and load its contents
    with open("configuration.json", "r") as f:
        configuration = json.load(f)

    # Test the connector locally
    connector.debug(configuration=configuration)
