import json, math
from pathlib import Path
from datetime import datetime,timedelta,timezone
from collections import defaultdict
from statistics import mean,median

def dt(s): return datetime.fromisoformat(s.replace('Z','+00:00'))
def read(s): return json.loads(Path(s).read_text())
def val(b,f):
 a=[b.get(k) for k in ('points','rebounds','assists')] if f=='pra' else [b.get(f)]
 return sum(a) if all(isinstance(x,(int,float)) and math.isfinite(x) and x>=0 for x in a) else None
def main():
 d=read('data.json'); top=read('smart_stats_v46.json'); now=dt(d['updated']); hist=defaultdict(list); cases=[]; fields=('points','rebounds','assists','pra'); games={ '|'.join(g[:3]):g for g in d['games']}
 for k,g in sorted(games.items(),key=lambda x:dt(x[1][6])):
  t=dt(g[6]);
  if None in g[3:5] or t+timedelta(hours=6)>now: continue
  for team in d.get('player_boxscores',{}).get(k,{}).values():
   for pid,b in team.items():
    if not b.get('played') or (b.get('minutes') or 0)<=0: continue
    for f in fields:
     v=val(b,f)
     if v is None: continue
     h=[x for when,x in hist[str(pid),f] if when+timedelta(hours=6)<=t]
     if len(h)>=15:
      n=math.floor(.85*min(mean(h),median(h[-15:]),median(h[-10:]),median(h[-5:])))
      hits=sum(x>=n for x in h[-15:])
      if n>=1 and n>=.7*max(mean(h),median(h[-15:]),median(h)) and hits>=12 and sum(x>=n for x in h[-5:])>=3: cases.append((t,hits,int(v>=n)))
     hist[str(pid),f].append((t,v))
 def fit(rows):
  if not rows:return None,{}
  base=mean([y for _,_,y in rows]); bins={}
  for h in range(12,16):
   a=[y for _,x,y in rows if x==h]; bins[h]=((sum(a)+30*base)/(len(a)+30),len(a))
  return base,bins
 days=sorted({t.date() for t,_,_ in cases}); split=days[int(len(days)*.7)] if len(days)>1 else None
 train=[r for r in cases if split and r[0].date()<split]; test=[r for r in cases if split and r[0].date()>=split]; base,bins=fit(train)
 metrics={'train':len(train),'test':len(test),'baseline_brier':mean([(base-y)**2 for _,_,y in test]) if base is not None and test else None,'model_brier':mean([(bins[h][0]-y)**2 for _,h,y in test]) if bins and test else None}
 path=Path('probability_49.json'); out=read(path) if path.exists() else {'captures':{}}; captures=out.setdefault('captures',{})
 for day,e in top.get('rankings',{}).items():
  cap=e.get('captured')
  try:
   t=dt(cap)
   # Legacy rankings may omit first_tip. Use the earliest scheduled game for the whole day.
   starts=[dt(g[6]) for g in games.values() if g[0]==day]
   first=min(starts) if starts else None
   if e.get('first_tip'):
    stored=dt(e['first_tip']); first=min(first,stored) if first is not None else stored
   if first is None or t.tzinfo is None or first.tzinfo is None: raise ValueError('missing or naive timestamp')
  except (TypeError, ValueError, AttributeError):
   print('Skipping ranking with unverifiable timestamps:',day); continue
  if t>=first or t>now+timedelta(minutes=30): continue
  # Only generate new forecasts for a still-future ranking; never reconstruct a live forecast after tip.
  if cap not in captures and now<first:
   eligible=[r for r in cases if r[0]+timedelta(hours=6)<=t]; b,bs=fit(eligible); rows={}
   for group in e['groups'].values():
    for r in group:
     h=r['hits']; k='|'.join([r['game'],str(r['id']),r['metric'],str(r['target'])]); g=games.get(r['game']); valid=bool(g and r.get('team') in g[1:3]); p,n=bs.get(h,(None,0)); rows[k]={'p':p if valid and len(eligible)>=100 and n>=20 else None,'sample':n,'team_match':valid,'hit':None}
   captures[cap]={'day':day,'rows':rows}
 for e in list(top.get('rankings',{}).values())+[e for a in top.get('ranking_history',{}).values() for e in a]:
  saved=captures.get(e.get('captured'));
  if not saved: continue
  for group in e['groups'].values():
   for r in group:
    k='|'.join([r['game'],str(r['id']),r['metric'],str(r['target'])]); row=saved['rows'].get(k)
    if row and isinstance(r.get('hit'),bool): row['hit']=r['hit']
 # Evaluate latest saved capture per day, deduplicating category overlap.
 latest={}
 for cap,e in sorted(captures.items(),key=lambda x:dt(x[0])): latest[e['day']]=e
 pairs=[(r['p'],r['hit']) for e in latest.values() for r in e['rows'].values() if r['p'] is not None and isinstance(r['hit'],bool)]
 out.update(version='4.9 experimental',updated=now.isoformat(),historical=metrics,live={'n':len(pairs),'brier':mean([(p-y)**2 for p,y in pairs]) if pairs else None},conditional_on_playing=True)
 tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(out,allow_nan=False));tmp.replace(path);print(metrics,'captures',len(captures),'live',len(pairs))
if __name__=='__main__':main()
