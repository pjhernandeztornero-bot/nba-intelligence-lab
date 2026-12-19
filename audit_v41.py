from audit_integrity import annotate_game_audit
import json, math
from pathlib import Path
from datetime import datetime, timezone
from statistics import mean

FIELDS=('points','rebounds','assists','pra')
def read(p): return json.loads(Path(p).read_text(encoding='utf-8'))
def ts(s): return datetime.fromisoformat(s.replace('Z','+00:00'))
def num(x): return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)
def stat(p,f):
    v=[p.get(k) for k in ('points','rebounds','assists')] if f=='pra' else [p.get(f)]
    return sum(v) if all(num(x) and x>=0 for x in v) else None
def played(p): return p.get('played') and num(p.get('minutes')) and p['minutes']>0
def run():
    now=datetime.now(timezone.utc); d=read('data.json'); individual=read('player_predictions.json')
    path=Path('audit_v41.json'); out=read(path) if path.exists() else {'games':{}}
    games={'|'.join(g[:3]):g for g in d['games'] if len(g)>=7 and g[6]}
    boxes=d.get('player_boxscores',{})
    def player(k,pid):
        matches=[p for team in boxes.get(k,{}).values() for i,p in team.items() if str(i)==pid]
        return matches[0] if len(matches)==1 else None
    history={}
    for k,g in sorted(games.items(),key=lambda x:ts(x[1][6])):
        if g[3] is None or g[4] is None: continue
        for team in boxes.get(k,{}).values():
            for pid,p in team.items():
                if played(p): history.setdefault(str(pid),[]).append((ts(g[6]),p))
    for k,g in games.items():
        start=ts(g[6]); final=g[3] is not None and g[4] is not None
        if now<start and not final:
            r=next((r for r in (d.get('experimental_predictions',{}).get(k),d.get('predictions',{}).get(k)) if r and num(r.get('home_margin')) and ts(r['created'])<=now and ts(r['created'])<start),None)
            snaps=[s for s in individual.get('predictions',{}).get(k,{}).get('snapshots',[]) if ts(s['created'])<=now and ts(s['created'])<start]
            s=max(snaps,key=lambda x:ts(x['created'])) if snaps else None
            entry=out['games'].setdefault(k,{'date':g[0],'team':None,'trends':[],'players':[]})
            if r: entry['team']={x:r.get(x) for x in ('winner','home_margin','created','model')}
            if s:
                rows=[]; projections=[]; cutoff=ts(s['created'])
                for p in s.get('away',[])+s.get('home',[]):
                    if not p.get('projection') or p.get('status') in ('out','doubtful') or p.get('confidence')=='excluded': continue
                    pid=str(p['id'])
                    for f in FIELDS:
                        pr=stat(p['projection'],f)
                        if pr is None: continue
                        projections.append(dict(id=pid,name=p['name'],metric=f,projection=pr))
                        h=[stat(v,f) for t,v in history.get(pid,[]) if (cutoff-t).total_seconds()>=21600 and stat(v,f) is not None][-15:]
                        if len(h)<15: continue
                        avg=mean(h); step=5 if f in ('points','pra') else 1; minimum=5 if step==5 else 2
                        for direction in ('over','under'):
                            candidates=[]
                            for n in range(minimum,min(120,math.ceil(avg*1.6+step))+1,step):
                                line=n-.5 if direction=='over' else n+.5
                                if direction=='over' and (n<avg*.55 or pr<line): continue
                                if direction=='under' and (n>avg*1.6+1 or pr>line): continue
                                hits=sum(v>line if direction=='over' else v<line for v in h)
                                if hits>=12: candidates.append(dict(id=pid,name=p['name'],metric=f,line=line,direction=direction,hits=hits,sample=15,projection=pr))
                            if candidates: rows.append(candidates[-1] if direction=='over' else candidates[0])
                entry.update(trends=sorted(rows,key=lambda x:(-x['hits'],x['id']))[:10],players=projections,source_created=s['created'])
            entry['captured']=now.isoformat()
        entry=out['games'].get(k)
        if not entry or not final: continue
        entry['final']=True; entry['score']=g[3:5]
        if entry['team']:
            r=entry['team']; r.update(hit=r['winner']==(g[2] if g[4]>g[3] else g[1]),error=abs(r['home_margin']-(g[4]-g[3])))
        for r in entry['trends']+entry['players']:
            p=player(k,r['id']); actual=stat(p,r['metric']) if p and played(p) else None
            if actual is None:
                r['status']='DNP' if p and p.get('played') is False else 'missing'; continue
            r.update(actual=actual,status='evaluated')
            if 'direction' in r: r['hit']=actual>r['line'] if r['direction']=='over' else actual<r['line']
    annotate_game_audit(out, d)
    out.update(version='audit-4.1',updated=now.isoformat()); tmp=path.with_suffix('.tmp'); tmp.write_text(json.dumps(out,ensure_ascii=False,allow_nan=False),encoding='utf-8'); tmp.replace(path)
    print('audit-4.1',len(out['games']),'games',sum(g.get('final',False) for g in out['games'].values()),'final')
if __name__=='__main__': run()
