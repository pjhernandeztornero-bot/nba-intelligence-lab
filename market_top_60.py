"""Independent market snapshot + statistical audit. Never changes model thresholds."""
import json, math, os, re, unicodedata
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.request import Request, urlopen

PATH = Path("market_top_60.json")
URL = "https://moviodds.com/odds?sport=basketball&site=com"
GROUPS = {"Points":"points", "Assists":"assists", "Rebounds":"rebounds",
          "Points, Assists & Rebounds":"pra"}
def dt(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z","+00:00"))
        return t.astimezone(timezone.utc) if t.tzinfo else None
    except (ValueError, TypeError): return None
def iso(t): return t.isoformat()
def norm(s):
    return " ".join(re.sub(r"[^a-z0-9 ]", "", unicodedata.normalize("NFKD", str(s).lower()).encode("ascii","ignore").decode()).split())
def read(name, default):
    try: return json.loads(Path(name).read_text())
    except FileNotFoundError: return default
def key(g): return "|".join(g[:3])
def number(x): return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)
def fresh(t, now, minutes): return t is not None and timedelta(seconds=-30) <= now-t <= timedelta(minutes=minutes)
def same_team(full, short):
    return (" "+norm(full)).endswith(" "+norm(short))
def fixture_for(g, matches):
    tip=dt(g[6])
    found=[m for m in matches if m.get("league")=="NBA" and m.get("in_play") is False
           and same_team(m.get("away",""),g[1]) and same_team(m.get("home",""),g[2])
           and dt(m.get("kickoff_utc")) and abs(dt(m["kickoff_utc"])-tip)<=timedelta(minutes=15)]
    return found[0] if len(found)==1 else None
def quote_index(m, capture, tip):
    result={}
    for q in m.get("quotes",[]):
        group=q.get("group_name","")
        metric=GROUPS.get(group.removesuffix(" O/U"))
        if not metric or str(q.get("fixture_id"))!=str(m.get("id")) or q.get("suspended") or q.get("active") is False: continue
        side=str(q.get("side",""))
        if group.endswith(" O/U"):
            label=str(q.get("label",""))
            if side!="Over" or not re.fullmatch(r"\d+\.5",label): continue
            target=int(float(label))+1
        else:
            if not re.fullmatch(r"\d+",side): continue
            target=int(side)
        price=q.get("odds_dec"); changed=dt(q.get("ts")); name=norm(q.get("line",""))
        if not name or target<=0 or not number(price) or price<=1 or not changed or changed>capture+timedelta(seconds=30) or changed>=tip or not q.get("sel_id"): continue
        k=(name,metric,target)
        v={"odds":price,"quote_ts":iso(changed),"group":group,"selection_id":str(q["sel_id"]),"fixture_id":str(m["id"])}
        # Two equivalent markets: use most recently changed, not highest price.
        if k not in result or changed>dt(result[k]["quote_ts"]): result[k]=v
    return result
def eligible(r, g, data, now):
    med=r.get("medical") or {}; checked=dt(med.get("checked")); injuries=data.get("injuries") or {}
    return (r.get("team") in g[1:3] and not med.get("blocked") and med.get("fresh") is True
        and injuries.get("available") is True and checked==dt(injuries.get("checked"))
        and fresh(checked,now,60) and r.get("availability") not in ("out","doubtful","questionable")
        and r.get("metric") in GROUPS.values() and number(r.get("target")) and r["target"]>0
        and r["target"]==int(r["target"]) and number(r.get("hits")) and r.get("sample")==15)
def grade(row, data, games):
    g=games.get(row["game"])
    if not g or g[3] is None or g[4] is None: return
    p=data.get("player_boxscores",{}).get(row["game"],{}).get(row["team"],{}).get(str(row["id"]))
    if not p: row.update(status="missing",actual=None,hit=None); return
    if p.get("played") is False: row.update(status="DNP",actual=None,hit=None); return
    if p.get("played") is not True or not number(p.get("minutes")) or p["minutes"]<=0:
        row.update(status="missing",actual=None,hit=None); return
    metric=row["metric"]
    if metric=="pra":
        vals=[p.get(k) for k in ("points","rebounds","assists")]
        actual=sum(vals) if all(number(v) for v in vals) else None
    else: actual=p.get(metric)
    if not number(actual): row.update(status="missing",actual=None,hit=None); return
    row.update(status="evaluated",actual=actual,hit=actual>=row["target"])
