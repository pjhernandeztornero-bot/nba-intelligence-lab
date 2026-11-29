import os
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError

VERSION = 'market-3.7.0'
BASE = 'https://api.the-odds-api.com/v4/sports/basketball_nba'
MARKETS = 'player_points,player_rebounds,player_assists,player_points_rebounds_assists'
OUTPUT = Path('market_data.json')
MAX_EVENTS = 4
RESERVE = 20

def now():
    return datetime.now(timezone.utc)

def request(path, **params):
    params['apiKey'] = os.environ['ODDS_API_KEY']
    try:
        with urlopen(BASE + path + '?' + urlencode(params), timeout=30) as response:
            remaining = response.headers.get('x-requests-remaining')
            return json.load(response), int(remaining) if remaining is not None else None
    except HTTPError as exc:
        raise RuntimeError(f'Odds API HTTP {exc.code}') from None
    except (URLError, TimeoutError):
        raise RuntimeError('Odds API connection failed') from None

def run():
    if not os.environ.get('ODDS_API_KEY'):
        raise SystemExit('Missing ODDS_API_KEY secret')
    events, remaining = request('/events')
    upcoming = sorted((e for e in events if datetime.fromisoformat(e['commence_time'].replace('Z', '+00:00')) > now()), key=lambda e: e['commence_time'])
    output = json.loads(OUTPUT.read_text()) if OUTPUT.exists() else {'events': {}}
    output.update(version=VERSION, updated=now().isoformat(), region='us', experimental=True)
    count = 0
    for event in upcoming[:MAX_EVENTS]:
        if remaining is None or remaining < RESERVE + 4:
            print('Stopped: credit reserve or unknown quota')
            break
        data, remaining = request('/events/' + event['id'] + '/odds', regions='us', markets=MARKETS, oddsFormat='decimal')
        entry = output['events'].setdefault(event['id'], {'snapshots': []})
        entry.update(home_team=event['home_team'], away_team=event['away_team'], commence_time=event['commence_time'])
        if datetime.fromisoformat(event['commence_time'].replace('Z', '+00:00')) > now():
            entry['snapshots'].append({'created': now().isoformat(), 'bookmakers': data.get('bookmakers', [])})
            count += 1
    output['remaining_credits'] = remaining
    tmp = OUTPUT.with_suffix('.tmp')
    tmp.write_text(json.dumps(output, ensure_ascii=False, allow_nan=False, separators=(',', ':')), encoding='utf-8')
    tmp.replace(OUTPUT)
    print(VERSION, 'events collected:', count, 'remaining credits:', remaining)

if __name__ == '__main__':
    run()
