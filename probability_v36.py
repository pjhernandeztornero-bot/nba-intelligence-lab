import json, math, statistics
from datetime import datetime, timezone
from pathlib import Path

VERSION = 'probability-3.6.0'
FIELDS = ('points', 'rebounds', 'assists')

def timestamp(value):
    try:
        t = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return t if t.tzinfo else None
    except (ValueError, TypeError, AttributeError):
        return None

def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x >= 0

def read(name):
    return json.loads(Path(name).read_text(encoding='utf-8'))

def run():
    data = read('data.json')
    forecasts = read('player_predictions.json')
    games = {'|'.join(g[:3]): g for g in data['games']}
    history = {}
    for key, teams in data.get('player_boxscores', {}).items():
        g = games.get(key)
        if not g or g[3] is None or g[4] is None or len(g) < 7:
            continue
        start = timestamp(g[6])
        if not start:
            continue
        for team, players in teams.items():
            for pid, p in players.items():
                if p.get('played') and number(p.get('minutes')) and p['minutes'] > 0 and all(number(p.get(f)) for f in FIELDS):
                    history.setdefault(str(pid), []).append((start, p))
    output = {'version': VERSION, 'updated': datetime.now(timezone.utc).isoformat(), 'calibrated': False, 'games': {}}
    for key, entry in forecasts.get('predictions', {}).items():
        start = timestamp(entry.get('start'))
        if not start:
            continue
        snapshots = [s for s in entry.get('snapshots', []) if timestamp(s.get('created')) and timestamp(s['created']) < start]
        if not snapshots:
            continue
        snap = max(snapshots, key=lambda s: timestamp(s['created']))
        cutoff = timestamp(snap['created'])
        result = {'created': snap['created'], 'start': entry['start'], 'away': [], 'home': []}
        for side in ('away', 'home'):
            for p in snap.get(side, []):
                row = {'id': p['id'], 'name': p['name'], 'status': p.get('status'), 'metrics': {}}
                proj = p.get('projection')
                if not proj or p.get('confidence') in ('excluded', 'insufficient_availability'):
                    continue
                if not all(number(proj.get(f)) for f in FIELDS):
                    continue
                # Conservative cutoff: exclude games starting within 6h of snapshot.
                sample = sorted((x for x in history.get(str(p['id']), []) if (cutoff-x[0]).total_seconds() >= 21600), key=lambda x:x[0])[-30:]
                row['sample'] = len(sample)
                if len(sample) < 10:
                    row['reason'] = 'insufficient_history'
                    result[side].append(row)
                    continue
                for field in (*FIELDS, 'pra'):
                    vals = [sum(x[1][f] for f in FIELDS) if field == 'pra' else x[1][field] for x in sample]
                    mean = statistics.mean(vals)
                    sd = statistics.stdev(vals)
                    center = sum(proj[f] for f in FIELDS) if field == 'pra' else proj[field]
                    # Exploratory empirical residual distribution, not calibrated.
                    draws = sorted(max(0, center + v - mean) for v in vals)
                    row['metrics'][field] = {'projection': round(center, 2), 'historical_mean': round(mean, 2), 'historical_sd': round(sd, 2), 'empirical_interval_80': [round(draws[int(.1*(len(draws)-1))], 2), round(draws[math.ceil(.9*(len(draws)-1))], 2)]}
                result[side].append(row)
        output['games'][key] = result
    path = Path('probability_data.json')
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(output, ensure_ascii=False, allow_nan=False, separators=(',', ':')), encoding='utf-8')
    tmp.replace(path)
    print(VERSION, 'games:', len(output['games']))

if __name__ == '__main__':
    run()
