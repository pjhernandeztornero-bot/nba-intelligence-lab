import json, urllib.request, datetime, pathlib
from zoneinfo import ZoneInfo
now=datetime.datetime.now(ZoneInfo('Europe/Madrid'))
p=pathlib.Path('data.json'); old=json.loads(p.read_text()) if p.exists() else {'games':[]}; games={tuple(g[:3]):g for g in old['games']}
for offset in range(-2,3):
 day=now.date()+datetime.timedelta(days=offset)
 url='https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates='+day.strftime('%Y%m%d')
 with urllib.request.urlopen(url,timeout=30) as r: data=json.load(r)
 for e in data['events']:
  c=e['competitions'][0]; a=next(x for x in c['competitors'] if x['homeAway']=='away'); h=next(x for x in c['competitors'] if x['homeAway']=='home'); t=datetime.datetime.fromisoformat(e['date'].replace('Z','+00:00')).astimezone(now.tzinfo); done=c['status']['type']['completed']; g=[str(t.date()),a['team']['shortDisplayName'],h['team']['shortDisplayName'],int(a['score']) if done else None,int(h['score']) if done else None,t.strftime('%H:%M')]; games[tuple(g[:3])]=g
p.write_text(json.dumps({'date':str(now.date()),'updated':now.isoformat(),'games':list(games.values())},ensure_ascii=False))
