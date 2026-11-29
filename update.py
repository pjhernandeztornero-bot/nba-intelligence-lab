
import json
import urllib.request
import datetime as dt
import pathlib
import statistics as st
import time
from zoneinfo import ZoneInfo

VERSION = "3.2"
TZ = ZoneInfo("Europe/Madrid")
now = dt.datetime.now(TZ)

p = pathlib.Path("data.json")
old = json.loads(p.read_text()) if p.exists() else {}

BASE = (
    "https://site.api.espn.com/apis/site/v2/"
    "sports/basketball/nba/"
)

NBA_TEAMS = {
    "Hawks", "Celtics", "Nets", "Hornets",
    "Bulls", "Cavaliers", "Mavericks", "Nuggets",
    "Pistons", "Warriors", "Rockets", "Pacers",
    "Clippers", "Lakers", "Grizzlies", "Heat",
    "Bucks", "Timberwolves", "Pelicans", "Knicks",
    "Thunder", "Magic", "76ers", "Suns",
    "Trail Blazers", "Kings", "Spurs", "Raptors",
    "Jazz", "Wizards"
}

games = {
    tuple(g[:3]): g
    for g in old.get("games", [])
    if g[1] in NBA_TEAMS and g[2] in NBA_TEAMS
}

predictions = old.get("predictions", {})
event_ids = old.get("event_ids", {})
boxscores = old.get("boxscores", {})

errors = []
advanced_errors = []

def request_json(url):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0"}
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

def fetch(day):
    return request_json(
        BASE + "scoreboard?dates=" +
        day.strftime("%Y%m%d")
    )["events"]

def mean(values, default=0):
    return st.mean(values) if values else default

def ratio(a, b):
    return round(a / b, 2) if b else None

def start_time(g):
    if len(g) > 6 and g[6]:
        return dt.datetime.fromisoformat(g[6])

    return dt.datetime.fromisoformat(
        g[0] + "T" +
        (g[5] if len(g) > 5 and g[5] else "00:00")
    ).replace(tzinfo=TZ)

# SCOREBOARD AND COMPETITIVE GAMES

first_advanced_run = not old.get("advanced_initialized")

days = 65 if first_advanced_run else 4

for offset in range(-days, 4):
    day = now.date() + dt.timedelta(days=offset)

    try:
        for e in fetch(day):
            c = e["competitions"][0]

            a = next(
                x for x in c["competitors"]
                if x["homeAway"] == "away"
            )

            h = next(
                x for x in c["competitors"]
                if x["homeAway"] == "home"
            )

            away = a["team"]["shortDisplayName"]
            home = h["team"]["shortDisplayName"]

            t = dt.datetime.fromisoformat(
                e["date"].replace("Z", "+00:00")
            ).astimezone(TZ)

            k = (str(t.date()), away, home)
            season_type = e.get("season", {}).get("type")

            if (
                away not in NBA_TEAMS
                or home not in NBA_TEAMS
                or season_type not in (2, 3)
            ):
                games.pop(k, None)
                continue

            done = c["status"]["type"]["completed"]

            g = [
                str(t.date()),
                away,
                home,
                int(a["score"]) if done else None,
                int(h["score"]) if done else None,
                t.strftime("%H:%M"),
                t.isoformat()
            ]

            games[k] = g
            event_ids["|".join(k)] = str(e["id"])

    except Exception as exc:
        errors.append(f"{day}: {exc}")

    time.sleep(0.15)

rows = sorted(games.values(), key=start_time)

finished = [
    g for g in rows
    if g[3] is not None and g[4] is not None
]

# ADVANCED BOXSCORE MODULE

def numeric(value):
    return float(str(value).replace(",", ""))

def split_stat(value):
    a, b = str(value).split("-")
    return numeric(a), numeric(b)

def get_stat(raw, *names):
    for name in names:
        if name in raw:
            return raw[name]

    raise ValueError(
        "Missing statistic: " + "/".join(names)
    )

def parse_team_box(team):
    raw = {
        x["name"]: x.get("displayValue")
        for x in team.get("statistics", [])
        if "name" in x
    }

    fgm, fga = split_stat(
        get_stat(raw, "fieldGoalsMade-fieldGoalsAttempted")
    )

    tpm, tpa = split_stat(
        get_stat(raw, "threePointFieldGoalsMade-threePointFieldGoalsAttempted")
    )

    ftm, fta = split_stat(
        get_stat(raw, "freeThrowsMade-freeThrowsAttempted")
    )

    oreb = numeric(
        get_stat(raw, "offensiveRebounds")
    )

    dreb = numeric(
        get_stat(raw, "defensiveRebounds")
    )

    tov = numeric(
        get_stat(raw, "totalTurnovers", "turnovers")
    )

    possessions = (
        fga + 0.44 * fta - oreb + tov
    )

    if possessions <= 0 or fga <= 0:
        raise ValueError("Invalid possessions or attempts")

    return {
        "fgm": fgm,
        "fga": fga,
        "tpm": tpm,
        "tpa": tpa,
        "ftm": ftm,
        "fta": fta,
        "oreb": oreb,
        "dreb": dreb,
        "tov": tov,
        "possessions": possessions
    }

