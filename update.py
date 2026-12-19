
import json
import urllib.request
import datetime as dt
import pathlib
import statistics as st
import time
import unicodedata
import re
from zoneinfo import ZoneInfo

VERSION = "3.3.2"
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
player_boxscores = old.get("player_boxscores", {})

errors = []
advanced_errors = []
player_errors = []


def request_json(url):
    req = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0"}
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


def normalize_name(value):
    value = unicodedata.normalize(
        "NFKD", str(value or "")
    )

    value = "".join(
        c for c in value
        if not unicodedata.combining(c)
    )

    return re.sub(
        r"[^a-z0-9]", "", value.lower()
    )


def normalize_team(value):
    value = normalize_name(value)

    for team in sorted(
        NBA_TEAMS, key=len, reverse=True
    ):
        if value.endswith(normalize_name(team)):
            return team

    return None


# SCOREBOARD

days = 65 if not old.get("advanced_initialized") else 4

for offset in range(-days, 8):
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

            games[k] = [
                str(t.date()),
                away,
                home,
                int(a["score"]) if done else None,
                int(h["score"]) if done else None,
                t.strftime("%H:%M"),
                t.isoformat()
            ]

            event_ids["|".join(k)] = str(e["id"])

    except Exception as exc:
        errors.append(f"{day}: {exc}")

    time.sleep(0.15)

rows = sorted(games.values(), key=start_time)

finished = [
    g for g in rows
    if g[3] is not None and g[4] is not None
]


# ADVANCED TEAM BOXSCORES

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
        get_stat(
            raw,
            "threePointFieldGoalsMade-threePointFieldGoalsAttempted"
        )
    )

    ftm, fta = split_stat(
        get_stat(raw, "freeThrowsMade-freeThrowsAttempted")
    )

    oreb = numeric(get_stat(raw, "offensiveRebounds"))
    dreb = numeric(get_stat(raw, "defensiveRebounds"))

    tov = numeric(
        get_stat(raw, "totalTurnovers", "turnovers")
    )

    possessions = fga + 0.44 * fta - oreb + tov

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


def parse_team_summary(g, event_id, payload):
    teams = payload.get("boxscore", {}).get("teams", [])

    if len(teams) != 2:
        raise ValueError("Incomplete team boxscore")

    parsed = {
        team["team"]["shortDisplayName"]: parse_team_box(team)
        for team in teams
    }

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


# PLAYER INTELLIGENCE 3.3.2

def parse_minutes(value):
    value = str(value).strip()

    if value in ("--", "-", ""):
        return 0.0

    if ":" in value:
        m, s = value.split(":")
        return float(m) + float(s) / 60

    return numeric(value)


