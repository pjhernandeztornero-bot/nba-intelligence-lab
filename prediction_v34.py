"""Experimental NBA model. Run after update.py; preserves original forecasts."""
import json
import pathlib
import datetime as dt
import statistics as st
import subprocess
import sys
from zoneinfo import ZoneInfo

VERSION = 'experimental-3.4.1'

def clamp(x, low, high):
    return max(low, min(high, x))

def run():
    p = pathlib.Path('data.json')
    d = json.loads(p.read_text())
    now = dt.datetime.now(ZoneInfo('Europe/Madrid'))
    games = d['games']
    original = d['predictions']
    forecasts = d.setdefault('experimental_predictions', {})
    teams = d['teams']
    report = d.get('injuries', {})
    def start(g):
        return dt.datetime.fromisoformat(g[6])
    def norm(s):
        return ''.join(c for c in s.lower() if c.isalnum())
    def injury(team):
        if not report.get('available'):
            return 0, [], False
        try:
            age = (now-dt.datetime.fromisoformat(report['checked'])).total_seconds()/3600
            if not 0 <= age <= 6:
                return 0, [], False
        except (KeyError, ValueError, TypeError):
            return 0, [], False
        records = [r for t, rs in report.get('teams', {}).items() if norm(t).endswith(norm(team)) for r in rs]
        details = []
        seen = set()
        for r in records:
            pid = r.get('matched_profile_id')
            if not pid or pid in seen or not r.get('profile_matched'):
                continue
            seen.add(pid)
            status = str(r.get('status','')).lower().strip()
            weight = {'out':1, 'doubtful':.75, 'questionable':.35, 'probable':.1}.get(status)
            importance = r.get('importance_index')
            availability = r.get('recent_availability')
            if weight is None or importance is None or availability is None:
                continue
            # Only incremental absence relative to recent form; not causal impact.
            penalty = weight * clamp(importance,0,100)/100 * clamp(availability,0,1) * 3
            details.append({'name':r.get('name'), 'status':status, 'penalty':round(penalty,3)})
        return min(6,sum(r['penalty'] for r in details)), details, True
    def rest(team, target):
        previous = [start(g) for g in games if len(g)>6 and g[6] and team in g[1:3] and start(g)<target]
        if not previous: return 0, None
        hours = (target-max(previous)).total_seconds()/3600
        return (-2 if hours<26 else -.5 if hours<40 else 0), round(hours,1)
    skipped = []
    diagnostics = {}
    pace_fallbacks = []
    if not d.get('errors'):
        for g in games:
            if len(g)<7 or not g[6] or g[3] is not None: continue
            target = start(g)
            hours = (target-now).total_seconds()/3600
            k = '|'.join(g[:3])
            if not 0<hours<=72 or k in forecasts or k not in original: continue
            a,h = teams[g[1]],teams[g[2]]
            aa,hh = a.get('advanced10',{}),h.get('advanced10',{})
            fields = ('ortg','drtg','oreb_pct','tov_pct','three_pct','efg')
            issues = {}
            for team, sample in ((g[1],aa),(g[2],hh)):
                missing = [f for f in fields if sample.get(f) is None]
                if sample.get('n',0)<8 or missing:
                    issues[team] = {'n':sample.get('n',0),'missing':missing}
            if issues:
                skipped.append(k); diagnostics[k]=issues; continue
            pace_values = []
            for team, sample in ((g[1],aa),(g[2],hh)):
                if sample.get('pace') is not None and sample['pace']>0:
                    pace_values.append(sample['pace'])
                    continue
                # Observed possessions per game, not regulation-adjusted pace.
                history = [x for x in games if len(x)>6 and x[6] and x[3] is not None and x[4] is not None and team in x[1:3] and start(x)+dt.timedelta(hours=4)<=now]
                history.sort(key=start)
                values = [d.get('boxscores',{}).get('|'.join(x[:3]),{}).get('possessions') for x in history[-10:]]
                values = [v for v in values if isinstance(v,(int,float)) and v>0]
                if len(values)>=8:
                    pace_values.append(st.mean(values))
                    pace_fallbacks.append({'game':k,'team':team,'sample':len(values)})
                else:
                    issues[team]={'missing':['pace'],'possessions_n':len(values)}
            if issues:
                skipped.append(k); diagnostics[k]=issues; continue
            pace = st.mean(pace_values)
            away_eff = (aa['ortg']+hh['drtg'])/2
            home_eff = (hh['ortg']+aa['drtg'])/2
            advanced_margin = (home_eff-away_eff)*pace/100
            # Net rating is implicit in this efficiency differential.
            recent = .65*(.6*(h['adjusted_mean']-a['adjusted_mean'])+.4*(h['adjusted_last5']-a['adjusted_last5']))
            venue = .15*((h['home_margin']-h['mean'])*h['home_n']/(h['home_n']+5)-(a['away_margin']-a['mean'])*a['away_n']/(a['away_n']+5))
            ra,ha = rest(g[1],target); rh,hhours = rest(g[2],target)
            ia,da,ok_a = injury(g[1]); ih,dh,ok_h = injury(g[2])
            # Small tactical residual; metrics overlap with efficiency.
            tactical = clamp(.08*(hh['oreb_pct']-aa['oreb_pct'])-.10*(hh['tov_pct']-aa['tov_pct'])+.04*(hh['three_pct']-aa['three_pct']),-2,2)
            factors = {'recent_form':.65*recent,'advanced_efficiency':.35*advanced_margin,'venue':venue,'rest':rh-ra,'injuries':ia-ih,'tactical':tactical,'home_advantage':2.0}
            margin = round(sum(factors.values()),1)
            total = (away_eff+home_eff)*pace/100-ia-ih
            away_score = round((total-margin)/2); home_score = round((total+margin)/2)
            if away_score==home_score:
                if margin>=0: home_score+=1
                else: away_score+=1
            forecasts[k] = {'model':VERSION,'created':now.isoformat(),'winner':g[2] if margin>=0 else g[1],'home_margin':margin,'projected_away':away_score,'projected_home':home_score,'projected_total':away_score+home_score,'probability':None,'factors':{k:round(v,3) for k,v in factors.items()},'advanced_used_in_prediction':True,'players_used_in_prediction':bool(da or dh),'injuries_verified':False,'injury_source_available':ok_a and ok_h,'injury_details':{'away':da,'home':dh},'rest_hours':{'away':ha,'home':hhours},'away':a,'home':h,'projected_pace':round(pace,2),'pace_fallback':any(x['game']==k for x in pace_fallbacks),'baseline_created':original[k].get('created')}
    audit = []
    # The independent visual audit retains the actual pregame team record even
    # when an older base refresh discarded the full experimental forecast.
    archive_path = pathlib.Path('audit_v41.json')
    archived = json.loads(archive_path.read_text()).get('games', {}) if archive_path.exists() else {}
    for g in games:
        if len(g)<7 or not g[6] or g[3] is None or g[4] is None: continue
        k = '|'.join(g[:3]); actual = g[4]-g[3]
        historical = archived.get(k, {}).get('team') or {}
        archived_forecast = historical if historical.get('model') == VERSION else None
        live_forecast = forecasts.get(k)
        pair = [original.get(k), live_forecast or archived_forecast]
        if not all(pair): continue
        try:
            if any(dt.datetime.fromisoformat(r['created'])>=start(g) for r in pair): continue
        except (KeyError,ValueError,TypeError): continue
        for label,r in zip(('original',pair[1].get('model',VERSION)),pair):
            audit.append({'game':k,'model':label,'source_model':r.get('model'),'hit':r['winner']==(g[2] if actual>0 else g[1]),'error':round(abs(r['home_margin']-actual),2),'predicted_margin':r['home_margin'],'actual_margin':actual,'audit_source':'audit_v41' if label != 'original' and not live_forecast else 'data.json'})
    summary = {}
    for label in sorted({'original',VERSION} | {r['model'] for r in audit}):
        sample = [r for r in audit if r['model']==label]
        summary[label] = {'games':len(sample),'hits':sum(r['hit'] for r in sample),'accuracy':round(100*st.mean(r['hit'] for r in sample),2) if sample else None,'mae':round(st.mean(r['error'] for r in sample),2) if sample else None}
    d['experimental_audit'] = audit
    d['experimental_audit_versions'] = summary
    d['experimental_quality'] = {'version':VERSION,'checked':now.isoformat(),'skipped_insufficient_coverage':skipped,'coverage_diagnostics':diagnostics,'pace_fallbacks':pace_fallbacks,'forecast_window_hours':72,'weights_calibrated':False,'comparison_same_games_not_same_forecast_time':True}
    tmp = p.with_suffix('.v34.tmp'); tmp.write_text(json.dumps(d,ensure_ascii=False),encoding='utf-8'); tmp.replace(p)
    print('Experimental 3.4 forecasts:',len(forecasts))
    print('Experimental 3.4 paired audit:',summary)
    print('Experimental 3.4 insufficient coverage:',skipped)
    print('Coverage diagnostics:',json.dumps(diagnostics,ensure_ascii=False))
    print('Pace fallbacks:',json.dumps(pace_fallbacks,ensure_ascii=False))

if __name__ == '__main__':
    p = pathlib.Path('data.json')
    previous = json.loads(p.read_text()) if p.exists() else {}
    subprocess.run([sys.executable, 'update.py'], check=True)
    current = json.loads(p.read_text())
    for key in ('experimental_predictions', 'experimental_audit', 'experimental_audit_versions', 'experimental_quality'):
        if key in previous:
            current[key] = previous[key]
    tmp = p.with_suffix('.restore.tmp')
    tmp.write_text(json.dumps(current, ensure_ascii=False), encoding='utf-8')
    tmp.replace(p)
    run()
