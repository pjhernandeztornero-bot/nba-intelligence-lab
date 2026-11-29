
import json
import datetime as dt
import statistics as st
import pathlib
from zoneinfo import ZoneInfo

VERSION = "player-3.5.0"
TZ = ZoneInfo("Europe/Madrid")
NOW = dt.datetime.now(TZ)

DATA = pathlib.Path("data.json")
OUTPUT = pathlib.Path("player_predictions.json")

d = json.loads(DATA.read_text())

old = json.loads(OUTPUT.read_text()) if OUTPUT.exists() else {}

forecasts = old.get("predictions", {})
games = d.get("games", [])
players = d.get("player_boxscores", {})
boxes = d.get("boxscores", {})
teams = d.get("teams", {})
injuries = d.get("injuries", {})

FIELDS = ["points", "rebounds", "assists", "minutes"]

def mean(values, default=None):
    return st.mean(values) if values else default

def clamp(x, low, high):
    return max(low, min(high, x))

def key(g):
    return "|".join(g[:3])

def start(g):
    return dt.datetime.fromisoformat(g[6])

def norm(s):
    return "".join(c for c in str(s).lower() if c.isalnum())

def opponent(g, team):
    return g[2] if g[1] == team else g[1]

def valid_game(g):
    return len(g) >= 7 and bool(g[6])

def complete(g):
    return valid_game(g) and g[3] is not None and g[4] is not None

finished = sorted(
    [g for g in games if complete(g)
     and start(g) + dt.timedelta(hours=4) <= NOW],
    key=start
)

def history(team):
    return [
        g for g in finished
        if team in g[1:3]
        and team in players.get(key(g), {})
    ]

def player_history(team, pid, hist):
    result = []
    for g in hist:
        p = players.get(key(g), {}).get(team, {}).get(pid)
        if p and p.get("played") and p.get("minutes", 0) > 0:
            result.append((g, p))
    return result

def averages(records):
    result = {"n": len(records)}
    for field in FIELDS + [
        "fgm", "fga", "tpm", "tpa",
        "ftm", "fta", "steals",
        "blocks", "turnovers"
    ]:
        result[field] = mean([
            p[field] for g, p in records
            if isinstance(p.get(field), (int, float))
        ])

    result["starter_pct"] = (
        round(100 * mean([
            bool(p.get("starter")) for g, p in records
        ]), 1) if records else None
    )

    fga = sum(p.get("fga", 0) for g, p in records)
    fgm = sum(p.get("fgm", 0) for g, p in records)
    fta = sum(p.get("fta", 0) for g, p in records)
    pts = sum(p.get("points", 0) for g, p in records)

    result["fg_pct"] = 100 * fgm / fga if fga else None
    result["ts_pct"] = (
        100 * pts / (2 * (fga + .44 * fta))
        if fga + .44 * fta else None
    )

    return {
        k: round(v, 2) if isinstance(v, float) else v
        for k, v in result.items()
    }

def weighted_minutes(records):
    all_minutes = mean([p["minutes"] for g, p in records])
    m10 = mean([p["minutes"] for g, p in records[-10:]])
    m5 = mean([p["minutes"] for g, p in records[-5:]])

    return .20 * all_minutes + .35 * m10 + .45 * m5

def rate(records, field):
    minutes = sum(p["minutes"] for g, p in records)
    return (
        sum(p.get(field, 0) for g, p in records) / minutes
        if minutes else 0
    )

def weighted_rate(records, field):
    return (
        .20 * rate(records, field)
        + .35 * rate(records[-10:], field)
        + .45 * rate(records[-5:], field)
    )

def injury_records(team):
    if not injuries.get("available"):
        return [], False

    try:
        checked = dt.datetime.fromisoformat(injuries["checked"])
        age = (NOW - checked).total_seconds() / 3600
        if not 0 <= age <= 6:
            return [], False
    except (ValueError, KeyError, TypeError):
        return [], False

    for name, records in injuries.get("teams", {}).items():
        if norm(name).endswith(norm(team)):
            return records, True

    return [], False

def injury_match(records, pid, name):
    matches = [
        r for r in records
        if str(r.get("matched_profile_id") or r.get("id") or "") == pid
        or norm(r.get("name")) == norm(name)
    ]
    return matches[0] if len(matches) == 1 else {}

def pace(team):
    value = teams.get(team, {}).get("advanced10", {}).get("pace")
    if isinstance(value, (int, float)) and value > 0:
        return value

    values = [
        boxes.get(key(g), {}).get("possessions")
        for g in history(team)[-10:]
    ]
    values = [
        v for v in values
        if isinstance(v, (int, float)) and v > 0
    ]
    return mean(values) if len(values) >= 5 else None