def parse_player_summary(g, payload):
    groups = payload.get(
        "boxscore", {}
    ).get("players", [])

    result = {}

    required = {
        "MIN", "PTS", "REB", "AST",
        "STL", "BLK", "TO", "FG", "3PT", "FT"
    }

    for group in groups:
        team = group.get(
            "team", {}
        ).get("shortDisplayName")

        if team not in g[1:3]:
            continue

        players = result.setdefault(team, {})

        for block in group.get("statistics", []):

            labels = [
                str(x).strip().upper()
                for x in block.get("labels", [])
            ]

            if not required.issubset(set(labels)):
                continue

            for item in block.get("athletes", []):

                athlete = item.get("athlete") or {}
                pid = str(athlete.get("id") or "")
                name = (
                    athlete.get("displayName")
                    or athlete.get("fullName")
                    or ""
                )

                if not pid:
                    continue

                values = item.get("stats") or []

                if item.get("didNotPlay") is True:

                    if not players.get(
                        pid, {}
                    ).get("played"):

                        players[pid] = {
                            "id": pid,
                            "name": name,
                            "played": False,
                            "reason": item.get("reason")
                        }

                    continue

                if len(values) != len(labels):

                    raise ValueError(
                        f"{team} / {name}: "
                        f"Expected {len(labels)} stats, "
                        f"received {len(values)}; "
                        f"active={item.get('active')}; "
                        f"didNotPlay={item.get('didNotPlay')}; "
                        f"values={values}"
                    )

                raw = dict(zip(labels, values))

                try:
                    minutes = parse_minutes(raw["MIN"])

                    fgm, fga = split_stat(raw["FG"])
                    tpm, tpa = split_stat(raw["3PT"])
                    ftm, fta = split_stat(raw["FT"])

                    pts = numeric(raw["PTS"])
                    reb = numeric(raw["REB"])
                    ast = numeric(raw["AST"])
                    steals = numeric(raw["STL"])
                    blocks = numeric(raw["BLK"])
                    turnovers = numeric(raw["TO"])

                except Exception as exc:

                    raise ValueError(
                        f"{team} / {name}: "
                        f"Invalid statistics: {raw}; "
                        f"error={exc}"
                    )

                if minutes < 0:
                    raise ValueError(
                        f"Negative minutes: {name}"
                    )

                calculated_points = (
                    2 * fgm + tpm + ftm
                )

                if calculated_points != pts:
                    raise ValueError(
                        f"{team} / {name}: "
                        f"Scoring mismatch; "
                        f"PTS={pts}; "
                        f"calculated={calculated_points}"
                    )

                missing_minutes = (
                    str(raw["MIN"]).strip()
                    in ("--", "-", "")
                )

                nonzero_stats = any(
                    x != 0 for x in (
                        pts, reb, ast, steals,
                        blocks, turnovers,
                        fgm, fga, tpm, tpa, ftm, fta
                    )
                )

                if missing_minutes and nonzero_stats:
                    raise ValueError(
                        f"{team} / {name}: "
                        "Missing minutes with active statistics"
                    )

                participated = (
                    minutes > 0 or nonzero_stats
                )

                if not participated:

                    if not players.get(
                        pid, {}
                    ).get("played"):

                        players[pid] = {
                            "id": pid,
                            "name": name,
                            "played": False,
                            "reason": "No participation recorded"
                        }

                    continue

                record = {
                    "id": pid,
                    "name": name,
                    "played": True,
                    "starter": bool(item.get("starter")),
                    "minutes": round(minutes, 2),
                    "points": pts,
                    "rebounds": reb,
                    "assists": ast,
                    "steals": steals,
                    "blocks": blocks,
                    "turnovers": turnovers,
                    "fgm": fgm,
                    "fga": fga,
                    "tpm": tpm,
                    "tpa": tpa,
                    "ftm": ftm,
                    "fta": fta
                }

                previous = players.get(pid)

                if previous and previous.get("played"):

                    if previous != record:
                        raise ValueError(
                            f"Conflicting duplicate player: "
                            f"{team} / {name}"
                        )

                players[pid] = record

    if set(result) != set(g[1:3]):
        raise ValueError(
            f"Incomplete player boxscore: "
            f"found={list(result)}; "
            f"expected={g[1:3]}"
        )

    for team, players in result.items():

        active = [
            x for x in players.values()
            if x["played"]
        ]

        if len(active) < 5:
            raise ValueError(
                f"Insufficient active players: {team}; "
                f"played={len(active)}; "
                f"roster={len(players)}"
            )

        expected_points = (
            g[3] if team == g[1] else g[4]
        )

        actual_points = sum(
            x["points"] for x in active
        )

        if actual_points != expected_points:

            breakdown = ", ".join(
                f"{x['name']}={x['points']}"
                for x in active
            )

            raise ValueError(
                f"Player points mismatch: {team}; "
                f"expected={expected_points}; "
                f"parsed={actual_points}; "
                f"players={len(active)}; "
                f"breakdown={breakdown}"
            )

    return result


# SHARED DOWNLOAD MODULE

MAX_NEW_BOXSCORES = 60

downloaded = 0
attempted = 0
players_downloaded = 0
players_attempted = 0

