
# ==========================================
# 1. 필요한 라이브러리 불러오기
# ==========================================

import streamlit as st
import networkx as nx
import math
import time

from scipy.spatial import cKDTree
from bus_api import *


# ==========================================
# 2. 정류장 식별번호 연결
# ==========================================

def resolve_stop(row, stop_db, ars_db):

    # 노선 API의 정류장 ID
    node_id = row.get("nodeid", "")

    # 정류장 ID가 일치하는 경우
    if node_id in stop_db:
        return node_id

    # ARS 번호 비교
    ars = row.get("arsno", "")
    candidates = ars_db.get(ars, [])

    # ARS 번호가 유일하게 일치하는 경우
    if ars and len(candidates) == 1:
        return candidates[0]

    return None


# ==========================================
# 3. 배차간격 기반 추정 대기시간
# ==========================================

def estimated_wait(route):

    value = route.get("headwaynorm", "")

    try:

        interval = float(value)

        if interval > 0:
            return interval / 2

    except (ValueError, TypeError):
        pass

    return DEFAULT_WAIT


# ==========================================
# 4. 그래프 가중치 생성
# ==========================================

def edge_data(kind, minutes=0, walk=0, board=0, **extra):

    return {
        "kind": kind,
        "minutes": minutes,
        "walk": walk,
        "board": board,
        **extra
    }


# ==========================================
# 5. 전체 버스 네트워크 생성
# ==========================================

@st.cache_resource(ttl=86400, show_spinner=False)
def build_network():

    # 방향성을 가지는 그래프 생성
    graph = nx.DiGraph()

    # 전체 정류장 및 버스 노선 수집
    stops = get_all_stops()
    routes = get_all_routes()

    # 정류장 ID 기준 데이터 정리
    stop_db = {
        s["bstopid"]: s
        for s in stops
        if s.get("bstopid")
    }

    if not stop_db:
        raise ValueError(
            "전체 정류장 목록을 조회하지 못했습니다."
        )

    # ARS 번호 데이터베이스 생성
    ars_db = {}

    for sid, stop in stop_db.items():

        ars = stop.get("arsno", "")

        if ars:
            ars_db.setdefault(ars, []).append(sid)

        # 정류장 노드 생성
        graph.add_node(("stop", sid))

    # 진행률 표시
    progress = st.progress(0)

    errors = []
    unmatched = 0
    loaded_routes = 0

    # 모든 버스 노선에 대해 반복
    for i, (rid, info) in enumerate(routes.items()):

        progress.progress(
            (i + 1) / len(routes),
            text=f"버스 노선 수집 중: {i+1}/{len(routes)}"
        )

        # 노선별 정류장 조회
        try:
            rows = get_route(rid)

        except ValueError as e:
            errors.append(f"{rid}: {e}")
            continue

        # 정류장 순번별 데이터 정리
        ordered = {}

        for row in rows:

            # 교차로 데이터 제외
            if row.get("nodekn") == "0":
                continue

            idx = row.get("bstopidx", "")

            if not idx.isdigit():
                continue

            idx = int(idx)

            # 정류장 ID 연결
            sid = resolve_stop(
                row,
                stop_db,
                ars_db
            )

            if not sid:
                unmatched += 1
                continue

            ordered.setdefault(idx, sid)

        # 정류장 순번 정렬
        sequence = sorted(ordered.items())

        if len(sequence) < 2:
            continue

        loaded_routes += 1

        # 버스 번호 추출
        number = info.get("buslinenum") or rid

        # 평균 대기시간 계산
        wait = estimated_wait(info)

        previous = None

        # 정류장 순서대로 그래프 생성
        for idx, sid in sequence:

            stop_node = ("stop", sid)

            # 버스 탑승 상태 노드
            bus_node = ("bus", rid, idx, sid)

            # 버스 탑승 연결
            graph.add_edge(
                stop_node,
                bus_node,
                **edge_data(
                    "board",
                    minutes=wait,
                    board=1,
                    route=rid,
                    number=number
                )
            )

            # 버스 하차 연결
            graph.add_edge(
                bus_node,
                stop_node,
                **edge_data("alight")
            )

            # 이전 정류장에서 현재 정류장으로 이동
            if previous is not None:

                prev_node, prev_sid = previous

                a = coordinates(stop_db[prev_sid])
                b = coordinates(stop_db[sid])

                if a and b:

                    # 이동거리 추정
                    meters = (
                        distance_m(a, b)
                        * DISTANCE_FACTOR
                    )

                    # 이동시간 추정
                    minutes = (
                        meters / 1000
                        / BUS_SPEED * 60
                        + STOP_TIME
                    )

                else:

                    # 좌표가 없는 경우 임시 추정값
                    minutes = 2

                graph.add_edge(
                    prev_node,
                    bus_node,
                    **edge_data(
                        "ride",
                        minutes=minutes,
                        route=rid,
                        number=number
                    )
                )

            previous = (bus_node, sid)

        # 연속 API 호출 속도 제한
        time.sleep(0.1)

    progress.empty()

    if loaded_routes == 0:
        raise ValueError(
            "그래프에 연결된 버스 노선이 없습니다."
        )

    # ======================================
    # 6. 도보 환승 경로 추가
    # ======================================

    ids = []
    points = []

    # 유효한 GPS 좌표를 가진 정류장 추출
    for sid, stop in stop_db.items():

        coord = coordinates(stop)

        if coord:

            lat, lon = coord

            # 인접 정류장 탐색용 근사 평면좌표
            x = lon * 111320 * math.cos(math.radians(35))
            y = lat * 111320

            ids.append(sid)
            points.append([x, y])

    if points:

        # 인접 정류장 탐색 속도 향상
        tree = cKDTree(points)

        pairs = tree.query_pairs(
            MAX_WALK_DISTANCE * 1.1
        )

        for i, j in pairs:

            a = ids[i]
            b = ids[j]

            # 도보 이동거리 추정
            meters = distance_m(
                coordinates(stop_db[a]),
                coordinates(stop_db[b])
            ) * DISTANCE_FACTOR

            if meters > MAX_WALK_DISTANCE:
                continue

            # 도보 이동시간 계산
            minutes = meters / 1000 / WALK_SPEED * 60

            # 양방향 도보 이동 연결
            for start_id, end_id in [(a, b), (b, a)]:

                graph.add_edge(
                    ("stop", start_id),
                    ("stop", end_id),
                    **edge_data(
                        "walk",
                        minutes=minutes,
                        walk=meters
                    )
                )

    # 네트워크 구축 결과
    stats = {
        "전체 노선 응답 수": len(routes),
        "그래프에 연결된 노선 수": loaded_routes,
        "전체 정류장 수": len(stop_db),
        "연결되지 않은 정류장 레코드 수": unmatched,
        "노선 조회 실패": errors
    }

    return graph, stop_db, routes, stats


