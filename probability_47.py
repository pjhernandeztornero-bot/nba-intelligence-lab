import json, math
from pathlib import Path
from datetime import datetime, timedelta, timezone
from statistics import median, mean
from collections import defaultdict

def ts(s): return datetime.fromisoformat(s.replace('Z','+00:00'))
FIELDS=('points','rebounds','assists','pra')
def value(b,f):
    a=[b.get(k) for k in ('points','rebounds','assists')] if f=='pra' else [b.get(f)]
    return sum(a) if all(isinstance(x,(int,float)) and math.isfinite(x) and x>=0 for x in a) else None

def features(h,n):
    return [(sum(x>=n for x in h[-15:])+1)/17,(sum(x>=n for x in h)+1)/(len(h)+2)]
def run():
    d=json.loads(Path('data.json').read_text()); games=sorted(d['games'],key=lambda g:ts(g[6])); hist=defaultdict(list); records=[]
    for g in games:
        if None in g[3:5]: continue
        t=ts(g[6]); key='|'.join(g[:3]); box=d.get('player_boxscores',{}).get(key,{})
        for team in box.values():
            for pid,b in team.items():
                if not b.get('played') or (b.get('minutes') or 0)<=0: continue
                for f in FIELDS:
                    v=value(b,f)
                    if v is None: continue
                    h=[x for when,x in hist[pid,f] if when<=t-timedelta(hours=6)]
                    if len(h)>=15:
                        n=math.floor(.85*min(mean(h),median(h[-15:]),median(h[-10:]),median(h[-5:])))
                        if n>=1 and n>=.7*max(mean(h),median(h[-15:]),median(h)) and sum(x>=n for x in h[-15:])>=12 and sum(x>=n for x in h[-5:])>=3:
                            records.append((g[0],key,f,features(h,n),int(v>=n)))
                    hist[pid,f].append((t,v))
    days=sorted({r[0] for r in records}); split=days[max(1,int(len(days)*.7))] if len(days)>1 else '9999'; train=[r for r in records if r[0]<split]; test=[r for r in records if r[0]>=split]
    def binid(p): return min(9,int(p*10))
    def fit(rows,j):
        bins=defaultdict(list)
        for _,_,f,p,y in rows: bins[binid(p[j])].append(y)
        return {k:(sum(v)+10*(k+.5)/10)/(len(v)+10) for k,v in bins.items()}
    maps=[fit(train,j) for j in range(2)]
    def predict(p,j,cal): return maps[j].get(binid(p[j]),p[j]) if cal else p[j]
    scores=[]
    for j in range(2):
        for cal in (False,True):
            pairs=[(predict(p,j,cal),y) for _,_,_,p,y in test]; bins=defaultdict(list)
            for p,y in pairs: bins[binid(p)].append((p,y))
            scores.append(dict(model=['last15','season'][j]+('_calibrated' if cal else ''),n=len(pairs),brier=mean([(p-y)**2 for p,y in pairs]) if pairs else None,bins=[dict(n=len(v),forecast=mean([p for p,y in v]),actual=mean([y for p,y in v])) for k,v in sorted(bins.items())]))
    out=dict(version='4.7 experimental',updated=datetime.now(timezone.utc).isoformat(),train=len(train),test=len(test),split=split,train_games=len({r[1] for r in train}),test_games=len({r[1] for r in test}),scores=scores,baseline_brier=mean([(mean([r[4] for r in train])-r[4])**2 for r in test]) if train and test else None,conditional_on_playing=True,method='Historical proxy thresholds; six-hour embargo; no historical medical data; not exact TOP replay')
    Path('probability_47.json').write_text(json.dumps(out,allow_nan=False)); print(json.dumps(out))
if __name__=='__main__': run()
