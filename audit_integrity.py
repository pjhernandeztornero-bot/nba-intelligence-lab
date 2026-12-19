"""Audit metadata only: identify superseded fixture keys using authoritative event IDs."""
def rescheduled_games(data):
    ids = data.get('event_ids', {})
    games = {'|'.join(g[:3]): g for g in data.get('games', []) if len(g) >= 5}
    finals = {}
    for key, g in games.items():
        event = ids.get(key)
        if event and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in g[3:5]):
            finals.setdefault(str(event), []).append(key)
    result = {}
    for key, g in games.items():
        if g[3] is not None or g[4] is not None or not ids.get(key):
            continue
        choices = [other for other in finals.get(str(ids[key]), []) if other != key and games[other][1:3] == g[1:3]]
        if len(choices) == 1:
            result[key] = choices[0]
    return result

def mark_rescheduled(row, new_key):
    # Never overwrite previously resolved outcomes or projections.
    if isinstance(row.get('hit'), bool) or row.get('status') == 'evaluated':
        return
    row.update(status='rescheduled', rescheduled_to=new_key, hit=None, actual=None)

def annotate_game_audit(out, data):
    aliases = rescheduled_games(data)
    for key, entry in out.get('games', {}).items():
        if key in aliases:
            entry['rescheduled_to'] = aliases[key]
            for field in ('rows', 'trends', 'players'):
                for row in entry.get(field, []):
                    mark_rescheduled(row, aliases[key])
    for entry in out.get('rankings', {}).values():
        for rows in entry.get('groups', {}).values():
            for row in rows:
                if row.get('game') in aliases:
                    mark_rescheduled(row, aliases[row['game']])
    for captures in out.get('ranking_history', {}).values():
        for entry in captures:
            for rows in entry.get('groups', {}).values():
                for row in rows:
                    if row.get('game') in aliases:
                        mark_rescheduled(row, aliases[row['game']])
