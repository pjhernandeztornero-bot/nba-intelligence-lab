
import json
import math
import statistics
from pathlib import Path
from datetime import datetime, timezone

VERSION = "probability-3.6.1"
OUTPUT = Path("threshold_probabilities.json")

FIELDS = ("points", "rebounds", "assists", "pra")

THRESHOLDS = {
    "points": list(range(1, 81)),
    "rebounds": list(range(1, 31)),
    "assists": list(range(1, 26)),
    "pra": list(range(1, 111))
}

MIN_SAMPLE = 10
MAX_SAMPLE = 30


def read_json(path):
    return json.loads(
        Path(path).read_text(encoding="utf-8")
    )


def parse_date(value):
    try:
        dt = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )
        return dt if dt.tzinfo else None
    except (ValueError, TypeError, AttributeError):
        return None


def valid_number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def valid_player(player):
    return (
        player.get("played")
        and valid_number(player.get("minutes"))
        and player["minutes"] > 0
        and all(
            valid_number(player.get(field))
            for field in ("points", "rebounds", "assists")
        )
    )


def metric_value(player, field):
    if field == "pra":
        return sum(
            player[f]
            for f in ("points", "rebounds", "assists")
        )
    return player[field]


def build_history(data, games):
    history = {}

    for game_key, teams in data.get(
        "player_boxscores", {}
    ).items():

        game = games.get(game_key)

        if not game or len(game) < 7:
            continue

        if game[3] is None or game[4] is None:
            continue

        start = parse_date(game[6])

        if start is None:
            continue

        for team, players in teams.items():
            for pid, player in players.items():

                if not valid_player(player):
                    continue

                history.setdefault(str(pid), []).append({
                    "start": start,
                    "game": game_key,
                    "team": team,
                    "stats": player
                })

    return history


def confidence_level(sample, status):
    if status in (
        "day-to-day",
        "questionable",
        "doubtful"
    ):
        return "low"

    if sample < 15:
        return "low"

    if status == "unknown":
        return "low"

    return "moderate"


def calculate_distribution(sample, projection, field):

    values = [
        metric_value(item["stats"], field)
        for item in sample
    ]

    mean = statistics.mean(values)
    sd = statistics.stdev(values)

    draws = sorted(
        max(0, math.floor(projection + v - mean + 0.5))
        for v in values
    )

    n = len(draws)
    probabilities = {}

    for threshold in THRESHOLDS[field]:

        successes = sum(
            value >= threshold
            for value in draws
        )

        # Laplace smoothing:
        # avoids probabilities of exactly 0 or 1.
        probability = (successes + 1) / (n + 2)

        probabilities[str(threshold)] = round(
            probability, 6
        )

    low_index = math.floor(0.10 * (n - 1))
    high_index = math.ceil(0.90 * (n - 1))

    return {
        "projection": round(projection, 2),
        "historical_mean": round(mean, 2),
        "historical_sd": round(sd, 2),
        "sample": n,
        "interval_80": [
            draws[low_index],
            draws[high_index]
        ],
        "distribution": draws,
        "probabilities_at_least": probabilities
    }


def create_player_forecast(
    player, history, cutoff, game_key
):

    pid = str(player["id"])
    status = player.get("status", "unknown")
    projection = player.get("projection")

    if status in ("out", "doubtful"):
        return None

    if player.get("confidence") in (
        "excluded",
        "insufficient_availability"
    ):
        return None

    if not projection:
        return None

    if not all(
        valid_number(projection.get(field))
        for field in ("points", "rebounds", "assists")
    ):
        return None

    sample = [
        item
        for item in history.get(pid, [])
        if item["game"] != game_key
        and (
            cutoff - item["start"]
        ).total_seconds() >= 21600
    ]

    sample.sort(key=lambda item: item["start"])
    sample = sample[-MAX_SAMPLE:]

    row = {
        "id": pid,
        "name": player["name"],
        "team": player.get("team"),
        "status": status,
        "sample": len(sample),
        "confidence": confidence_level(
            len(sample), status
        ),
        "conditional_on_playing": True,
        "metrics": {}
    }

    if len(sample) < MIN_SAMPLE:
        row["reason"] = "insufficient_history"
        return row

    for field in FIELDS:

        center = metric_value(projection, field)

        row["metrics"][field] = calculate_distribution(
            sample,
            center,
            field
        )

    return row


def evaluate_forecasts(output, data, games):

    audit = []

    for game_key, entry in output["games"].items():

        game = games.get(game_key)

        if not game or len(game) < 7:
            continue

        if game[3] is None or game[4] is None:
            continue

        boxscore = data.get(
            "player_boxscores", {}
        ).get(game_key, {})

        if not boxscore:
            continue

        start = parse_date(entry["start"])

        if start is None:
            continue

        snapshots = [
            snap
            for snap in entry.get("snapshots", [])
            if parse_date(snap.get("created"))
            and parse_date(snap["created"]) < start
        ]

        if not snapshots:
            continue

        # Evaluate only the last pregame snapshot.
        snapshot = max(
            snapshots,
            key=lambda snap: parse_date(snap["created"])
        )

        for side in ("away", "home"):

            team = game[1] if side == "away" else game[2]
            actual_players = boxscore.get(team, {})

            for player in snapshot.get(side, []):

                actual = actual_players.get(player["id"])

                if not actual or not valid_player(actual):
                    continue

                for field, metric in player["metrics"].items():

                    actual_value = metric_value(
                        actual, field
                    )

                    scores = []
                    interval = metric["interval_80"]

                    for threshold, probability in metric[
                        "probabilities_at_least"
                    ].items():

                        observed = int(
                            actual_value >= int(threshold)
                        )

                        scores.append(
                            (probability - observed) ** 2
                        )

                    audit.append({
                        "game": game_key,
                        "created": snapshot["created"],
                        "id": player["id"],
                        "name": player["name"],
                        "field": field,
                        "prediction": metric["projection"],
                        "actual": actual_value,
                        "absolute_error": round(
                            abs(
                                metric["projection"]
                                - actual_value
                            ), 4
                        ),
                        "brier_score": round(
                            statistics.mean(scores), 6
                        ),
                        "interval_hit": (
                            interval[0]
                            <= actual_value
                            <= interval[1]
                        )
                    })

    return audit


