
# ==========================================
# 1. 필요한 라이브러리 불러오기
# ==========================================

import folium
import pandas as pd

from html import escape
from bus_api import *


# ==========================================
# 2. 실시간 버스 도착 예정시간 조회
# ==========================================

def collect_arrivals(result, stop_db):

    arrival_table = []
    raw_data = {}
    errors = []

    # 경로에 포함된 각 탑승 정류장 조회
    for leg in result["legs"]:

        sid = leg["boarding_stop"]
        rid = leg["route"]

        name = stop_db[sid].get("bstopnm", sid)

        try:

            arrivals = get_arrivals(sid)

            # API 원본 데이터 저장
            raw_data[sid] = arrivals

            # 노선 ID와 정류장 순번 비교
            matched = [
                bus for bus in arrivals
                if bus.get("lineid") == rid
                and bus.get("bstopidx") == str(
                    leg["boarding_index"]
                )
            ]

            if matched:

                for bus in matched:

                    arrival_table.append({
                        "탑승 정류장": name,
                        "버스 번호": leg["number"],
                        "앞차 도착": format_time(
                            bus.get("min1")
                        ),
                        "남은 정류장": bus.get(
                            "station1", "-"
                        ),
                        "뒷차 도착": format_time(
                            bus.get("min2")
                        )
                    })

            else:

                arrival_table.append({
                    "탑승 정류장": name,
                    "버스 번호": leg["number"],
                    "앞차 도착": "정보 없음",
                    "남은 정류장": "-",
                    "뒷차 도착": "정보 없음"
                })

        except ValueError as e:

            errors.append(f"{name}: {e}")

    return pd.DataFrame(arrival_table), raw_data, errors


# ==========================================
# 3. 이동 경로 지도 생성
# ==========================================