ratings = [
    s.get("advanced10", {}).get("drtg")
    for s in teams.values()
]

league_drtg = mean([
    v for v in ratings
    if isinstance(v, (int, float)) and v > 0
])

def defense_factor(team):
    value = teams.get(team, {}).get("advanced10", {}).get("drtg")
    if not value or not league_drtg:
        return 1.0, False
    return clamp(1 + .5 * (value / league_drtg - 1), .92, 1.08), True

def rebound_environment(team):
    values = []

    for g in history(team)[-10:]:
        box = boxes.get(key(g), {})
        if not box:
            continue

        a = box.get("away", {})
        h = box.get("home", {})
        required = ["fga", "fgm"]

        if not all(k in a and k in h for k in required):
            continue

        values.append(
            a["fga"] - a["fgm"]
            + h["fga"] - h["fgm"]
        )

    return mean(values) if len(values) >= 5 else None

def rest_hours(team, target):
    dates = [
        start(g) for g in games
        if valid_game(g)
        and team in g[1:3]
        and start(g) < target
    ]
    return (
        round((target - max(dates)).total_seconds() / 3600, 1)
        if dates else None
    )

def project_team(g, team):

    rival = opponent(g, team)
    hist = history(team)
    report, injury_known = injury_records(team)

    # Recent observed rotation, not confirmed roster.
    candidates = {}

    for previous in hist[-5:]:
        roster = players.get(key(previous), {}).get(team, {})
        for pid, p in roster.items():
            candidates[pid] = p

    projections = []
    own_pace = pace(team)
    rival_pace = pace(rival)

    pace_factor = (
        clamp((own_pace + rival_pace) / (2 * own_pace), .90, 1.10)
        if own_pace and rival_pace else 1.0
    )

    defense, defense_known = defense_factor(rival)

    own_reb = rebound_environment(team)
    rival_reb = rebound_environment(rival)

    reb_factor = (
        clamp((own_reb + rival_reb) / (2 * own_reb), .92, 1.08)
        if own_reb and rival_reb else 1.0
    )

    rest = rest_hours(team, start(g))
    fatigue = .98 if rest is not None and rest < 26 else 1.0

    absent_minutes = 0

    for pid, p in candidates.items():
        name = p.get("name", pid)
        records = player_history(team, pid, hist)

        if len(records) < 3:
            continue

        injury = injury_match(report, pid, name)
        status = str(injury.get("status", "")).lower().strip()

        mins = weighted_minutes(records)
        recent_played = sum(
            bool(players.get(key(x), {}).get(team, {}).get(pid, {}).get("played"))
            for x in hist[-5:]
        )

        if status == "out":
            absent_minutes += mins * recent_played / max(1, len(hist[-5:]))

        projections.append({
            "id": pid,
            "name": name,
            "team": team,
            "status": status or "unknown",
            "injury_report_found": injury_known,
            "records": records,
            "base_minutes": mins,
            "recent_games_played": recent_played
        })

    active = [
        p for p in projections
        if p["status"] != "out"
        and (p["recent_games_played"] >= 2
             or p["status"] in ["probable", "available", "questionable"])
    ]

    rotation_minutes = sum(p["base_minutes"] for p in active)

    expected_scale = (
        clamp(1 + absent_minutes / rotation_minutes, 1, 1.12)
        if rotation_minutes else 1
    )

    for p in projections:
        records = p.pop("records")
        status = p["status"]
        base_minutes = p["base_minutes"]

        season = averages(records)
        last5 = averages(records[-5:])
        last10 = averages(records[-10:])

        venue_records = [
            (x, r) for x, r in records
            if (x[2] == team) == (g[2] == team)
        ]

        h2h_records = [
            (x, r) for x, r in records
            if opponent(x, team) == rival
        ][-3:]

        p["season"] = season
        p["last5"] = last5
        p["last10"] = last10
        p["h2h"] = averages(h2h_records)
        p["venue"] = averages(venue_records)
        p["rest_hours"] = rest
        p["pace_factor"] = round(pace_factor, 3)
        p["defense_factor"] = round(defense, 3)
        p["rebound_factor"] = round(reb_factor, 3)
        p["defense_data_available"] = defense_known
        p["pace_data_available"] = bool(own_pace and rival_pace)
        p["injury_rotation_factor"] = round(expected_scale, 3)

        if status == "out":
            p["projection"] = {f: 0 for f in FIELDS}
            p["confidence"] = "excluded"
            continue

        if p not in active or status == "doubtful":
            p["projection"] = None
            p["confidence"] = "insufficient_availability"
            continue

        mins = clamp(
            base_minutes * expected_scale * fatigue,
            0, 42
        )

        p["projection"] = {"minutes": mins}

        for field in ["points", "rebounds", "assists"]:

            r = weighted_rate(records, field)

            if len(venue_records) >= 4:
                r = .90 * r + .10 * rate(venue_records, field)

            if len(h2h_records) >= 2:
                r = .95 * r + .05 * rate(h2h_records, field)

            factor = pace_factor

            if field == "points":
                factor *= defense

            if field == "rebounds":
                factor *= reb_factor

            p["projection"][field] = max(0, r * mins * factor)

        p["confidence"] = (
            "low"
            if len(records) < 8
            or status in ["questionable", "day-to-day"]
            or not injury_known
            or not defense_known
            or not own_pace
            or not rival_pace
            else "moderate"
        )

    # Regulation minute budget; do not inflate partial rosters.
    total_minutes = sum(
        p["projection"]["minutes"]
        for p in projections if p["projection"] is not None
    )

    scale = min(1, 240 / total_minutes) if total_minutes else 1

    for p in projections:
        if p["projection"] is not None:
            p["projection"] = {
                f: round(v * scale, 1)
                for f, v in p["projection"].items()
            }

    return sorted(
        projections,
        key=lambda p: (
            (p["projection"] or {}).get("minutes", -1)
        ),
        reverse=True
    )

