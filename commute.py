from datetime import datetime, timedelta
from routing import find_path, summarize_path
from bus_api import get_arrivals

MODES = ['최단시간','최소 환승','최소 도보']

def recommend(graph, stop_db, start_id, end_id, deadline, now, home_walk, campus_walk, inside, buffer, preference):
    candidates = []
    for mode in MODES:
        path = find_path(graph, start_id, end_id, mode)
        if path is None:
            continue
        result = summarize_path(graph, path, stop_db)
        total = result['time'] + home_walk + campus_walk + inside
        candidates.append(dict(mode=mode, result=result, total=total,
            depart=deadline-timedelta(minutes=total+buffer),
            margin=(deadline-now).total_seconds()/60-total))
    if not candidates:
        return None, []
    feasible = [c for c in candidates if c['margin'] >= buffer]
    preferred = next((c for c in feasible if c['mode']==preference), None)
    return preferred or min(feasible or candidates, key=lambda c:c['total']), candidates

def live_estimate(graph, result, home_walk):
    # 첫 승차 이전의 도보 시간을 포함하여 탈 수 있는 버스를 선택.
    # 이후 환승은 기존 평균 대기시간 유지.
    elapsed = float(home_walk)
    for u,v in zip(result['path'][:-1],result['path'][1:]):
        edge = graph[u][v]
        if edge['kind'] != 'board':
            elapsed += edge['minutes']
            continue
        try:
            rows = get_arrivals(u[1])
            values = []
            for row in rows:
                if row.get('lineid') != edge['route'] or row.get('bstopidx') != str(v[2]):
                    continue
                for k in ['min1','min2']:
                    raw = str(row.get(k,'')).strip()
                    if raw.isdigit() and int(raw) >= elapsed + 1:
                        values.append(int(raw))
            if values:
                wait = min(values)-elapsed
                return result['time']-edge['minutes']+wait, '첫 버스 실시간 반영 (이후 환승은 추정)'
        except Exception:
            pass
        return result['time'], '탑승 가능한 실시간 차량 미확인 · 평균 대기시간 사용'
    return result['time'], '도보 경로'