def build_day(day, gs, data, smart, probs, board, now):
    capture=dt(board.get("generated_at")); first=min(dt(g[6]) for g in gs)
    entry=smart.get("rankings",{}).get(day) or {}; model=dt(entry.get("captured"))
    if not model or not fresh(model,now,60) or model>=first:
        return None, {"reason":"model_pending","matched":0}
    indices={}
    diagnostics={"provider_player_quotes":0,"indexed_player_lines":0,"model_candidates":0,"eligible_candidates":0,"team_mismatch":0,"unmatched_exact":0}
    for g in gs:
        m=fixture_for(g,board["matches"])
        if m:
            indices[key(g)]=quote_index(m,capture,dt(g[6]))
            diagnostics["provider_player_quotes"]+=sum(1 for q in m.get("quotes",[]) if str(q.get("group_name","")).removesuffix(" O/U") in GROUPS)
            diagnostics["indexed_player_lines"]+=len(indices[key(g)])
    groups=entry.get("groups",{}); allrows=[]
    # Preserve the original general order, then category ranks in round-robin order.
    allrows.extend(groups.get("all",[]))
    cats=[groups.get(k,[]) for k in ("points","rebounds","assists","pra")]
    for i in range(max(map(len,cats),default=0)):
        allrows.extend(c[i] for c in cats if len(c)>i)
    selected=[]; players=set(); seen=set(); gm={key(g):g for g in gs}
    for r in allrows:
        pid=str(r.get("id","")); game=r.get("game"); ident=(game,pid,r.get("metric"),r.get("target"))
        if not pid or pid in players or ident in seen or game not in gm: continue
        seen.add(ident)
        diagnostics['model_candidates']+=1
        if not eligible(r,gm[game],data,now): continue
        diagnostics['eligible_candidates']+=1
        p=probs.get("captures",{}).get(entry["captured"],{}).get("rows",{}).get("|".join(map(str,ident)),{})
        if p.get("team_match") is False:
            diagnostics["team_mismatch"]+=1; continue
        q=indices.get(game,{}).get((norm(r.get("name","")),r["metric"],r["target"]))
        if not q:
            diagnostics['unmatched_exact']+=1; continue
        # Only copy necessary non-secret fields from the internal model.
        row={k:r.get(k) for k in ("id","name","team","game","metric","target","hits","sample","h5","history","mean","projection","medical")}
        row.update(q,rank=len(selected)+1,status="pending",actual=None,hit=None,
                   probability=p["p"] if number(p.get("p")) and 0<=p["p"]<=1 else None)
        selected.append(row); players.add(pid)
        if len(selected)==10: break
    result={"captured":iso(now),"provider_generated":iso(capture),"first_tip":iso(first),
            "model_capture":entry["captured"],"coverage":len(indices),"total":len(gs),"rows":selected}
    reason="ok" if selected else "no_player_markets" if indices and not diagnostics["provider_player_quotes"] else "no_exact_lines"
    return result,{"reason":reason,"matched":len(selected),"coverage":len(indices),"total":len(gs),"diagnostics":diagnostics}

# Separate descriptive team-market snapshots. Keep raw provider labels; do not infer
# a handicap side or market type from an unrecognised provider label.
TEAM_GROUPS = {"money line", "moneyline", "match winner", "game winner",
               "winner", "to win", "spread", "point spread", "handicap",
               "asian handicap", "match handicap", "game handicap",
               "game lines", "alternative point spread", "alternative point spread 2"}