def summarize_audit(audit):

    summary = {}

    for field in FIELDS:

        rows = [
            row for row in audit
            if row["field"] == field
        ]

        if not rows:
            summary[field] = {
                "n": 0,
                "mae": None,
                "brier_score": None,
                "interval_coverage": None
            }
            continue

        summary[field] = {
            "n": len(rows),
            "mae": round(
                statistics.mean(
                    row["absolute_error"]
                    for row in rows
                ), 4
            ),
            "brier_score": round(
                statistics.mean(
                    row["brier_score"]
                    for row in rows
                ), 6
            ),
            "interval_coverage": round(
                statistics.mean(
                    row["interval_hit"]
                    for row in rows
                ), 4
            )
        }

    return summary


def run():

    now = datetime.now(timezone.utc)

    data = read_json("data.json")
    forecasts = read_json("player_predictions.json")

    games = {
        "|".join(game[:3]): game
        for game in data.get("games", [])
    }

    history = build_history(data, games)

    if OUTPUT.exists():
        output = read_json(OUTPUT)
    else:
        output = {"games": {}}

    output["version"] = VERSION
    output["updated"] = now.isoformat()
    output["calibrated"] = False
    output["experimental"] = True
    output["conditional_on_playing"] = True
    output["minimum_sample"] = MIN_SAMPLE

    new_snapshots = 0

    for game_key, entry in forecasts.get(
        "predictions", {}
    ).items():

        start = parse_date(entry.get("start"))

        if start is None or now >= start:
            continue

        game = games.get(game_key)

        if not game or len(game) < 7:
            continue

        if game[3] is not None or game[4] is not None:
            continue

        snapshots = [
            snap
            for snap in entry.get("snapshots", [])
            if parse_date(snap.get("created"))
            and parse_date(snap["created"]) <= now
            and parse_date(snap["created"]) < start
        ]

        if not snapshots:
            continue

        source = max(
            snapshots,
            key=lambda snap: parse_date(snap["created"])
        )

        target = output["games"].setdefault(
            game_key,
            {
                "start": entry["start"],
                "snapshots": []
            }
        )

        if any(
            snap.get("source_created") == source["created"]
            for snap in target["snapshots"]
        ):
            continue

        cutoff = parse_date(source["created"])

        snapshot = {
            "created": now.isoformat(),
            "source_created": source["created"],
            "model": VERSION,
            "away": [],
            "home": []
        }

        for side in ("away", "home"):

            for player in source.get(side, []):

                row = create_player_forecast(
                    player,
                    history,
                    cutoff,
                    game_key
                )

                if row is not None:
                    snapshot[side].append(row)

        target["snapshots"].append(snapshot)
        new_snapshots += 1

    output["audit"] = evaluate_forecasts(
        output, data, games
    )

    output["audit_summary"] = summarize_audit(
        output["audit"]
    )

    total_players = 0
    sufficient_players = 0
    total_probabilities = 0

    for entry in output["games"].values():

        if not entry["snapshots"]:
            continue

        snapshot = entry["snapshots"][-1]

        for side in ("away", "home"):

            for player in snapshot.get(side, []):

                total_players += 1

                if player["metrics"]:
                    sufficient_players += 1

                for metric in player["metrics"].values():

                    total_probabilities += len(
                        metric["probabilities_at_least"]
                    )

    output["quality"] = {
        "games": len(output["games"]),
        "players": total_players,
        "sufficient_history": sufficient_players,
        "insufficient_history": (
            total_players - sufficient_players
        ),
        "probabilities": total_probabilities,
        "evaluated_metrics": len(output["audit"])
    }

    temporary = OUTPUT.with_suffix(".tmp")

    temporary.write_text(
        json.dumps(
            output,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":")
        ),
        encoding="utf-8"
    )

    temporary.replace(OUTPUT)

    print("=" * 50)
    print("NBA INTELLIGENCE LAB")
    print("PROBABILITY ENGINE", VERSION)
    print("=" * 50)
    print("New snapshots:", new_snapshots)
    print("Games:", len(output["games"]))
    print("Players:", total_players)
    print("Sufficient history:", sufficient_players)
    print("Threshold probabilities:", total_probabilities)
    print("Evaluated metrics:", len(output["audit"]))
    print("Audit:", output["audit_summary"])
    print("Calibrated:", False)
    print("Saved:", OUTPUT)


if __name__ == "__main__":
    run()
