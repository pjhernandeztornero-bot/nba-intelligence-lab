import json, math
from pathlib import Path
from datetime import datetime, timezone
from collections import defaultdict
VERSION='probability-3.6.2'
OUT=Path('threshold_probabilities_v362.json')
FIELDS=('points','rebounds','assists','pra')

def read(p): return json.loads(Path(p).read_text(encoding='utf-8'))
def dt(s): return datetime.fromisoformat(s.replace('Z','+00:00'))
def curve(m,n):
    # Count distribution with variance shrinkage toward Poisson; NB if overdispersed.
    mu=max(0.01,float(m['projection']))
    raw=float(m['historical_sd'])**2
    var=(n*raw+8*mu)/(n+8)
    var=max(mu,var)*(1+1/n)
    r=mu*mu/(var-mu) if var>mu+1e-8 else None
    limits={'points':80,'rebounds':30,'assists':30,'pra':120}
    return mu,var,r

def survival(k,mu,r):
    # Sum upper tail directly to avoid cancellation for rare outcomes.
    if k<=0:return 1.0
    if r is None:
        logp=-mu+k*math.log(mu)-math.lgamma(k+1)
    else:
        q=mu/(r+mu)
        logp=math.lgamma(k+r)-math.lgamma(r)-math.lgamma(k+1)+r*math.log1p(-q)+k*math.log(q)
    p=math.exp(logp); total=p
    for j in range(k+1,k+10000):
        ratio=mu/j if r is None else (j-1+r)/j*q
        p*=ratio; total+=p
        if ratio<1 and p<max(total*1e-14,1e-300):break
    return min(1.0,max(0.0,total))

def run():
    source=read('probability_data.json'); data=read('data.json')
    now=datetime.now(timezone.utc)
    out=read(OUT) if OUT.exists() else {'games':{}}
    out.update(version=VERSION,updated=now.isoformat(),calibrated=False,experimental=True,conditional_on_playing=True,minimum_sample=10)
    for key,g in source['games'].items():
        if not dt(g['created'])<=now<dt(g['start']):continue
        entry=out['games'].setdefault(key,{'start':g['start'],'snapshots':[]})
        if any(s['source_created']==g['created'] for s in entry['snapshots']):continue
        snap={'created':now.isoformat(),'source_created':g['created'],'model':VERSION,'away':[],'home':[]}
        for side in ('away','home'):
            for p in g[side]:
                n=p.get('sample',0); row={k:v for k,v in p.items() if k!='metrics'}
                row.update(metrics={},conditional_on_playing=True,availability_probability=None,confidence='low' if n<20 else 'moderate')
                if n>=10:
                    for f,m in p['metrics'].items():
                        mu,var,r=curve(m,n); limit={'points':80,'rebounds':30,'assists':30,'pra':120}[f]
                        probs={str(k):survival(k,mu,r) for k in range(1,limit+1)}
                        assert all(0<=v<=1 for v in probs.values())
                        assert all(probs[str(k)]>=probs[str(k+1)]-1e-12 for k in range(1,limit))
                        lo=next((k for k in range(limit+1) if survival(k+1,mu,r)<=.9),limit)
                        hi=next((k for k in range(limit+1) if survival(k+1,mu,r)<=.1),limit)
                        row['metrics'][f]={**m,'sample':n,'distribution_model':'negative_binomial' if r else 'poisson','predictive_variance':var,'interval_80':[lo,hi],'probabilities_at_least':probs,'uncertainty':'unvalidated_small_sample' if n<20 else 'unvalidated'}
                snap[side].append(row)
        entry['snapshots'].append(snap)
    audit=[]; bins=defaultdict(list); scores=defaultdict(list)
    finals={'|'.join(g[:3]):g for g in data['games'] if g[3] is not None and g[4] is not None}
    for key,entry in out['games'].items():
        if key not in finals:continue
        eligible=[s for s in entry['snapshots'] if dt(s['created'])<dt(entry['start'])]
        if not eligible:continue
        snap=max(eligible,key=lambda s:dt(s['created']))
        actual={str(pid):p for team in data.get('player_boxscores',{}).get(key,{}).values() for pid,p in team.items() if p.get('played') and isinstance(p.get('minutes'),(int,float)) and p['minutes']>0}
        for side in ('away','home'):
            for p in snap[side]:
                a=actual.get(str(p['id']))
                if not a or not all(isinstance(a.get(f),(int,float)) for f in FIELDS[:3]):continue
                for f,m in p['metrics'].items():
                    y=sum(a[x] for x in FIELDS[:3]) if f=='pra' else a[f]
                    # Evaluate fixed thresholds near typical market ranges, not thousands of trivial tails.
                    thresholds={'points':[10,15,20,25,30],'rebounds':[3,5,8,10,12],'assists':[3,5,7,10],'pra':[15,20,25,30,40,50]}[f]
                    for k in thresholds:
                        prob=m['probabilities_at_least'][str(k)]; hit=int(y>=k); err=(prob-hit)**2
                        scores[f].append(err); bins[min(9,int(prob*10))].append((prob,hit))
                        audit.append({'game':key,'id':p['id'],'created':snap['created'],'metric':f,'threshold':k,'probability':prob,'actual':y,'hit':hit,'brier':err})
    out['audit']=audit
    out['audit_summary']={'metrics':{f:{'n':len(scores[f]),'brier':sum(scores[f])/len(scores[f]) if scores[f] else None} for f in FIELDS},'calibration_bins':[{'bin':b,'n':len(v),'mean_probability':sum(x[0] for x in v)/len(v),'observed_frequency':sum(x[1] for x in v)/len(v)} for b,v in sorted(bins.items())]}
    out['quality']={'games':len(out['games']),'evaluated_thresholds':len(audit)}
    tmp=OUT.with_suffix('.tmp');tmp.write_text(json.dumps(out,ensure_ascii=False,allow_nan=False,separators=(',',':')),encoding='utf-8');tmp.replace(OUT)
    print(VERSION,out['quality'],out['audit_summary'])
if __name__=='__main__':run()
