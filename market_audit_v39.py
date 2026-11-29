import json, math
from pathlib import Path
from datetime import datetime, timezone
from collections import defaultdict
from statistics import mean

VERSION='audit-3.9.0'
FIELDS=('points','rebounds','assists','pra')
def read(name): return json.loads(Path(name).read_text(encoding='utf-8'))
def ts(s): return datetime.fromisoformat(s.replace('Z','+00:00'))
def key(*args): return json.dumps(args,ensure_ascii=False,separators=(',',':'))
def valid(x): return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)
def run():
    data=read('data.json'); model=read('threshold_probabilities_v362.json'); market=read('market_comparison.json')
    path=Path('market_audit.json'); out=read(str(path)) if path.exists() else {'records':{},'forecasts':{},'games':{}}
    games={'|'.join(g[:3]):g for g in data['games']}
    for k,g in games.items():
        if len(g)<7: continue
        if k in model['games'] or k in out['games']:
            out['games'][k]={'date':g[0],'final':g[3] is not None and g[4] is not None}
    for k,g in model['games'].items():
        snaps=[s for s in g['snapshots'] if max(ts(s['created']),ts(s['source_created']))<ts(g['start'])]
        if not snaps: continue
        s=min(snaps,key=lambda x:ts(x['created']))
        for p in s['away']+s['home']:
            for f,m in p.get('metrics',{}).items():
                if f in FIELDS and valid(m.get('projection')):
                    out['forecasts'].setdefault(key(k,str(p['id']),f),{'game':k,'player_id':str(p['id']),'player':p['name'],'metric':f,'projection':m['projection'],'created':s['created']})
    groups=defaultdict(list)
    for r in market['comparisons']:
        k=r['game']; g=games.get(k)
        if not g or len(g)<7 or ts(r['captured'])>=ts(g[6]) or ts(r['model_created'])>ts(r['captured']): continue
        if not all(valid(r.get(f)) and 0<=r[f]<=1 for f in ('model_over_probability','market_over_probability')): continue
        if r['metric'] not in FIELDS or not valid(r['line']) or r['line']%1!=.5: continue
        groups[key(k,str(r['player_id']),r['metric'],r['line'])].append(r)
    for k,rs in groups.items():
        first=min(rs,key=lambda r:ts(r['captured'])); rs=[r for r in rs if r['captured']==first['captured'] and r['model_created']==first['model_created']]
        books={r['bookmaker']:r['market_over_probability'] for r in rs}
        r=first
        out['records'].setdefault(k,{'game':r['game'],'player_id':str(r['player_id']),'player':r['player'],'metric':r['metric'],'line':r['line'],'captured':r['captured'],'model':r['model_over_probability'],'market':mean(books.values()),'books':len(books)})
    for collection in ('records','forecasts'):
        for r in out[collection].values():
            if 'actual' in r: continue
            g=games.get(r['game'])
            if not g or g[3] is None or g[4] is None: continue
            players=[p for team in data.get('player_boxscores',{}).get(r['game'],{}).values() for pid,p in team.items() if str(pid)==r['player_id']]
            if len(players)!=1: continue
            p=players[0]
            if not p.get('played') or not valid(p.get('minutes')) or p['minutes']<=0: continue
            f=r['metric']; vals=[p.get(x) for x in ('points','rebounds','assists')] if f=='pra' else [p.get(f)]
            if not all(valid(x) and x>=0 for x in vals): continue
            r['actual']=sum(vals)
    days={}
    for day in sorted({k.split('|')[0] for k in out['games']}):
        gs=[g for k,g in out['games'].items() if g['date']==day]; rr=[r for r in out['records'].values() if r['game'].startswith(day+'|')]; ff=[r for r in out['forecasts'].values() if r['game'].startswith(day+'|')]
        metrics={}
        for f in FIELDS:
            a=[r for r in rr if r['metric']==f and 'actual' in r]; b=[r for r in ff if r['metric']==f and 'actual' in r]
            metrics[f]={'n':len(a),'model_brier':mean((r['model']-(r['actual']>r['line']))**2 for r in a) if a else None,'market_brier':mean((r['market']-(r['actual']>r['line']))**2 for r in a) if a else None,'projection_n':len(b),'mae':mean(abs(r['projection']-r['actual']) for r in b) if b else None,'bias':mean(r['projection']-r['actual'] for r in b) if b else None}
        days[day]={'games':len(gs),'final':sum(g['final'] for g in gs),'market_pending':sum('actual' not in r for r in rr),'projection_pending':sum('actual' not in r for r in ff),'metrics':metrics}
    out.update(version=VERSION,updated=datetime.now(timezone.utc).isoformat(),days=days,calibrated=False)
    tmp=path.with_suffix('.tmp'); tmp.write_text(json.dumps(out,ensure_ascii=False,allow_nan=False,separators=(',',':')),encoding='utf-8'); tmp.replace(path)
    print(VERSION,'days:',len(days),'market records:',len(out['records']),'evaluated:',sum('actual' in r for r in out['records'].values()))
if __name__=='__main__': run()
