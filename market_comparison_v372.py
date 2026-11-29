import json, math, unicodedata
from pathlib import Path
from datetime import datetime, timezone
from collections import Counter, defaultdict

VERSION = 'market-comparison-3.7.2'
FIELDS = {'player_points':'points','player_rebounds':'rebounds','player_assists':'assists','player_points_rebounds_assists':'pra'}

def norm(s):
    return ''.join(c for c in unicodedata.normalize('NFKD',s.lower()) if c.isascii() and c.isalnum())

def ts(s):
    return datetime.fromisoformat(s.replace('Z','+00:00'))

def read(name):
    return json.loads(Path(name).read_text(encoding='utf-8'))

def compare(market, model):
    counts = Counter()
    rows = []
    for eid,e in market['events'].items():
        start = ts(e['commence_time'])
        matches = []
        for key,g in model['games'].items():
            _,away,home = key.split('|')
            if norm(e['away_team']).endswith(norm(away)) and norm(e['home_team']).endswith(norm(home)) and abs((ts(g['start'])-start).total_seconds()) <= 1800:
                matches.append((key,g))
        if len(matches)!=1:
            counts['unmatched_events']+=1
            continue
        key,g=matches[0]
        cutoff=min(start,ts(g['start']))
        counts['matched_events']+=1
        for s in e['snapshots']:
            captured=ts(s['created'])
            if captured>=cutoff:
                counts['late_snapshots']+=1
                continue
            candidates=[p for p in g['snapshots'] if max(ts(p['created']),ts(p['source_created']))<=captured]
            if not candidates:
                counts['no_prior_model']+=1
                continue
            p=max(candidates,key=lambda x:ts(x['created']))
            players=defaultdict(list)
            for side in ('away','home'):
                for player in p[side]:
                    players[norm(player['name'])].append(player)
            for book in s['bookmakers']:
                for m in book['markets']:
                    field=FIELDS.get(m['key'])
                    if not field: continue
                    age=(captured-ts(m['last_update'])).total_seconds()
                    if not 0<=age<=900:
                        counts['stale_markets']+=1
                        continue
                    pairs=defaultdict(lambda:defaultdict(list))
                    for o in m['outcomes']:
                        pairs[(o['description'],o['point'])][o['name']].append(o['price'])
                    for (name,line),sides in pairs.items():
                        if not isinstance(line,(int,float)) or not math.isfinite(line) or line<0 or line%1!=0.5:
                            counts['unsupported_lines']+=1; continue
                        if any(len(sides[x])!=1 for x in ('Over','Under')):
                            counts['incomplete_pairs']+=1; continue
                        a,b=sides['Over'][0],sides['Under'][0]
                        if not all(isinstance(x,(int,float)) and math.isfinite(x) and x>1 for x in (a,b)):
                            counts['invalid_prices']+=1; continue
                        pp=players[norm(name)]
                        if len(pp)!=1:
                            counts['unmatched_player_pairs']+=1; continue
                        player=pp[0]
                        metric=player.get('metrics',{}).get(field,{})
                        prob=metric.get('probabilities_at_least',{}).get(str(math.floor(line)+1))
                        if prob is None or not 0<=prob<=1:
                            counts['missing_probability']+=1; continue
                        margin=1/a+1/b
                        q=(1/a)/margin
                        rows.append({'game':key,'event_id':eid,'captured':s['created'],'model_created':p['created'],'player_id':player['id'],'player':player['name'],'metric':field,'line':line,'bookmaker':book['key'],'over':a,'under':b,'market_over_probability':q,'model_over_probability':prob,'difference_pp':100*(prob-q),'overround':margin-1,'sample':player['sample'],'status':player.get('status'),'conditional_on_playing':True})
    counts['comparisons']=len(rows)
    return {'version':VERSION,'experimental':True,'calibrated':False,'purpose':'research_only','quality':dict(counts),'comparisons':rows}

def run():
    out=compare(read('market_data.json'),read('threshold_probabilities_v362.json'))
    out['updated']=datetime.now(timezone.utc).isoformat()
    path=Path('market_comparison.json'); tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(out,ensure_ascii=False,allow_nan=False,separators=(',',':')),encoding='utf-8'); tmp.replace(path)
    print(VERSION,out['quality'])

if __name__=='__main__': run()