# ==========================================
# 7. 다익스트라 알고리즘
# ==========================================

def find_path(graph, start_id, end_id, mode):

    source = ("stop", start_id)
    target = ("stop", end_id)

    # 경로 탐색 기준에 따른 가중치
    def weight(u, v, data):

        minutes = data.get("minutes", 0)
        walk = data.get("walk", 0)
        board = data.get("board", 0)

        # 최단시간
        if mode == "최단시간":
            return minutes

        # 최소 환승
        if mode == "최소 환승":
            return board * 1000000 + minutes

        # 최소 도보
        if mode == "최소 도보":
            return walk * 1000000 + minutes

        return minutes

    # 최적 경로 탐색
    try:

        return nx.shortest_path(
            graph,
            source=source,
            target=target,
            weight=weight,
            method="dijkstra"
        )

    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return None


# ==========================================
# 8. 경로를 사용자 안내 정보로 변환
# ==========================================

def summarize_path(graph, path, stop_db):

    total_time = 0
    total_walk = 0
    board_count = 0

    steps = []
    legs = []

    current_leg = None

    for u, v in zip(path[:-1], path[1:]):

        data = graph[u][v]

        total_time += data["minutes"]
        total_walk += data["walk"]
        board_count += data["board"]

        kind = data["kind"]

        # 버스 탑승
        if kind == "board":

            sid = u[1]
            name = stop_db[sid].get("bstopnm", sid)

            steps.append(
                f"{name}에서 {data['number']}번 버스 탑승"
            )

            current_leg = {
                "route": data["route"],
                "number": data["number"],
                "boarding_stop": sid,
                "boarding_index": v[2],
                "wait": data["minutes"]
            }

        # 버스 하차
        elif kind == "alight":

            sid = v[1]
            name = stop_db[sid].get("bstopnm", sid)

            steps.append(f"{name}에서 하차")

            if current_leg:

                current_leg["alighting_stop"] = sid

                legs.append(current_leg)

                current_leg = None

        # 도보 이동
        elif kind == "walk":

            name1 = stop_db[u[1]].get("bstopnm", u[1])
            name2 = stop_db[v[1]].get("bstopnm", v[1])

            steps.append(
                f"{name1} → {name2}: "
                f"도보 약 {data['walk']:.0f}m"
            )

    # 최종 경로 정보 반환
    return {
        "time": total_time,
        "walk": total_walk,
        "transfers": max(0, board_count - 1),
        "boards": board_count,
        "steps": steps,
        "legs": legs,
        "path": path
    }