for g in reversed(finished):
    k = "|".join(g[:3])

    need_team = k not in boxscores
    need_players = k not in player_boxscores

    if not need_team and not need_players:
        continue

    event_id = event_ids.get(k)

    if not event_id:
        continue

    if attempted >= MAX_NEW_BOXSCORES:
        break

    attempted += 1

    if need_players:
        players_attempted += 1

    try:
        payload = request_json(
            BASE + "summary?event=" + event_id
        )

    except Exception as exc:
        if need_team:
            advanced_errors.append(f"{k}: {exc}")

        if need_players:
            player_errors.append(f"{k}: {exc}")

        continue

    if need_team:
        try:
            boxscores[k] = parse_team_summary(
                g, event_id, payload
            )
            downloaded += 1

        except Exception as exc:
            advanced_errors.append(f"{k}: {exc}")

    if need_players:
        try:
            player_boxscores[k] = parse_player_summary(
                g, payload
            )
            players_downloaded += 1

        except Exception as exc:
            player_errors.append(f"{k}: {exc}")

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

        pf, pa = points(team, g)

        sample.append({
            "own": b[side],
            "opp": b[other],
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

    return {
        "n": len(sample),
        "expected_n": len(history),
        "ortg": ratio(100 * pf, poss),
        "drtg": ratio(100 * pa, poss),
        "net_rating": ratio(100 * (pf - pa), poss),
        "pace": ratio(
            48 * sum(x["poss"] for x in pace_sample),
            sum(x["minutes"] for x in pace_sample)
        ),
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


# INDIVIDUAL PLAYER PROFILES

def player_averages(records):
    if not records:
        return {"n": 0}

    result = {"n": len(records)}

    for field in (
        "minutes", "points", "rebounds",
        "assists", "steals", "blocks", "turnovers"
    ):
        result[field] = round(
            mean([r[field] for r in records]), 2
        )

    fgm = sum(r["fgm"] for r in records)
    fga = sum(r["fga"] for r in records)
    tpm = sum(r["tpm"] for r in records)
    tpa = sum(r["tpa"] for r in records)
    ftm = sum(r["ftm"] for r in records)
    fta = sum(r["fta"] for r in records)
    pts = sum(r["points"] for r in records)

    result.update({
        "starts": sum(r["starter"] for r in records),
        "fg_pct": ratio(100 * fgm, fga),
        "three_pct": ratio(100 * tpm, tpa),
        "ft_pct": ratio(100 * ftm, fta),
        "efg": ratio(100 * (fgm + 0.5 * tpm), fga),
        "ts": ratio(100 * pts, 2 * (fga + 0.44 * fta))
    })

    return result


def classify_player(s):
    if s.get("n", 0) < 5:
        return "Insufficient sample"

    minutes = s["minutes"]
    pts = s["points"]
    ast = s["assists"]
    reb = s["rebounds"]

    if minutes >= 30 and (
        pts >= 23 or ast >= 8 or reb >= 11
    ):
        return "Star profile"

    if minutes >= 27:
        return "Core rotation"

    if minutes >= 18:
        return "Rotation player"

    if minutes >= 10:
        return "Bench player"

    return "Limited rotation"


player_profiles = {}

for team in sorted(NBA_TEAMS):
    history = team_history(team, now)
    observed = []

    for g in history:
        b = player_boxscores.get("|".join(g[:3]), {})
        roster = b.get(team)

        if roster:
            observed.append((g, roster))

    ids = {
        pid
        for g, roster in observed
        for pid in roster
    }

    profiles = {}

    for pid in ids:
        played = []
        with_player = []
        without_player = []
        name = ""

        for g, roster in observed:
            record = roster.get(pid)

            if not record:
                continue

            name = record["name"]

            if record["played"]:
                played.append(record)
                with_player.append(margin(team, g))
            else:
                without_player.append(margin(team, g))

        recent5 = [
            roster[pid]
            for g, roster in observed
            if g in history[-5:]
            and pid in roster
            and roster[pid]["played"]
        ]

        recent10 = [
            roster[pid]
            for g, roster in observed
            if g in history[-10:]
            and pid in roster
            and roster[pid]["played"]
        ]

        season = player_averages(played)
        last5 = player_averages(recent5)
        last10 = player_averages(recent10)

        role = classify_player(season)

        last10_known = [
            roster[pid]
            for g, roster in observed
            if g in history[-10:] and pid in roster
        ]

        availability = ratio(
            len(recent10), len(last10_known)
        )

        difference = None

        if len(with_player) >= 5 and len(without_player) >= 5:
            difference = round(
                mean(with_player) - mean(without_player), 2
            )

        importance = None

        if season["n"] >= 5:
            importance = round(
                min(
                    100,
                    season["minutes"] * 1.3
                    + season["points"] * 1.2
                    + season["assists"] * 1.5
                    + season["rebounds"] * 0.7
                    + season["steals"] * 2
                    + season["blocks"] * 2
                ), 1
            )

        profiles[pid] = {
            "id": pid,
            "name": name,
            "team": team,
            "role": role,
            "importance_index": importance,
            "season": season,
            "last5": last5,
            "last10": last10,
            "team_games_covered": len(observed),
            "team_games_expected": len(history),
            "recent_availability": availability,
            "with_player": {
                "n": len(with_player),
                "mean_margin": (
                    round(mean(with_player), 2)
                    if with_player else None
                )
            },
            "without_player": {
                "n": len(without_player),
                "mean_margin": (
                    round(mean(without_player), 2)
                    if without_player else None
                )
            },
            "observed_margin_difference": difference,
            "causal_impact_verified": False
        }

    player_profiles[team] = profiles


# INJURY MATCHING 3.3.2

def athlete_id(athlete):
    pid = athlete.get("id")

    if pid:
        return str(pid)

    for field in ("uid", "$ref"):
        value = str(athlete.get(field) or "")

        match = re.search(
            r"(?:a:|athletes/)(\d+)", value
        )

        if match:
            return match.group(1)

    return ""


def athlete_name(athlete):
    return (
        athlete.get("displayName")
        or athlete.get("fullName")
        or " ".join(
            str(athlete.get(x) or "")
            for x in ("firstName", "lastName")
        ).strip()
    )


def match_injury_profile(team, athlete):
    profiles = player_profiles.get(team, {})

    pid = athlete_id(athlete)
    name = athlete_name(athlete)
    normalized = normalize_name(name)

    if pid and pid in profiles:
        profile = profiles[pid]

        if (
            normalized
            and normalize_name(profile.get("name"))
            and normalized != normalize_name(
                profile.get("name")
            )
        ):
            return None, "id_name_conflict"

        return profile, "espn_id"

    if not normalized:
        return None, "missing_identity"

    candidates = [
        profile
        for profile in profiles.values()
        if normalize_name(
            profile.get("name")
        ) == normalized
    ]

    if len(candidates) == 1:
        candidate = candidates[0]

        if pid and str(candidate["id"]) != pid:
            return None, "conflicting_id"

        return candidate, "team_and_name"

    if len(candidates) > 1:
        return None, "ambiguous_name"

    return None, "unmatched"


# INJURY MODULE

injury_url = BASE + "injuries"

injury_report = {
    "source": injury_url,
    "checked": now.isoformat(),
    "available": False,
    "teams": {},
    "error": None
}

injury_match_methods = {}
unmatched_injury_examples = []

try:
    payload = request_json(injury_url)
    groups = payload.get("injuries")

    if not isinstance(groups, list) or not groups:
        raise ValueError("Unexpected injury data format")

    for group in groups:
        team_object = group.get("team") or {}

        if not isinstance(team_object, dict):
            team_object = {}

        team = (
            group.get("displayName")
            or team_object.get("displayName")
            or team_object.get("shortDisplayName")
            or ""
        )

        if not team:
            continue

        short_team = normalize_team(
            team_object.get("shortDisplayName")
            or team
        )

        players = []

        for item in group.get("injuries", []):
            athlete = item.get("athlete") or {}
            details = item.get("details") or {}

            pid = athlete_id(athlete)
            name = athlete_name(athlete)

            profile, match_method = match_injury_profile(
                short_team, athlete
            )

            injury_match_methods[match_method] = (
                injury_match_methods.get(match_method, 0) + 1
            )

            if profile is None:
                if len(unmatched_injury_examples) < 10:
                    unmatched_injury_examples.append({
                        "team": team,
                        "normalized_team": short_team,
                        "name": name,
                        "id": pid,
                        "method": match_method,
                        "available_athlete_fields": sorted(
                            athlete.keys()
                        )
                    })

            players.append({
                "name": name,
                "id": pid or None,
                "status": item.get("status", "Unknown"),
                "date": item.get("date"),
                "description": item.get("longComment", ""),
                "type": details.get("type"),
                "return_date": details.get("returnDate"),
                "profile_matched": profile is not None,
                "match_method": match_method,
                "matched_profile_id": (
                    profile["id"] if profile else None
                ),
                "role": profile["role"] if profile else None,
                "importance_index": (
                    profile["importance_index"]
                    if profile else None
                ),
                "recent_availability": (
                    profile["recent_availability"]
                    if profile else None
                ),
                "observed_margin_difference": (
                    profile["observed_margin_difference"]
                    if profile else None
                ),
                "impact_used_in_prediction": False
            })

        injury_report["teams"][team] = players

    if not injury_report["teams"]:
        raise ValueError("No injury records found")

    injury_report["available"] = True

except Exception as exc:
    injury_report["error"] = str(exc)


# PREDICTION ENGINE
# Original forecasts remain unchanged.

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
        "players_used_in_prediction": False,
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

covered_player_games = sum(
    "|".join(g[:3]) in player_boxscores
    for g in finished
)

unique_players = {
    pid
    for profiles in player_profiles.values()
    for pid in profiles
}

injury_records = [
    player
    for players in injury_report["teams"].values()
    for player in players
]

matched_injuries = sum(
    x["profile_matched"] for x in injury_records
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

player_quality = {
    "source": "ESPN game summary",
    "checked": now.isoformat(),
    "finished_games": len(finished),
    "covered_games": covered_player_games,
    "new_boxscores": players_downloaded,
    "attempted": players_attempted,
    "coverage_pct": ratio(
        100 * covered_player_games, len(finished)
    ),
    "unique_players": len(unique_players),
    "injury_records": len(injury_records),
    "matched_injuries": matched_injuries,
    "injury_match_pct": ratio(
        100 * matched_injuries, len(injury_records)
    ),
    "injury_match_methods": injury_match_methods,
    "unmatched_injury_examples": unmatched_injury_examples,
    "errors": player_errors,
    "experimental_importance_index": True,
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
    "injury_module_version": "3.3.2",
    "advanced_initialized": not errors,
    "advanced_module_version": "3.2",
    "advanced_quality": advanced_quality,
    "player_module_version": VERSION,
    "player_quality": player_quality,
    "player_profiles": player_profiles,
    "player_boxscores": player_boxscores,
    "event_ids": event_ids,
    "boxscores": boxscores,
    "teams": team_stats
}

# Preserve independent experimental research forecasts across ESPN refreshes.
# Their own module updates these fields; the base updater must not erase them.
for name in ("experimental_predictions", "experimental_audit", "experimental_audit_versions", "experimental_quality"):
    if name in old:
        out[name] = old[name]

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

print("----- PLAYER INTELLIGENCE 3.3.2 -----")
print("New player boxscores:", players_downloaded)
print("Player boxscore attempts:", players_attempted)
print("Player covered games:", covered_player_games)
print("Player coverage:", player_quality["coverage_pct"])
print("Unique players:", len(unique_players))
print("Matched injury profiles:", matched_injuries)
print("Total injury records:", len(injury_records))
print("Injury match percentage:", player_quality["injury_match_pct"])
print("Player errors:", player_errors[:5])
print("Total player errors:", len(player_errors))

print("----- INJURY MATCH DIAGNOSTICS -----")
print("Match methods:", injury_match_methods)

for example in unmatched_injury_examples:
    print("Unmatched injury:", example)

print("Scoreboard errors:", errors)
