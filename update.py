
import json
import urllib.request
import datetime as dt
import pathlib
import statistics as st
import time
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Madrid")
now = dt.datetime.now(TZ)
p = pathlib.Path("data.json")
old = json.loads(p.read_text()) if p.exists() else {}

games = {tuple(g[:3]): g for g in old.get("games", [])}
predictions = old.get("predictions", {})
errors = []
VERSION = "3.1"

BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/"

def request_json(url):
    req = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0"}
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

def fetch(day):
    return request_json(
        BASE + "scoreboard?dates=" + day.strftime("%Y%m%d")
    )["events"]

def mean(values, default=0):
    return st.mean(values) if values else default

def start_time(g):
    if len(g) > 6 and g[6]:
        return dt.datetime.fromisoformat(g[6])
    return dt.datetime.fromisoformat(
        g[0] + "T" + (g[5] if len(g) > 5 and g[5] else "00:00")
    ).replace(tzinfo=TZ)

days = 60 if not old.get("model_version") else 4

for offset in range(-days, 4):
    day = now.date() + dt.timedelta(days=offset)
    try:
        for e in fetch(day):
            c = e["competitions"][0]
            a = next(x for x in c["competitors"]
                     if x["homeAway"] == "away")
            h = next(x for x in c["competitors"]
                     if x["homeAway"] == "home")

            t = dt.datetime.fromisoformat(
                e["date"].replace("Z", "+00:00")
            ).astimezone(TZ)

            done = c["status"]["type"]["completed"]

            g = [
                str(t.date()),
                a["team"]["shortDisplayName"],
                h["team"]["shortDisplayName"],
                int(a["score"]) if done else None,
                int(h["score"]) if done else None,
                t.strftime("%H:%M"),
                t.isoformat()
            ]

            games[tuple(g[:3])] = g

    except Exception as exc:
        errors.append(f"{day}: {exc}")

    time.sleep(0.15)

rows = sorted(games.values(), key=start_time)

finished = [
    g for g in rows
    if g[3] is not None and g[4] is not None
]

def team_history(team, before):
    return [
        g for g in finished
        if start_time(g) + dt.timedelta(hours=4) <= before
        and team in g[1:3]
    ]

def points(team, g):
    return (g[3], g[4]) if g[1] == team else (g[4], g[3])

def margin(team, g):
    pf, pa = points(team, g)
    return pf - pa

def opponent(team, g):
    return g[2] if g[1] == team else g[1]

def opponent_strength(team, before):
    r = team_history(team, before)[-15:]
    return mean([margin(team, g) for g in r]) * len(r) / (len(r) + 5)

def stats(team, before):
    history = team_history(team, before)
    r = history[-10:]
    margins = [margin(team, g) for g in r]

    home = [g for g in history if g[2] == team][-10:]
    away = [g for g in history if g[1] == team][-10:]

    pf = [points(team, g)[0] for g in r]
    pa = [points(team, g)[1] for g in r]

    adjusted = [
        margin(team, g) +
        opponent_strength(opponent(team, g), start_time(g))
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
        "last_date": r[-1][0] if r else None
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

# PLAYER AVAILABILITY MODULE 3.1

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

    if not isinstance(groups, list):
        raise ValueError("Unexpected injury data format")

    if not groups:
        raise ValueError("Empty injury report")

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
        raise ValueError("No team injury records found")

    injury_report["available"] = True

except Exception as exc:
    injury_report["error"] = str(exc)

# PREDICTION ENGINE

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

    a = stats(g[1], now)
    h = stats(g[2], now)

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
        recent + venue + rest
        + direct_effect + home_advantage, 1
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
    sample = [r for r in scored if r["model"] == version]

    audit_versions[version] = {
        "games": len(sample),
        "hits": sum(r["hit"] for r in sample),
        "accuracy": round(
            100 * mean([int(r["hit"]) for r in sample]), 2
        ),
        "mae": round(mean([r["error"] for r in sample]), 2)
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
    "teams": {
        t: stats(t, now)
        for t in sorted({
            t for g in rows for t in g[1:3]
        })
    }
}

tmp = p.with_suffix(".tmp")
tmp.write_text(json.dumps(out, ensure_ascii=False))
tmp.replace(p)

print("NBA Intelligence Lab", VERSION)
print("Games:", len(rows))
print("Predictions:", len(predictions))
print("Evaluated predictions:", len(scored))
print("Injury data available:", injury_report["available"])
print("Teams with injury records:", len(injury_report["teams"]))
print("Injury error:", injury_report["error"])
print("Scoreboard errors:", errors)