def download_boxscore(g, event_id):
    payload = request_json(
        BASE + "summary?event=" + event_id
    )

    teams = payload.get(
        "boxscore", {}
    ).get("teams", [])

    if len(teams) != 2:
        raise ValueError("Incomplete team boxscore")

    parsed = {}

    for team in teams:
        name = team["team"]["shortDisplayName"]
        parsed[name] = parse_team_box(team)

    if g[1] not in parsed or g[2] not in parsed:
        raise ValueError("Team mismatch")

    a = parsed[g[1]]
    h = parsed[g[2]]

    possessions = (
        a["possessions"] + h["possessions"]
    ) / 2

    periods = payload.get(
        "header", {}
    ).get("competitions", [{}])[0].get(
        "status", {}
    ).get("period")

    minutes = (
        48 + max(0, int(periods) - 4) * 5
        if periods is not None else None
    )

    return {
        "event_id": event_id,
        "away": a,
        "home": h,
        "possessions": round(possessions, 3),
        "minutes": minutes,
        "checked": now.isoformat()
    }

# Download recent games first.
# Limit requests per execution.

MAX_NEW_BOXSCORES = 60
downloaded = 0
attempted = 0

for g in reversed(finished):
    k = "|".join(g[:3])

    if k in boxscores:
        continue

    event_id = event_ids.get(k)

    if not event_id:
        continue

    if attempted >= MAX_NEW_BOXSCORES:
        break

    attempted += 1

    try:
        boxscores[k] = download_boxscore(g, event_id)
        downloaded += 1

    except Exception as exc:
        advanced_errors.append(f"{k}: {exc}")

    time.sleep(0.20)

# TEAM STATISTICS

def team_history(team, before):
    return [
        g for g in finished
        if start_time(g) + dt.timedelta(hours=4) <= before
        and team in g[1:3]
    ]

def points(team, g):
    return (
        (g[3], g[4])
        if g[1] == team
        else (g[4], g[3])
    )

def margin(team, g):
    pf, pa = points(team, g)
    return pf - pa

def opponent(team, g):
    return g[2] if g[1] == team else g[1]

def opponent_strength(team, before):
    r = team_history(team, before)[-15:]

    return (
        mean([margin(team, g) for g in r])
        * len(r) / (len(r) + 5)
    )

def advanced_stats(team, history):
    sample = []

    for g in history:
        b = boxscores.get("|".join(g[:3]))

        if not b:
            continue

        side = "away" if g[1] == team else "home"
        other = "home" if side == "away" else "away"

        own = b[side]
        opp = b[other]

        pf, pa = points(team, g)

        sample.append({
            "own": own,
            "opp": opp,
            "pf": pf,
            "pa": pa,
            "poss": b["possessions"],
            "minutes": b.get("minutes")
        })

    if not sample:
        return {
            "n": 0,
            "expected_n": len(history),
            "ortg": None,
            "drtg": None,
            "net_rating": None,
            "pace": None,
            "efg": None,
            "ts": None,
            "oreb_pct": None,
            "tov_pct": None,
            "three_pct": None
        }

    poss = sum(x["poss"] for x in sample)
    pf = sum(x["pf"] for x in sample)
    pa = sum(x["pa"] for x in sample)

    fgm = sum(x["own"]["fgm"] for x in sample)
    fga = sum(x["own"]["fga"] for x in sample)
    tpm = sum(x["own"]["tpm"] for x in sample)
    tpa = sum(x["own"]["tpa"] for x in sample)
    fta = sum(x["own"]["fta"] for x in sample)

    oreb = sum(x["own"]["oreb"] for x in sample)
    opp_dreb = sum(x["opp"]["dreb"] for x in sample)
    tov = sum(x["own"]["tov"] for x in sample)

    pace_sample = [
        x for x in sample
        if x["minutes"] and x["minutes"] > 0
    ]

    pace = ratio(
        48 * sum(x["poss"] for x in pace_sample),
        sum(x["minutes"] for x in pace_sample)
    )

    return {
        "n": len(sample),
        "expected_n": len(history),
        "ortg": ratio(100 * pf, poss),
        "drtg": ratio(100 * pa, poss),
        "net_rating": ratio(100 * (pf - pa), poss),
        "pace": pace,
        "pace_n": len(pace_sample),
        "efg": ratio(100 * (fgm + 0.5 * tpm), fga),
        "ts": ratio(100 * pf, 2 * (fga + 0.44 * fta)),
        "oreb_pct": ratio(100 * oreb, oreb + opp_dreb),
        "tov_pct": ratio(100 * tov, fga + 0.44 * fta + tov),
        "three_pct": ratio(100 * tpm, tpa)
    }

