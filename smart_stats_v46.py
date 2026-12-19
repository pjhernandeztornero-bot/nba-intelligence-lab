from audit_integrity import annotate_game_audit
import json, math, unicodedata, re
from pathlib import Path
from datetime import datetime, timezone
from statistics import median, mean, pstdev
FIELDS=('points','rebounds','assists','pra')
def read(p): return json.loads(Path(p).read_text())
def ts(s): return datetime.fromisoformat(s.replace('Z','+00:00'))
def stat(p,f):
    a=[p.get(k) for k in ('points','rebounds','assists')] if f=='pra' else [p.get(f)]
    return sum(a) if all(isinstance(v,(int,float)) and math.isfinite(v) and v>=0 for v in a) else None
def norm(v):
    return re.sub(r'[^a-z0-9]', '', unicodedata.normalize('NFKD',str(v).lower()).encode('ascii','ignore').decode())
def medical(d, p, now):
    report=d.get('injuries') or {}; checked=report.get('checked'); source=report.get('source')
    try: fresh=0 <= (now-ts(checked)).total_seconds() <= 3600
    except (TypeError, ValueError, AttributeError): fresh=False
    matches=[]
    for team, records in (report.get('teams') or {}).items():
        for r in records:
            if str(r.get('matched_profile_id') or r.get('id') or '')==str(p['id']) or norm(r.get('name'))==norm(p['name']): matches.append(r)
    statuses=[str(r.get('status','unknown')).lower().strip() for r in matches]+[str(p.get('status','unknown')).lower().strip()]
    blocked=any(x in ('out','doubtful','questionable','day-to-day','day to day','suspended','inactive') or 'out'==x for x in statuses)
    status=next((x for x in ('out','suspended','inactive','doubtful','questionable','day-to-day','day to day') if x in statuses),'unknown') if blocked else ('probable' if 'probable' in statuses else 'available' if 'available' in statuses else 'unknown')
    return dict(status=status,blocked=blocked or not fresh or not report.get('available'),fresh=fresh and bool(report.get('available')),checked=checked,source=source,reason='; '.join(str(r.get('description') or r.get('type') or '') for r in matches),matched=len(matches))
def rank_key(r):
    return (r['availability'] not in ('available','probable'),-r['hits'],-r['h5'],r['sd']/max(1,r['mean']),r['id'],r['metric'])
def top(rows, field=None):
    seen=set(); result=[]
    for r in sorted(rows,key=rank_key):
        if (field and r['metric']!=field) or r['id'] in seen: continue
        seen.add(r['id']); result.append(r)
        if len(result)==10: break
    return result
