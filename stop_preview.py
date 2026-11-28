
# ==========================================
# 1. 필요한 라이브러리 불러오기
# ==========================================

import folium

from html import escape
from bus_api import search_stop, coordinates, stop_label


# ==========================================
# 2. 정류장 존재 여부 확인
# ==========================================

def validate_stop(name, label):

    # 입력값 앞뒤 공백 제거
    name = name.strip()

    # 정류장 이름이 입력되지 않은 경우
    if not name:

        return [], f"{label} 이름을 입력하세요."

    try:

        # 부산 버스 API에서 정류장 검색
        rows = search_stop(name)

        # 검색 결과가 존재하지 않는 경우
        if not rows:

            return [], (
                f"{label} '{name}': "
                "존재하지 않는 역입니다."
            )

        # 정류장 식별번호가 존재하는 데이터만 추출
        valid_rows = [
            row for row in rows
            if row.get("bstopid")
        ]

        # 유효한 정류장 정보가 없는 경우
        if not valid_rows:

            return [], (
                f"{label}: 유효한 정류장 정보가 없습니다."
            )

        # 중복 정류장 데이터 제거
        unique_rows = {
            row["bstopid"]: row
            for row in valid_rows
        }

        return list(unique_rows.values()), None

    # API 서버 오류 처리
    except ValueError as e:

        return [], f"{label} 정류장 조회 실패: {e}"


# ==========================================
# 3. 정류장 위치 미리보기 지도 생성
# ==========================================

def create_preview_map(stops, selected_id, color):

    # 현재 선택한 정류장 정보 추출
    selected_stop = next(
        (
            stop for stop in stops
            if stop.get("bstopid") == selected_id
        ),
        None
    )

    if selected_stop is None:
        return None

    # 현재 선택한 정류장 GPS 좌표
    selected_coord = coordinates(selected_stop)

    if selected_coord is None:
        return None

    # 선택한 정류장을 중심으로 지도 생성
    m = folium.Map(
        location=selected_coord,
        zoom_start=17,
        control_scale=True
    )

    # 검색된 다른 후보 정류장 표시
    for stop in stops:

        sid = stop.get("bstopid")
        coord = coordinates(stop)

        # GPS 좌표가 없는 정류장 제외
        if coord is None:
            continue

        # 현재 선택한 정류장은 나중에 표시
        if sid == selected_id:
            continue

        # 다른 후보 정류장은 회색으로 표시
        folium.Marker(
            location=coord,
            tooltip=escape(stop_label(stop)),
            popup=escape(stop_label(stop)),
            icon=folium.Icon(
                color="gray",
                icon="bus",
                prefix="fa"
            )
        ).add_to(m)

    # 현재 선택한 정류장 표시
    folium.Marker(
        location=selected_coord,
        tooltip=escape(stop_label(selected_stop)),
        popup=escape(stop_label(selected_stop)),
        icon=folium.Icon(
            color=color,
            icon="bus",
            prefix="fa"
        )
    ).add_to(m)

    # 현재 선택한 정류장 주변 강조
    folium.Circle(
        location=selected_coord,
        radius=50,
        color=color,
        fill=True,
        fill_opacity=0.12
    ).add_to(m)

    return m