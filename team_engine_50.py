"""Independent team research engine; no changes to production predictions."""
import json, math, statistics as st
from pathlib import Path
from datetime import datetime, timedelta

def dt(s): return datetime.fromisoformat(s.replace('Z','+00:00'))
def mean(x): return st.mean(x) if x else 0.0
def key(g): return '|'.join(g[:3])
def main():
 d=json.loads(Path('data.json').read_text()); now=dt(d['updated']); games=sorted(d['games'],key=lambda g:dt(g[6])); boxes=d.get('boxscores',{})
 final=[g for g in games if g[3] is not None and g[4] is not None and dt(g[6])+timedelta(hours=6)<=now]
 def features(g,cut):
  past=[h for h in final if dt(h[6])+timedelta(hours=6)<=cut]; a,b=g[1:3]
  def hist(t): return [h for h in past if t in h[1:3]]
  def margin(h,t): return h[4]-h[3] if h[2]==t else h[3]-h[4]
  def strength(t):
   hs=hist(t); return sum(margin(h,t) for h in hs)/(len(hs)+5)
  def stats(t):
   hs=hist(t); recent=hs[-10:]; adj=[margin(h,t)+strength(h[1] if h[2]==t else h[2]) for h in recent]; net=[]; pace=[]
   for h in recent:
    box=boxes.get(key(h),{}); p=box.get('possessions');
    if isinstance(p,(int,float)) and p>0: net.append(100*margin(h,t)/p); pace.append(p)
   rest=(dt(g[6])-dt(hs[-1][6])).total_seconds()/3600 if hs else None
   venue=[margin(h,t) for h in hs if (h[2]==t)==(t==b)]
   return dict(n=len(hs),season=strength(t),recent=mean(adj),venue=sum(venue)/(len(venue)+5),net=mean(net) if net else None,pace=mean(pace) if pace else None,rest=rest,week=sum(dt(h[6])>=cut-timedelta(days=7) for h in hs))
  x,y=stats(a),stats(b)
  if min(x['n'],y['n'])<5:return None
  base=2+y['season']-x['season']; recent=2+.6*(y['season']-x['season'])+.4*(y['recent']-x['recent']); venue=recent+.2*((y['venue']-y['season'])-(x['venue']-x['season'])); rest=venue+1.5*(int(x['rest']<26)-int(y['rest']<26))+.35*(x['week']-y['week']); eff=rest if x['net'] is None or y['net'] is None else .75*rest+.25*(2+y['net']-x['net'])*(mean([x['pace'],y['pace']])/100)
  return {'season':base,'recent':recent,'venue':venue,'rest':rest,'efficiency':eff},x,y
 rows=[]
 for g in final:
  f=features(g,dt(g[6]));
  if f: rows.append((g,f[0]))
 split=int(len(rows)*.65); train=rows[:split]; test=rows[split:]
 # Keep all games on the boundary date in validation.
 if test:
  boundary=test[0][0][0]; train=[r for r in rows if r[0][0]<boundary]; test=[r for r in rows if r[0][0]>=boundary]
 def score(rs,m):
  errors=[abs(v[m]-(g[4]-g[3])) for g,v in rs]; return {'n':len(rs),'mae':round(mean(errors),3),'hits':sum((v[m]>0)==(g[4]>g[3]) for g,v in rs)}
 models=['season','recent','venue','rest','efficiency']; chosen=min(models,key=lambda m:score(train,m)['mae']) if train else 'season'
 path=Path('team_engine_50.json'); old=json.loads(path.read_text()) if path.exists() else {}; forecasts=old.get('forecasts',{})
 for g in games:
  t=dt(g[6]); k=key(g)
  if not now<t<=now+timedelta(hours=72) or g[3] is not None:continue
  f=features(g,now)
  if f:
   v,x,y=f; margin=v[chosen]; forecasts[k]={'created':now.isoformat(),'model':chosen,'home_margin':round(margin,2),'winner':g[2] if margin>0 else g[1],'away':x,'home':y}
 audit=[]
 for g in final:
  r=forecasts.get(key(g));
  if r and dt(r['created'])<dt(g[6]):audit.append({'game':key(g),'hit':r['winner']==(g[2] if g[4]>g[3] else g[1]),'error':round(abs(r['home_margin']-(g[4]-g[3])),2)})
 out={'version':'5.0 experimental','updated':now.isoformat(),'chosen':chosen,'train':{m:score(train,m) for m in models},'test':{m:score(test,m) for m in models},'forecasts':forecasts,'audit':audit}; path.write_text(json.dumps(out,allow_nan=False)); print('Team 5.0',chosen,out['test'],len(forecasts))
if __name__=='__main__':main()