# Generate forecasts only before tipoff.
# Preserve first forecast and subsequent revisions.

new_count = 0

if not d.get("errors"):

    for g in games:

        if not valid_game(g) or complete(g):
            continue

        hours = (start(g) - NOW).total_seconds() / 3600

        if not 0 < hours <= 24:
            continue

        k = key(g)

        previous = forecasts.get(k, {})
        snapshots = previous.get("snapshots", [])

        if snapshots:
            last = dt.datetime.fromisoformat(snapshots[-1]["created"])
            if (NOW - last).total_seconds() < 1800:
                continue

        snapshot = {
            "created": NOW.isoformat(),
            "model": VERSION,
            "away": project_team(g, g[1]),
            "home": project_team(g, g[2])
        }

        if not snapshot["away"] or not snapshot["home"]:
            continue

        snapshots.append(snapshot)

        forecasts[k] = {
            "game": k,
            "start": g[6],
            "snapshots": snapshots
        }

        new_count += 1

# Audit last valid pregame forecast.
# DNP and missing records are not treated as played games.

audit = []

for g in games:

    if not complete(g):
        continue

    k = key(g)
    entry = forecasts.get(k, {})

    if not entry or k not in players:
        continue

    valid = [
        s for s in entry.get("snapshots", [])
        if dt.datetime.fromisoformat(s["created"]) < start(g)
    ]

    if not valid:
        continue

    snapshot = valid[-1]

    for side, team in [("away", g[1]), ("home", g[2])]:

        actual_players = players[k].get(team, {})

        for p in snapshot[side]:

            predicted = p.get("projection")
            actual = actual_players.get(p["id"])

            if predicted is None or not actual:
                continue

            if not actual.get("played"):
                continue

            errors = {
                f: round(predicted[f] - actual[f], 2)
                for f in FIELDS
            }

            audit.append({
                "game": k,
                "model": snapshot["model"],
                "created": snapshot["created"],
                "id": p["id"],
                "name": p["name"],
                "team": team,
                "predicted": predicted,
                "actual": {f: actual[f] for f in FIELDS},
                "errors": errors
            })

audit_summary = {}

for field in FIELDS:

    values = [a["errors"][field] for a in audit]

    audit_summary[field] = {
        "n": len(values),
        "mae": round(mean([abs(v) for v in values]), 2) if values else None,
        "bias": round(mean(values), 2) if values else None
    }

out = {
    "version": VERSION,
    "updated": NOW.isoformat(),
    "predictions": forecasts,
    "audit": audit,
    "audit_summary": audit_summary,
    "calibrated": False,
    "forecast_type": "conditional_on_playing",
    "confirmed_lineups": False
}

temp = OUTPUT.with_suffix(".tmp")

temp.write_text(
    json.dumps(out, ensure_ascii=False, allow_nan=False),
    encoding="utf-8"
)

temp.replace(OUTPUT)

print("PLAYER INTELLIGENCE", VERSION)
print("New forecast snapshots:", new_count)
print("Games with player forecasts:", len(forecasts))
print("Evaluated player forecasts:", len(audit))
print("Player audit:", audit_summary)