def stats(team, before):
    history = team_history(team, before)
    r = history[-10:]

    margins = [margin(team, g) for g in r]

    home = [
        g for g in history if g[2] == team
    ][-10:]

    away = [
        g for g in history if g[1] == team
    ][-10:]

    pf = [points(team, g)[0] for g in r]
    pa = [points(team, g)[1] for g in r]

    adjusted = [
        margin(team, g) +
        opponent_strength(
            opponent(team, g), start_time(g)
        )
        for g in r
    ]

    rest = (
        (before - start_time(history[-1])).total_seconds() / 3600
        if history else None
    )

    return {
        "n": len(r),
        "wins": sum(m > 0 for m in margins),
        "last5": margins[-5:],
        "last10": margins,
        "mean": round(mean(margins), 2) if r else None,
        "adjusted_mean": round(mean(adjusted), 2),
        "adjusted_last5": round(mean(adjusted[-5:]), 2),
        "points_for": round(mean(pf), 2),
        "points_against": round(mean(pa), 2),
        "home_margin": round(mean([margin(team, g) for g in home]), 2),
        "away_margin": round(mean([margin(team, g) for g in away]), 2),
        "home_n": len(home),
        "away_n": len(away),
        "rest_hours": round(rest, 1) if rest is not None else None,
        "last_date": r[-1][0] if r else None,
        "advanced5": advanced_stats(team, history[-5:]),
        "advanced10": advanced_stats(team, history[-10:]),
        "advanced_season": advanced_stats(team, history)
    }

def strength(s):
    return (
        0.60 * s["adjusted_mean"]
        + 0.40 * s["adjusted_last5"]
    )

def fatigue(s):
    hours = s["rest_hours"]

    if hours is None:
        return 0
    if hours < 26:
        return -2
    if hours < 40:
        return -0.5

    return 0

def h2h(away, home, before):
    r = [
        g for g in finished
        if start_time(g) + dt.timedelta(hours=4) <= before
        and set(g[1:3]) == {away, home}
    ][-3:]

    return {
        "n": len(r),
        "home_wins": sum(margin(home, g) > 0 for g in r),
        "mean": round(mean([margin(home, g) for g in r]), 2)
    }

# INJURY MODULE

injury_url = BASE + "injuries"

injury_report = {
    "source": injury_url,
    "checked": now.isoformat(),
    "available": False,
    "teams": {},
    "error": None
}

try:
    payload = request_json(injury_url)
    groups = payload.get("injuries")

    if not isinstance(groups, list) or not groups:
        raise ValueError("Unexpected injury data format")

    for group in groups:
        team = group.get("displayName", "")

        if not team:
            continue

        players = []

        for item in group.get("injuries", []):
            athlete = item.get("athlete") or {}
            details = item.get("details") or {}

            players.append({
                "name": athlete.get("displayName", ""),
                "id": athlete.get("id"),
                "status": item.get("status", "Unknown"),
                "date": item.get("date"),
                "description": item.get("longComment", ""),
                "type": details.get("type"),
                "return_date": details.get("returnDate")
            })

        injury_report["teams"][team] = players

    if not injury_report["teams"]:
        raise ValueError("No injury records found")

    injury_report["available"] = True

except Exception as exc:
    injury_report["error"] = str(exc)

# PREDICTION ENGINE
# Existing predictions remain unchanged.

team_stats = {
    t: stats(t, now)
    for t in sorted(NBA_TEAMS)
}

