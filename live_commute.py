"""시간표 통학: 첫 승차 실시간 후보 비교 (이후 승차/주행은 추정)."""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import networkx as nx
import streamlit as st
from bus_api import call_api
from routing import summarize_path
from commute import MODES

MAX_LIVE_STOPS = 8             # 60초마다 조회할 최초 탑승 정류장 최대 수
NEAR_WALK_MIN = 12             # 대체 탑승 정류장까지의 추정 도보 탐색 범위
BOARD_BUFFER_MIN = 1           # 정류장 도착 후 승차 여유시간




def mode_weight(mode):
    def weight(u, v, d):
        t = d.get('minutes', 0)
        if mode == '최소 환승':
            return d.get('board', 0)*1000000 + t
        if mode == '최소 도보':
            return d.get('walk', 0)*1000000 + t
        return t
    return weight


def first_board(graph, path):
    elapsed = 0.0
    for u, v in zip(path[:-1], path[1:]):
        edge = graph[u][v]
        if edge['kind'] == 'board':
            return u[1], edge['route'], str(v[2]), elapsed, float(edge['minutes'])
        elapsed += edge['minutes']
    return None


def breakdown(graph, result, home_walk, campus_walk, inside):
    """경로 시간 총합을 구성요소별로 분리. 버스 없는 경로도 지원."""
    out = {'도보': float(home_walk+campus_walk), '버스 이동': 0.0,
           '버스 대기': 0.0, '건물 내부': float(inside)}
    for u, v in zip(result['path'][:-1], result['path'][1:]):
        edge = graph[u][v]
        label = {'walk':'도보','ride':'버스 이동','board':'버스 대기'}.get(edge['kind'])
        if label:
            out[label] += float(edge['minutes'])
    return out


def prepare_live_candidates(graph, db, start_id, end_id, baseline):
    """기존 3개 경로 + 가까운 정류장의 다른 첫 승차 노선 후보 생성.
    공유 캐시 그래프는 변경하지 않음. 후보는 검색 시 한 번 생성.
    """
    source, target = ('stop', start_id), ('stop', end_id)
    paths = {}
    def add(path):
        p = tuple(path)
        if p not in paths and len(set(p)) == len(p):
            paths[p] = summarize_path(graph, list(p), db)
    for item in baseline:
        add(item['result']['path'])
    if source == target or source not in graph or target not in graph:
        return list(paths.values()), []
    # 도보로 접근 가능한 첫 탑승 정류장; 기존 추천 경로 탑승 지점 우선 포함
    def walk_weight(u,v,d):
        return d['minutes'] if d['kind']=='walk' else None
    dist, prefix = nx.single_source_dijkstra(graph, source, cutoff=NEAR_WALK_MIN, weight=walk_weight)
    chosen = {}
    for item in baseline:
        path = item['result']['path']
        for i, (u,v) in enumerate(zip(path[:-1],path[1:])):
            if graph[u][v]['kind']=='board':
                chosen[u] = path[:i+1]
                break
    for node in sorted(dist, key=lambda n:(dist[n],n)):
        if len(chosen) >= MAX_LIVE_STOPS:
            break
        if any(d['kind']=='board' for d in graph[node].values()):
            chosen.setdefault(node,prefix[node])
    # 첫 승차를 강제한 뒤 각 추천 기준별 목적지까지의 최적 정적 경로 연결.
    # 실제 탑승 없이 즉시 하차하는 허위 승차 후보 제외.
    reverse = graph.reverse(copy=False)
    for mode in MODES:
        _, reverse_paths = nx.single_source_dijkstra(reverse,target,weight=mode_weight(mode))
        for stop, pre in chosen.items():
            for bus, board in graph[stop].items():
                if board['kind']!='board':
                    continue
                for next_bus, ride in graph[bus].items():
                    if ride['kind']!='ride' or next_bus not in reverse_paths:
                        continue
                    suffix = list(reversed(reverse_paths[next_bus]))
                    add(list(pre)+[bus]+suffix)
    return list(paths.values()), [n[1] for n in chosen]