def run(now=None):
    now=now or datetime.now(timezone.utc); d=read('data.json'); ip=read('player_predictions.json'); path=Path('smart_stats_v46.json'); out=read(path) if path.exists() else {'games':{}}
    games=sorted(d['games'],key=lambda g:ts(g[6])); boxes=d.get('player_boxscores',{}); hist={}
    for g in games:
        if None in g[3:5]: continue
        for team in boxes.get('|'.join(g[:3]),{}).values():
            for pid,p in team.items():
                if p.get('played') and (p.get('minutes') or 0)>0: hist.setdefault(str(pid),[]).append((ts(g[6]),p))
    for g in games:
        k='|'.join(g[:3]); start=ts(g[6]); final=None not in g[3:5]
        if now<start and not final:
            snaps=[s for s in ip.get('predictions',{}).get(k,{}).get('snapshots',[]) if ts(s['created'])<=now and ts(s['created'])<start]
            if not snaps: continue
            s=max(snaps,key=lambda s:ts(s['created'])); cutoff=ts(s['created']); rows=[]
            for p in s.get('away',[])+s.get('home',[]):
                pr=p.get('projection') or {}; mins=pr.get('minutes') or 0; medinfo=medical(d,p,now); status=medinfo['status']
                if medinfo['blocked'] or mins<18 or status in ('out','doubtful','questionable','day-to-day') or p.get('confidence') in ('excluded','insufficient_availability'): continue
                for f in FIELDS:
                    proj=stat(pr,f); h=[v for t,b in hist.get(str(p['id']),[]) if (cutoff-t).total_seconds()>=21600 and (v:=stat(b,f)) is not None]
                    if proj is None or len(h)<15: continue
                    recent=h[-15:]; med=median(recent); center=min(proj,med,median(h[-5:]),median(h[-10:])); n=math.floor(center*.85)
                    if n<1 or n<.70*max(proj,med) or n<.70*median(h): continue
                    hits=sum(v>=n for v in recent); h5=sum(v>=n for v in h[-5:]); h10=sum(v>=n for v in h[-10:]); h20=sum(v>=n for v in h[-20:]);
                    if hits<12 or h5<3: continue
                    rows.append(dict(id=str(p['id']),name=p['name'],team=p.get('team'),metric=f,target=n,projection=proj,median=med,mean=mean(recent),sd=pstdev(recent),hits=hits,sample=15,h5=h5,h10=h10,h20=h20,n20=min(20,len(h)),season_hits=sum(v>=n for v in h),season_n=len(h),history=recent,minutes=mins,availability=status,medical=medinfo,rest=p.get('rest_hours'),defense=p.get('defense_factor') if p.get('defense_data_available') else None,pace=p.get('pace_factor') if p.get('pace_data_available') else None))
            rows.sort(key=rank_key)
            out['games'][k]=dict(date=g[0],source_created=s['created'],captured=now.isoformat(),rows=rows,medical_checked=d.get('injuries',{}).get('checked'),medical_available=bool(d.get('injuries',{}).get('available')))
        entry=out['games'].get(k)
        if entry and final:
            entry['final']=True
            for r in entry['rows']:
                matches=[p for team in boxes.get(k,{}).values() for pid,p in team.items() if str(pid)==r['id']]; p=matches[0] if len(matches)==1 else {}; actual=stat(p,r['metric']) if p.get('played') and (p.get('minutes') or 0)>0 else None
                r['actual']=actual; r['status']='evaluated' if actual is not None else 'DNP' if p.get('played') is False else 'missing'; r['hit']=actual>=r['target'] if actual is not None else None
    # Freeze a whole-day ranking before its first tip; later games do not rewrite it.
    rankings=out.setdefault('rankings',{})
    for day in sorted({g[0] for g in games}):
        daygames=[g for g in games if g[0]==day]; first=min(ts(g[6]) for g in daygames)
        if now<first:
            entries=[out['games'].get('|'.join(g[:3])) for g in daygames]
            rows=[dict(r,game='|'.join(g[:3])) for g,e in zip(daygames,entries) if e and e.get('captured')==now.isoformat() for r in e['rows']]
            rankings[day]=dict(captured=now.isoformat(),groups={f:top(rows,None if f=='all' else f) for f in ('all',)+FIELDS},coverage=sum(bool(e and e.get('captured')==now.isoformat()) for e in entries),total=len(daygames))
        entry=rankings.get(day)
        if entry:
            for rr in entry['groups'].values():
                for r in rr:
                    g=next((g for g in daygames if '|'.join(g[:3])==r['game']),None)
                    if not g or None in g[3:5]: continue
                    matches=[b for team in boxes.get(r['game'],{}).values() for pid,b in team.items() if str(pid)==r['id']]
                    b=matches[0] if len(matches)==1 else {}; actual=stat(b,r['metric']) if b.get('played') and (b.get('minutes') or 0)>0 else None
                    r.update(actual=actual,hit=actual>=r['target'] if actual is not None else None,status='evaluated' if actual is not None else 'DNP' if b.get('played') is False else 'missing')
    annotate_game_audit(out, d)
    out.update(version='smart-4.6',updated=now.isoformat(),calibrated=False); tmp=path.with_suffix('.tmp'); tmp.write_text(json.dumps(out,ensure_ascii=False,allow_nan=False)); tmp.replace(path)
    print('Smart Stats:',len(out['games']),'games',sum(len(g['rows']) for g in out['games'].values()),'rows')
if __name__=='__main__': run()
