
# ==========================================
# 1. 필요한 라이브러리 불러오기
# ==========================================

import streamlit as st
import requests
import os
import math
import xml.etree.ElementTree as ET


# ==========================================
# 2. API 인증키 및 기본 주소 설정
# ==========================================

API_KEY = os.getenv("BUS_API_KEY")

# Streamlit Cloud 배포 시 Secrets 사용
if not API_KEY:
    try:
        API_KEY = st.secrets.get("BUS_API_KEY")
    except FileNotFoundError:
        API_KEY = None

BASE_URL = "https://apis.data.go.kr/6260000/BusanBIMS"


# ==========================================
# 3. 경로 탐색에 사용하는 기본 가정
# ==========================================

BUS_SPEED = 20             # 버스 평균속도(km/h)
WALK_SPEED = 4             # 보행 평균속도(km/h)
STOP_TIME = 0.5            # 정류장 정차시간(분)
DEFAULT_WAIT = 5           # 기본 대기시간(분)
MAX_WALK_DISTANCE = 300    # 최대 도보 환승 거리(m)
DISTANCE_FACTOR = 1.3      # 이동거리 추정계수


# ==========================================
# 4. 공통 API 호출 함수
# ==========================================

def call_api(endpoint, **kwargs):

    # 인증키 확인
    if not API_KEY:
        raise ValueError("API 인증키가 설정되지 않았습니다.")

    # API 요청 주소 생성
    url = f"{BASE_URL}/{endpoint}"

    # API 요청변수 설정
    params = {"serviceKey": API_KEY}
    params.update(kwargs)

    # API 서버에 데이터 요청
    try:
        response = requests.get(
            url,
            params=params,
            timeout=20
        )

    except requests.RequestException:
        raise ValueError(
            f"{endpoint}: 서버 연결 실패"
        ) from None

    # HTTP 오류 확인
    if response.status_code != 200:
        raise ValueError(
            f"{endpoint}: HTTP 오류 {response.status_code}"
        )

    # XML 응답 분석
    try:
        root = ET.fromstring(response.content)

    except ET.ParseError:
        raise ValueError("XML 응답 분석 실패")

    # API 응답코드 확인
    code = (
        root.findtext(".//resultCode")
        or root.findtext(".//returnReasonCode")
    )

    message = (
        root.findtext(".//resultMsg")
        or root.findtext(".//returnAuthMsg")
        or ""
    )

    # 정류장 검색 결과가 없는 경우
    if endpoint == "busStopList" and code == "03":
        return [], "0"

    # 기타 API 오류 처리
    if code != "00":
        raise ValueError(
            f"{endpoint}: API 오류 {code} / {message}"
        )

    # XML 데이터를 딕셔너리 리스트로 변환
    items = [
        {
            child.tag: (child.text or "").strip()
            for child in item
        }
        for item in root.findall(".//item")
    ]

    # 전체 데이터 개수 확인
    total = root.findtext(".//totalCount")

    return items, total


# ==========================================
# 5. 정류장 검색 함수
# ==========================================

@st.cache_data(ttl=3600, show_spinner=False)
def search_stop(name):

    results = []
    page = 1

    # 페이지별 정류장 데이터 수집
    while True:

        items, total = call_api(
            "busStopList",
            bstopnm=name,
            pageNo=page,
            numOfRows=100
        )

        results.extend(items)

        if not items:
            break

        if total and total.isdigit():

            if len(results) >= int(total):
                break

        elif len(items) < 100:
            break

        page += 1

        # 비정상적인 반복 호출 방지
        if page > 100:
            break

    return results


# ==========================================
# 6. 전체 정류장 데이터 수집
# ==========================================

@st.cache_data(ttl=86400, show_spinner=False)
def get_all_stops():

    return search_stop("")


# ==========================================
# 7. 전체 버스 노선 정보 조회
# ==========================================

@st.cache_data(ttl=86400, show_spinner=False)
def get_all_routes():

    items, _ = call_api("busInfo")

    # 노선 ID를 기준으로 정리
    routes = {
        item["lineid"]: item
        for item in items
        if item.get("lineid")
    }

    if not routes:
        raise ValueError(
            "전체 노선 목록을 조회하지 못했습니다."
        )

    return routes


# ==========================================
# 8. 노선 정류장 및 실시간 위치 조회
# ==========================================

@st.cache_data(ttl=60, show_spinner=False)
def get_route(route_id):

    items, _ = call_api(
        "busInfoByRouteId",
        lineid=route_id
    )

    return items


# ==========================================
# 9. 정류장 도착정보 조회
# ==========================================

@st.cache_data(ttl=60, show_spinner=False)
def get_arrivals(stop_id):

    items, _ = call_api(
        "stopArrByBstopid",
        bstopid=stop_id
    )

    return items


# ==========================================
# 10. 정류장 GPS 좌표 추출
# ==========================================

def coordinates(stop):

    try:

        lat = float(stop.get("gpsy", ""))
        lon = float(stop.get("gpsx", ""))

        # 부산 및 인근 지역 좌표 확인
        if 34 < lat < 36 and 128 < lon < 130:
            return lat, lon

    except (ValueError, TypeError):
        pass

    return None


# ==========================================
# 11. 두 좌표 사이의 거리 계산
# ==========================================

def distance_m(a, b):

    # 위도와 경도를 라디안으로 변환
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)

    dlat = lat2 - lat1
    dlon = lon2 - lon1

    # 하버사인 공식
    h = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1)
        * math.cos(lat2)
        * math.sin(dlon / 2) ** 2
    )

    h = min(1, max(0, h))

    # 거리(m) 반환
    return 6371000 * 2 * math.asin(math.sqrt(h))


# ==========================================
# 12. 정류장 이름 및 식별번호 표시
# ==========================================

def stop_label(stop):

    name = stop.get("bstopnm", "이름 없음")
    sid = stop.get("bstopid", "")
    ars = stop.get("arsno", "")

    if ars:
        return f"{name} (ARS: {ars})"

    return f"{name} (ID: {sid})"


# ==========================================
# 13. 도착 예정시간 표시
# ==========================================

def format_time(value):

    if value is None or value == "":
        return "정보 없음"

    if str(value).isdigit():
        return f"{value}분"

    return str(value)