"""Experimental integrated model. Replaces probability_49.py; same JSON contract."""
import json, math, statistics as st
from pathlib import Path
from datetime import datetime,timedelta,timezone
from collections import defaultdict

def dt(s): return datetime.fromisoformat(s.replace('Z','+00:00'))
def read(s): return json.loads(Path(s).read_text())
def avg(a,default=0): return st.mean(a) if a else default
def clip(x,a,b): return max(a,min(b,x))
def val(p,f): return sum(p[x] for x in ('points','rebounds','assists')) if f=='pra' else p[f]
def key(g): return '|'.join(g[:3])
def norm(s): return ''.join(c for c in str(s).lower() if c.isalnum())
def main(clock=None):
 d=read('data.json'); top=read('smart_stats_v46.json'); data_time=dt(d['updated']); now=clock or datetime.now(timezone.utc); games={key(g):g for g in d['games']}; boxes=d['boxscores']; pb=d['player_boxscores']; fields=('points','rebounds','assists','pra'); hist=defaultdict(list); th=defaultdict(list); cases=[]; pending=[]
 def played(g,team):
  return {str(i):p for i,p in pb.get(key(g),{}).get(team,{}).items() if p.get('played') and (p.get('minutes') or 0)>0 and all(isinstance(p.get(f),(int,float)) for f in fields[:3])}
 def add(g):
  for team in g[1:3]:
   th[team].append(g)
   for i,p in played(g,team).items(): hist[team,i].append((g,p))
 def stats(team):
  a=[]
  for g in th[team][-10:]:
   b=boxes.get(key(g),{}); side='home' if g[1]==team else 'away'; poss=b.get(side,{}).get('possessions'); pace=b.get('possessions'); pts=g[4] if side=='home' else g[3]
   if poss and pace: a.append((100*pts/poss,pace))
  return (avg([x[0] for x in a]),avg([x[1] for x in a])) if len(a)>=5 else (None,None)
 def features(g,team,i,f,n,cut):
  h=hist[team,i]; v=[val(p,f) for _,p in h]; recent=v[-15:]; rival=g[2] if team==g[1] else g[1]; defense,pace=stats(rival); _,ownpace=stats(team); mins=[p['minutes'] for _,p in h]; rest=(dt(g[6])-dt(h[-1][0][6])).total_seconds()/3600; load=sum(p['minutes'] for x,p in h if cut-timedelta(days=7)<=dt(x[6])<=cut); venue=[val(p,f) for x,p in h if (x[2]==team)==(g[2]==team)]; sd=max(1,st.pstdev(recent));
  # Historical teammate absence proxy: recent rotation missing in last completed game, not future lineup.
  roster=defaultdict(list)
  for x in th[team][-5:]:
   for j,p in played(x,team).items(): roster[j].append(p['minutes'])
  last=played(th[team][-1],team) if th[team] else {}; missing=sum(avg(a) for j,a in roster.items() if j!=i and len(a)>=2 and j not in last)
  x=[sum(z>=n for z in recent)/15,clip((avg(recent)-n)/sd,-2,3),clip((avg(v[-5:])-avg(recent))/sd,-2,2),clip((avg(mins[-3:])-avg(mins[-15:]))/10,-2,2),clip((rest-48)/48,-1,3),load/120,(defense-115)/15 if defense is not None else 0, (pace-ownpace)/10 if pace is not None and ownpace is not None else 0,clip((avg(venue,avg(v))-avg(v))/sd,-2,2),missing/60]
  return x,roster,last,{'defense':defense,'pace':pace,'own_pace':ownpace,'minutes7':load,'rest_hours':rest,'missing_rotation_proxy':missing}
 def flush(t):
  while pending and dt(pending[0][6])+timedelta(hours=6)<=t: add(pending.pop(0))
 for g in sorted(games.values(),key=lambda g:dt(g[6])):
  t=dt(g[6]); flush(t)
  if None in g[3:5] or t+timedelta(hours=6)>now: continue
  for team in g[1:3]:
   for i,p in played(g,team).items():
    h=hist[team,i]
    if len(h)<15: continue
    for f in fields:
     v=[val(q,f) for _,q in h]; n=math.floor(.85*min(avg(v),st.median(v[-15:]),st.median(v[-10:]),st.median(v[-5:])))
     if n<1 or n<.7*max(avg(v),st.median(v[-15:]),st.median(v)) or sum(z>=n for z in v[-15:])<12 or sum(z>=n for z in v[-5:])<3: continue
     x,_,_,_=features(g,team,i,f,n,t); cases.append((t,x,int(val(p,f)>=n)))
  pending.append(g)
 flush(now)
 def fit(rows):
  base=avg([y for _,_,y in rows],.5); w=[math.log(clip(base,.01,.99)/(1-clip(base,.01,.99)))]+[0]*10
  for _ in range(250):
   grad=[0]*11
   for _,x,y in rows:
    z=[1]+x; p=1/(1+math.exp(-clip(sum(a*b for a,b in zip(w,z)),-30,30)))
    for j in range(11): grad[j]+=(p-y)*z[j]
   for j in range(11): w[j]-=.15*(grad[j]/max(1,len(rows))+(0.04*w[j] if j else 0))
  return base,w
 def predict(w,x): return 1/(1+math.exp(-clip(sum(a*b for a,b in zip(w,[1]+x)),-30,30)))
 days=sorted({t.date() for t,_,_ in cases}); split=days[int(len(days)*.7)] if len(days)>1 else None; train=[r for r in cases if split and r[0].date()<split]; test=[r for r in cases if split and r[0].date()>=split]; base,w=fit(train); metrics={'train':len(train),'test':len(test),'baseline_brier':avg([(base-y)**2 for _,_,y in test],None),'model_brier':avg([(predict(w,x)-y)**2 for _,x,y in test],None)}
 path=Path('probability_49.json'); out=read(path) if path.exists() else {}; captures=out.setdefault('captures',{}); medical=d.get('injuries',{}); fresh=False
 try: fresh=medical.get('available') and 0<=(now-dt(medical['checked'])).total_seconds()<=3600
 except (KeyError,ValueError,TypeError): pass
 for day,e in top.get('rankings',{}).items():
  cap=e.get('captured'); starts=[dt(g[6]) for g in games.values() if g[0]==day]
  if not cap or not starts or now>=min(starts) or dt(cap)>=min(starts) or dt(cap)>now: continue
  # Only new captures, preserve older audit records. Context is computed at data update, not backdated.
  if now-dt(cap)>timedelta(minutes=30) or not any(e.get('groups',{}).values()): continue
  existing=captures.get(cap,{})
  if existing and existing.get('model')!='5.1 experimental': continue
  if existing.get('model')=='5.1 experimental' and day in existing.get('days',[]): continue
  eligible=[r for r in cases if r[0]+timedelta(hours=6)<=now]; _,weights=fit(eligible); rows=dict(existing.get('rows',{})) if existing.get('model')=='5.1 experimental' else {}
  for group in e.get('groups',{}).values():
   for r in group:
    g=games.get(r['game']); team=r.get('team'); i=str(r['id']); f=r['metric']; n=r['target']; k='|'.join([r['game'],i,f,str(n)]); valid=bool(g and team in g[1:3] and len(hist[team,i])>=15); p=None; ctx={}
    if valid and len(eligible)>=100:
     x,roster,last,ctx=features(g,team,i,f,n,now); reports=[q for name,rs in medical.get('teams',{}).items() if norm(name).endswith(norm(team)) for q in rs] if fresh else []; status='unknown'; absent=0
     for q in reports:
      j=str(q.get('matched_profile_id') or q.get('id') or ''); s=str(q.get('status','')).lower();
      if j==i or norm(q.get('name'))==norm(r.get('name')): status=s
      elif s=='out' and j in roster: absent+=avg(roster[j])
     if fresh and absent: x[-1]=max(x[-1],absent/60)
     p=predict(weights,x) if status not in ('out','doubtful','questionable','day-to-day') else None
     ctx.update(medical_status=status,medical_fresh=bool(fresh),confirmed_out_teammate_minutes=absent if fresh else None,medical_adjustment_validated=False)
    rows[k]={'p':p,'sample':len(eligible),'team_match':valid,'hit':None,'context':ctx,'model':'5.1 experimental'}
  captures[cap]={'day':day,'days':sorted(set(existing.get('days',[])+[day])),'rows':rows,'model':'5.1 experimental','computed':now.isoformat()}
 for e in list(top.get('rankings',{}).values())+[e for a in top.get('ranking_history',{}).values() for e in a]:
  saved=captures.get(e.get('captured'))
  if not saved: continue
  for group in e.get('groups',{}).values():
   for r in group:
    k='|'.join([r['game'],str(r['id']),r['metric'],str(r['target'])]); row=saved['rows'].get(k)
    if row and isinstance(r.get('hit'),bool): row['hit']=r['hit']
 latest={}
 for cap,e in sorted(captures.items(),key=lambda x:dt(x[0])):
  if e.get('model')=='5.1 experimental':
   for day in e.get('days',[e['day']]): latest[day]=e
 pairs=[(r['p'],r['hit']) for day,e in latest.items() for k,r in e['rows'].items() if k.startswith(day+'|') if r['p'] is not None and isinstance(r['hit'],bool)]
 out.update(version='5.1 experimental',updated=now.isoformat(),historical=metrics,live={'n':len(pairs),'brier':avg([(p-y)**2 for p,y in pairs],None)},conditional_on_playing=True); tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(out,allow_nan=False));tmp.replace(path);print(metrics,'captures',len(captures),'evaluated',len(pairs),'current_probabilities',sum(r['p'] is not None for e in captures.values() if e.get('model')=='5.1 experimental' for r in e['rows'].values()))
if __name__=='__main__':main()