def capture_team_markets(state, games, board, now):
    archive=state.setdefault("team_market", {})
    generated=dt(board.get("generated_at"))
    for g in games:
        tip=dt(g[6])
        if not tip or now>=tip: continue
        fixture=fixture_for(g,board["matches"])
        if not fixture: continue
        quotes=[]
        inventory={}
        rejected={"unrecognized_group":0,"invalid_price":0,"inactive":0,"invalid_timestamp":0}
        for q in fixture.get("quotes",[]):
            group=str(q.get("group_name",""))
            price=q.get("odds_dec")
            changed=dt(q.get("ts"))
            inventory[group[:120]]=inventory.get(group[:120],0)+1
            if norm(group) not in TEAM_GROUPS:
                rejected["unrecognized_group"]+=1; continue
            if not number(price) or price<=1:
                rejected["invalid_price"]+=1; continue
            if str(q.get("fixture_id"))!=str(fixture.get("id")) or q.get("suspended") or q.get("active") is False:
                rejected["inactive"]+=1; continue
            if not changed or changed>=tip or changed>generated+timedelta(seconds=30):
                rejected["invalid_timestamp"]+=1; continue
            quotes.append({"group":group,"side":str(q.get("side",""))[:100],
                "line":str(q.get("line",""))[:100],"label":str(q.get("label",""))[:100],
                "odds":price,"quote_ts":iso(changed)})
        entry=archive.setdefault(key(g),{"first_tip":iso(tip),"snapshots":[]})
        entry["diagnostics"]={"groups":inventory,"rejected":rejected}
        if quotes:
            snaps=entry["snapshots"]
            snapshot={"captured":iso(now),"provider_generated":iso(generated),"quotes":quotes}
            if not snaps or snaps[-1]["quotes"]!=quotes:
                snaps.append(snapshot)
            entry["status"]="ok"
        else:
            entry["status"]="no_recognised_team_markets"
        entry["checked"]=iso(now)

def collect():
    api=os.environ.get("MOVIODDS_API_KEY")
    if not api: raise ValueError("missing_secret")
    with urlopen(Request(URL,headers={"X-API-Key":api,"Accept":"application/json"}),timeout=25) as response:
        board=json.load(response)
    return board
def run(now=None, fetch=collect):
    now=now or datetime.now(timezone.utc)
    data=read("data.json",{}); smart=read("smart_stats_v46.json",{}); probs=read("probability_49.json",{})
    state=read(PATH,{"version":"6.0.0","source":"MoviOdds / Bet365.com","days":{},"attempts":{}})
    days=state.setdefault("days",{}); attempts=state.setdefault("attempts",{})
    games={key(g):g for g in data.get("games",[]) if len(g)>=7 and dt(g[6])}
    byday={}
    for g in games.values(): byday.setdefault(g[0],[]).append(g)
    upcoming={day:gs for day,gs in byday.items() if now<min(dt(g[6]) for g in gs)<=now+timedelta(hours=36)
              and all(g[3] is None and g[4] is None for g in gs)
              and (day not in days or now<dt(days[day]["first_tip"]))}
    if upcoming and (state.get("medical_checked")!=data.get("injuries",{}).get("checked") or not fresh(dt(state.get("last_request")),now,14)):
        state["last_request"]=iso(now)
        state["medical_checked"]=data.get("injuries",{}).get("checked")
        try:
            board=fetch(); generated=dt(board.get("generated_at"))
            if board.get("site")!="com" or not isinstance(board.get("matches"),list) or not fresh(generated,now,10):
                raise ValueError("provider_snapshot_invalid")
            # Timestamp at processing completion, not before HTTP request.
            now=max(now,generated)
            state["status"]="ok"
            capture_team_markets(state, [g for gs in upcoming.values() for g in gs], board, now)
            for day,gs in upcoming.items():
                if now>=min(dt(g[6]) for g in gs): continue
                result,attempt=build_day(day,gs,data,smart,probs,board,now)
                attempts[day]={"captured":iso(now),**attempt}
                # Record the provider-declared coverage, without exposing credentials.
                scope=board.get("markets")
                if isinstance(scope,str) and scope in ("main","all"):
                    attempts[day]["provider_market_scope"]=scope
                    if scope=="main" and attempt.get("reason")=="no_player_markets":
                        print("Market coverage: provider explicitly returned main lines only")
                if result and result["rows"]: days[day]=result
        except Exception as e:
            state["status"]="error"
            # Only exception type, never request headers or API key.
            for day in upcoming: attempts[day]={"captured":iso(now),"reason":"provider_error","matched":0}
            print("Market request failed:",type(e).__name__)
    elif not upcoming: state["status"]="idle"
    for day,entry in days.items():
        for row in entry["rows"]: grade(row,data,games)
    state["updated"]=iso(now)
    temp=PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(state,ensure_ascii=False,allow_nan=False,separators=(",",":")))
    temp.replace(PATH)
    print("market-top-6.0",state["status"],{day:a["matched"] for day,a in attempts.items() if day in upcoming})
    return state
if __name__=="__main__": run()
