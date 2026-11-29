import json, urllib.request, datetime as dt, pathlib, math, statistics as st, time
from zoneinfo import ZoneInfo
TZ=ZoneInfo('Europe/Madrid'); now=dt.datetime.now(TZ); p=pathlib.Path('data.json')
old=json.loads(p.read_text()) if p.exists() else {}; games={tuple(g[:3]):g for g in old.get('games',[])}; predictions=old.get('predictions',{}); errors=[]
def fetch(day):
 url='https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates='+day.strftime('%Y%m%d')
 with urllib.request.urlopen(url,timeout=25) as r: return json.load(r)['events']
for offset in range(-45 if not old.get('model_version') else -3,4):
 day=now.date()+dt.timedelta(days=offset)
 try:
  for e in fetch(day):
   c=e['competitions'][0]; a=next(x for x in c['competitors'] if x['homeAway']=='away'); h=next(x for x in c['competitors'] if x['homeAway']=='home'); t=dt.datetime.fromisoformat(e['date'].replace('Z','+00:00')).astimezone(TZ); done=c['status']['type']['completed']; g=[str(t.date()),a['team']['shortDisplayName'],h['team']['shortDisplayName'],int(a['score']) if done else None,int(h['score']) if done else None,t.strftime('%H:%M'),t.isoformat()]; games[tuple(g[:3])]=g
 except Exception as exc: errors.append(f'{day}: {exc}')
 time.sleep(.15)
rows=sorted(games.values(),key=lambda g:(g[0],g[5] if len(g)>5 else '',g[1])); finished=[g for g in rows if g[3] is not None and g[4] is not None]
def stats(team, before):
 r=[g for g in finished if g[0]<before and team in g[1:3]][-10:]; margins=[g[3]-g[4] if g[1]==team else g[4]-g[3] for g in r]; return {'n':len(r),'wins':sum(m>0 for m in margins),'last5':margins[-5:],'last10':margins,'mean':round(st.mean(margins),2) if margins else None,'last_date':r[-1][0] if r else None}
for g in rows:
 k='|'.join(g[:3]); start=dt.datetime.fromisoformat(g[6]) if len(g)>6 else None
 if g[3] is not None or not start or start<=now or k in predictions or errors: continue
 a,h=stats(g[1],g[0]),stats(g[2],g[0]);
 if min(a['n'],h['n'])<5: continue
 def strength(s): return .6*s['mean']+.4*st.mean(s['last5'])
 def rest(s): return (dt.date.fromisoformat(g[0])-dt.date.fromisoformat(s['last_date'])).days
 margin=round(.65*(strength(h)-strength(a))+2+1.5*((rest(a)==1)-(rest(h)==1)),1)
 predictions[k]={'created':now.isoformat(),'winner':g[2] if margin>=0 else g[1],'home_margin':margin,'away':a,'home':h,'model':'baseline-2.0'}
scored=[]
for g in finished:
 k='|'.join(g[:3]); r=predictions.get(k)
 if r: scored.append({'game':k,'hit':r['winner']==(g[2] if g[4]>g[3] else g[1]),'error':abs(r['home_margin']-(g[4]-g[3]))})
out={'date':str(now.date()),'updated':now.isoformat(),'games':rows,'predictions':predictions,'audit':scored,'errors':errors,'model_version':'2.0' if not errors else old.get('model_version'),'teams':{t:stats(t,str(now.date()+dt.timedelta(days=1))) for t in sorted({t for g in rows for t in g[1:3]})}}
tmp=p.with_suffix('.tmp'); tmp.write_text(json.dumps(out,ensure_ascii=False)); tmp.replace(p)