def create_route_map(graph, result, stop_db, include_live=True):

    # 출발 및 도착 정류장 ID
    first_id = result["path"][0][1]
    last_id = result["path"][-1][1]

    # 출발 및 도착 정류장 GPS 좌표
    first_coord = coordinates(stop_db[first_id])
    last_coord = coordinates(stop_db[last_id])

    # 지도 생성
    m = folium.Map(
        location=first_coord or [35.1796, 129.0756],
        zoom_start=13,
        control_scale=True
    )

    map_points = []

    # 출발지 표시
    if first_coord:

        folium.Marker(
            first_coord,
            popup=escape(
                stop_db[first_id].get("bstopnm", "")
            ),
            icon=folium.Icon(
                color="blue",
                icon="play"
            )
        ).add_to(m)

        map_points.append(first_coord)

    # 목적지 표시
    if last_coord:

        folium.Marker(
            last_coord,
            popup=escape(
                stop_db[last_id].get("bstopnm", "")
            ),
            icon=folium.Icon(
                color="red",
                icon="flag"
            )
        ).add_to(m)

        map_points.append(last_coord)

    # 버스 노선별 색상
    colors = [
        "blue",
        "purple",
        "orange",
        "darkred",
        "cadetblue"
    ]

    route_colors = {}

    # 그래프 노드에서 정류장 ID 추출
    def node_stop(node):

        if node[0] == "stop":
            return node[1]

        return node[3]

    # 탐색된 경로를 지도에 표시
    for u, v in zip(
        result["path"][:-1],
        result["path"][1:]
    ):

        data = graph[u][v]

        if data["kind"] not in ["ride", "walk"]:
            continue

        a = coordinates(stop_db[node_stop(u)])
        b = coordinates(stop_db[node_stop(v)])

        if not a or not b:
            continue

        # 도보 경로 표시
        if data["kind"] == "walk":

            folium.PolyLine(
                [a, b],
                color="gray",
                weight=4,
                dash_array="6, 8",
                tooltip="추정 도보 경로"
            ).add_to(m)

        # 버스 이동 경로 표시
        else:

            rid = data["route"]

            if rid not in route_colors:

                route_colors[rid] = colors[
                    len(route_colors) % len(colors)
                ]

            folium.PolyLine(
                [a, b],
                color=route_colors[rid],
                weight=5,
                tooltip=escape(
                    f"{data['number']}번 버스"
                )
            ).add_to(m)

        map_points.extend([a, b])

    # ======================================
    # 4. 환승 정류장 표시
    # ======================================

    for leg in result["legs"][1:]:

        sid = leg["boarding_stop"]
        coord = coordinates(stop_db[sid])

        if coord:

            folium.Marker(
                coord,
                popup=escape(
                    "환승: "
                    + stop_db[sid].get("bstopnm", sid)
                ),
                icon=folium.Icon(
                    color="orange",
                    icon="exchange",
                    prefix="fa"
                )
            ).add_to(m)

    # 예상 경로 지도에 탑승·하차 및 중간 정류장 표시
    if not include_live:
        for sid in dict.fromkeys(node_stop(node) for node in result["path"]):
            coord = coordinates(stop_db.get(sid, {}))
            if coord and sid not in (first_id, last_id):
                folium.CircleMarker(
                    coord, radius=3, color="#475569", fill=True,
                    fill_opacity=0.8,
                    tooltip=escape(stop_label(stop_db[sid]))
                ).add_to(m)
        for leg in result["legs"]:
            for field, action, color in [("boarding_stop", "탑승", "green"),
                                         ("alighting_stop", "하차", "purple")]:
                sid = leg.get(field)
                # 출발·도착 마커와 겹치지 않도록 중간 정류장만 표시
                if sid in (first_id, last_id):
                    continue
                coord = coordinates(stop_db.get(sid, {}))
                if coord:
                    folium.Marker(
                        coord,
                        tooltip=escape(f"{leg['number']}번 {action}: {stop_label(stop_db[sid])}"),
                        icon=folium.Icon(color=color, icon="bus", prefix="fa")
                    ).add_to(m)

    # ======================================
    # 5. 실시간 버스 GPS 위치 표시
    # ======================================

    location_table = []
    raw_data = {}
    errors = []
    seen = set()

    # 추천 경로에 포함된 버스 노선
    selected_routes = {
        leg["route"]: leg["number"]
        for leg in result["legs"]
    }

    # 예상 경로 지도에서는 실시간 차량 API를 호출하지 않음
    if not include_live:
        selected_routes = {}

    for rid, number in selected_routes.items():

        try:

            vehicles = get_route(rid)

            raw_data[rid] = vehicles

        except ValueError as e:

            errors.append(str(e))
            continue

        for vehicle in vehicles:

            car = vehicle.get("carno", "")

            if not car:
                continue

            if (rid, car) in seen:
                continue

            # 실시간 GPS 좌표 추출
            try:

                lat = float(vehicle.get("lat", ""))
                lon = float(vehicle.get("lin", ""))

            except (ValueError, TypeError):
                continue

            # 유효하지 않은 GPS 좌표 제외
            if not (
                34 < lat < 36
                and 128 < lon < 130
            ):
                continue

            seen.add((rid, car))

            gps_time = vehicle.get("gpsym", "")

            # 실시간 버스 위치 표시
            folium.Marker(
                [lat, lon],
                tooltip=escape(f"{number}번 버스"),
                popup=escape(
                    f"차량번호: {car} / "
                    f"GPS 시간: {gps_time}"
                ),
                icon=folium.Icon(
                    color="green",
                    icon="bus",
                    prefix="fa"
                )
            ).add_to(m)

            # 실시간 버스 위치 정보 저장
            location_table.append({
                "버스 번호": number,
                "차량번호": car,
                "관련 정류장": vehicle.get(
                    "bstopnm", "-"
                ),
                "운행 방향": vehicle.get(
                    "direction", "-"
                ),
                "GPS 시간": gps_time,
                "위도": lat,
                "경도": lon
            })

    # 이동 경로를 중심으로 지도 범위 조정
    if len(map_points) >= 2:

        m.fit_bounds(map_points)

    return (
        m,
        pd.DataFrame(location_table),
        raw_data,
        errors
    )