import json, statistics as st
from datetime import datetime, timedelta
from pathlib import Path

def dt(s): return datetime.fromisoformat(s.replace('Z','+00:00'))
def avg(xs): return round(st.mean(xs),2) if xs else None
def main():
 d=json.loads(Path('data.json').read_text()); now=dt(d['updated']); games=d['games']; boxes=d.get('boxscores',{}); players=d.get('player_boxscores',{}); medical=d.get('injuries',{}); result={}
 def key(g): return '|'.join(g[:3])
 past=sorted([g for g in games if g[3] is not None and g[4] is not None and dt(g[6])+timedelta(hours=6)<=now],key=lambda g:dt(g[6]))
 def teamstats(team):
  rows=[]
  for g in past:
   if team not in g[1:3]: continue
   b=boxes.get(key(g),{}); side='away' if team==g[1] else 'home'; other='home' if side=='away' else 'away'; p=b.get(other,{}).get('possessions'); poss=b.get('possessions'); pts=g[4] if side=='away' else g[3]
   if isinstance(p,(int,float)) and p>0 and isinstance(poss,(int,float)) and poss>0: rows.append((100*pts/p,poss))
  rows=rows[-10:]; return {'n':len(rows),'defense':avg([r[0] for r in rows]),'possessions':avg([r[1] for r in rows])}
 teams={t:teamstats(t) for t in {t for g in games for t in g[1:3]}}
 for g in games:
  start=dt(g[6]);
  if start<=now or start>now+timedelta(days=7): continue
  entry={}
  for team,opp in [(g[1],g[2]),(g[2],g[1])]:
   hist=[h for h in past if team in h[1:3]]; ph={}
   for h in hist:
    for pid,p in players.get(key(h),{}).get(team,{}).items():
     m=p.get('minutes');
     if p.get('played') and isinstance(m,(int,float)) and m>0: ph.setdefault(str(pid),[]).append((dt(h[6]),m))
   recent=hist[-5:]; ids={str(pid) for h in recent for pid in players.get(key(h),{}).get(team,{})}; loads={}
   for pid in ids:
    a=ph.get(pid,[]); week=[m for t,m in a if now-t<=timedelta(days=7)]; loads[pid]={'minutes7':round(sum(week),1) if a else None,'games7':len(week) if a else None,'minutes3':avg([m for t,m in a[-3:]]),'sample':len(a),'hours_since_last_tip':round((start-a[-1][0]).total_seconds()/3600,1) if a else None}
   reports=[]
   for name,rs in medical.get('teams',{}).items():
    if name==team or name.endswith(' '+team): reports.extend({'name':r.get('name'),'status':r.get('status'),'date':r.get('date'),'type':r.get('type')} for r in rs)
   entry[team]={'opponent':opp,'opponent_stats':teams[opp],'own_stats':teams[team],'hours_since_team_tip':round((start-dt(hist[-1][6])).total_seconds()/3600,1) if hist else None,'reports':reports,'players':loads}
  result[key(g)]=entry
 out={'version':'4.8','as_of':d['updated'],'medical_checked':medical.get('checked'),'medical_available':medical.get('available',False),'games':result,'official_url':'https://official.nba.com/nba-injury-report-2026-27-season/'}
 Path('context_48.json').write_text(json.dumps(out,ensure_ascii=False,allow_nan=False))
 print('Context 4.8:',len(result),'games')
if __name__=='__main__': main()