def _fetch_one(sid):
    try:
        rows, _ = call_api('stopArrByBstopid', bstopid=sid)
        return sid, {'rows':rows,'received_at':time.time(),'error':None}
    except ValueError as exc:
        # 공공데이터 API의 결과 없음 응답은 통신 장애와 구분
        error = None if 'API 오류 03' in str(exc) else str(exc)
        return sid, {'rows':[],'received_at':time.time(),'error':error}
    except Exception:
        return sid, {'rows':[],'received_at':time.time(),'error':'실시간 조회 실패'}


@st.cache_data(ttl=55, show_spinner=False)
def fetch_snapshots(stop_ids):
    """한 번의 갱신에서 동일 정류장의 정보를 중복 요청하지 않음."""
    ids = tuple(dict.fromkeys(stop_ids))
    if not ids:
        return {}
    with ThreadPoolExecutor(max_workers=min(4,len(ids))) as pool:
        return dict(pool.map(_fetch_one, ids))


def matching_rows(snapshot, route, index):
    return [row for row in snapshot.get('rows',[]) if str(row.get('lineid'))==str(route)
            and str(row.get('bstopidx'))==str(index)]


def arrival_seconds(raw, received_at, epoch):
    """원본 API 분 단위 값에서 경과 시간을 차감한 표시용 초 단위 추정."""
    text = str(raw if raw is not None else '').strip()
    if not text.isdigit():
        return None
    minutes = int(text)
    if minutes > 180:  # 비정상적으로 큰 값은 카운트다운하지 않음
        return None
    return minutes*60 - max(0,epoch-received_at)


def countdown_color(seconds):
    return '#15803d' if seconds>=300 else '#c2410c' if seconds>120 else '#b91c1c'


def evaluate_candidate(graph, result, snapshots, epoch, home_walk, campus_walk, inside):
    parts = breakdown(graph,result,home_walk,campus_walk,inside)
    first = first_board(graph,result['path'])
    basis = '도보 전용 · 버스 대기 없음'
    confirmed = True
    chosen_arrival = None
    if first:
        sid, rid, idx, elapsed, avg_wait = first
        snapshot = snapshots.get(sid,{})
        ready = (home_walk+elapsed+BOARD_BUFFER_MIN)*60
        values = []
        for row in matching_rows(snapshot,rid,idx):
            for field in ('min1','min2'):
                seconds = arrival_seconds(row.get(field),snapshot['received_at'],epoch)
                if seconds is not None and seconds>=ready:
                    values.append(seconds)
        if values:
            chosen_arrival = min(values)
            wait = max(0,chosen_arrival/60-home_walk-elapsed)
            parts['버스 대기'] += wait-avg_wait
            basis = '첫 버스 실시간 반영 · 주행/후속 환승 추정'
        else:
            confirmed = False
            basis = '탑승 가능 차량 미확인 · 평균 대기 추정'
            if snapshot.get('error'):
                basis = 'API 조회 실패 · 평균 대기 추정'
    return dict(result=result, parts=parts, total=sum(parts.values()), basis=basis,
                confirmed=confirmed, first=first, chosen_arrival=chosen_arrival)


def rank_live(graph, candidates, snapshots, now, deadline, home_walk, campus_walk, inside, buffer, preference):
    epoch=now.timestamp()
    evaluated=[evaluate_candidate(graph,r,snapshots,epoch,home_walk,campus_walk,inside) for r in candidates]
    if not evaluated:
        return None, []
    def mode_key(mode,c):
        r=c['result']
        tie=(c['total'], not c['confirmed'],r['boards'],r['walk'])
        if mode=='최소 환승': return (r['boards'],)+tie
        if mode=='최소 도보': return (r['walk'],)+tie
        return tie
    options=[]
    for mode in MODES:
        item=dict(min(evaluated,key=lambda c:mode_key(mode,c)),mode=mode)
        item['eta']=now+timedelta(minutes=item['total'])
        item['margin']=(deadline-item['eta']).total_seconds()/60
        options.append(item)
    feasible=[o for o in options if o['margin']>=buffer]
    preferred=next((o for o in feasible if o['mode']==preference),None)
    best=preferred or min(feasible or options,key=lambda o:(o['total'],not o['confirmed']))
    return best,options