for g in rows:
    k = "|".join(g[:3])
    start = start_time(g)

    if (
        g[3] is not None
        or start <= now
        or k in predictions
        or errors
        or len(g) < 7
    ):
        continue

    a = dict(team_stats[g[1]])
    h = dict(team_stats[g[2]])

    if min(a["n"], h["n"]) < 5:
        continue

    for s in (a, h):
        if s["rest_hours"] is not None:
            s["rest_hours"] += (
                start - now
            ).total_seconds() / 3600

    recent = 0.65 * (strength(h) - strength(a))

    venue = 0.15 * (
        (h["home_margin"] - h["mean"]) *
        h["home_n"] / (h["home_n"] + 5)
        -
        (a["away_margin"] - a["mean"]) *
        a["away_n"] / (a["away_n"] + 5)
    )

    rest = fatigue(h) - fatigue(a)
    direct = h2h(g[1], g[2], now)

    direct_effect = (
        0.08 * max(-15, min(15, direct["mean"]))
        * direct["n"] / 3
    )

    home_advantage = 2.0

    estimate = round(
        recent + venue + rest +
        direct_effect + home_advantage, 1
    )

    total = (
        a["points_for"] + a["points_against"]
        + h["points_for"] + h["points_against"]
    ) / 2

    home_score = round((total + estimate) / 2)
    away_score = round((total - estimate) / 2)

    if home_score == away_score:
        if estimate >= 0:
            home_score += 1
        else:
            away_score += 1

    predictions[k] = {
        "created": now.isoformat(),
        "winner": g[2] if estimate >= 0 else g[1],
        "home_margin": estimate,
        "away": a,
        "home": h,
        "model": "advanced-3.0",
        "projected_away": away_score,
        "projected_home": home_score,
        "projected_total": away_score + home_score,
        "h2h": direct,
        "factors": {
            "recent_form": round(recent, 2),
            "venue": round(venue, 2),
            "rest": round(rest, 2),
            "h2h": round(direct_effect, 2),
            "home_advantage": home_advantage
        },
        "injuries_verified": False,
        "advanced_used_in_prediction": False,
        "probability": None
    }

# HISTORICAL AUDIT

scored = []

for g in finished:
    k = "|".join(g[:3])
    r = predictions.get(k)

    if not r or len(g) < 7:
        continue

    try:
        created = dt.datetime.fromisoformat(r["created"])

        if created >= start_time(g):
            continue

    except (ValueError, KeyError, TypeError):
        continue

    actual = g[4] - g[3]

    scored.append({
        "game": k,
        "model": r.get("model", "baseline-2.0"),
        "hit": r["winner"] == (
            g[2] if actual > 0 else g[1]
        ),
        "error": abs(r["home_margin"] - actual),
        "predicted_margin": r["home_margin"],
        "actual_margin": actual
    })

audit_versions = {}

for version in sorted({r["model"] for r in scored}):
    sample = [
        r for r in scored if r["model"] == version
    ]

    audit_versions[version] = {
        "games": len(sample),
        "hits": sum(r["hit"] for r in sample),
        "accuracy": round(
            100 * mean([int(r["hit"]) for r in sample]), 2
        ),
        "mae": round(
            mean([r["error"] for r in sample]), 2
        )
    }

# DATA QUALITY

covered_games = sum(
    "|".join(g[:3]) in boxscores
    for g in finished
)

advanced_quality = {
    "source": "ESPN game summary",
    "checked": now.isoformat(),
    "finished_games": len(finished),
    "covered_games": covered_games,
    "new_boxscores": downloaded,
    "attempted": attempted,
    "coverage_pct": ratio(
        100 * covered_games, len(finished)
    ),
    "errors": advanced_errors,
    "estimated_possessions": True,
    "used_in_prediction": False
}

# SAVE DATABASE

out = {
    "date": str(now.date()),
    "updated": now.isoformat(),
    "games": rows,
    "predictions": predictions,
    "audit": scored,
    "audit_versions": audit_versions,
    "errors": errors,
    "model_version": VERSION if not errors else old.get("model_version"),
    "injuries": injury_report,
    "injury_module_version": "3.1",
    "advanced_initialized": not errors,
    "advanced_module_version": "3.2",
    "advanced_quality": advanced_quality,
    "event_ids": event_ids,
    "boxscores": boxscores,
    "teams": team_stats
}

tmp = p.with_suffix(".tmp")
tmp.write_text(json.dumps(out, ensure_ascii=False))
tmp.replace(p)

print("NBA Intelligence Lab", VERSION)
print("Games:", len(rows))
print("NBA teams:", len(team_stats))
print("Predictions:", len(predictions))
print("Evaluated predictions:", len(scored))
print("Injury data available:", injury_report["available"])
print("Teams with injury records:", len(injury_report["teams"]))
print("Injury error:", injury_report["error"])
print("New boxscores:", downloaded)
print("Boxscore attempts:", attempted)
print("Total covered games:", covered_games)
print("Advanced coverage:", advanced_quality["coverage_pct"])
print("Advanced errors:", advanced_errors[:5])
print("Total advanced errors:", len(advanced_errors))
print("Scoreboard errors:", errors)
