
# ==========================================
# 1. 필요한 라이브러리 불러오기
# ==========================================

import streamlit as st

from streamlit_folium import st_folium
from datetime import datetime
from zoneinfo import ZoneInfo

from bus_api import *
from routing import *
from stop_preview import *
from live_info import *


# ==========================================
# 2. Streamlit 기본 설정
# ==========================================

# API 인증키 확인
if not API_KEY:

    st.error("API 인증키가 설정되지 않았습니다.")
    st.stop()


# ==========================================
# 3. 기본 화면 구성
# ==========================================

st.title("🚌 AI 스마트 대중교통")

st.write(
    "부산 버스 최적 경로 및 실시간 위치·도착정보"
)

# API 원본 데이터 확인 기능
debug_mode = st.checkbox(
    "API 원본 데이터 확인"
)

# 경로 탐색 기준 선택
mode = st.radio(
    "경로 추천 기준",
    ["최단시간", "최소 환승", "최소 도보"],
    horizontal=True
)

st.caption(
    "이동시간과 도보 거리는 추정값이며 "
    "실시간 도착정보와 구분됩니다."
)


# ==========================================
# 4. 출발지 및 목적지 입력
# ==========================================

col1, col2 = st.columns(2)

with col1:

    start = st.text_input(
        "출발지",
        placeholder="예: 부산대역"
    )

with col2:

    destination = st.text_input(
        "목적지",
        placeholder="예: 부산시청"
    )


# ==========================================
# 5. 검색 결과 초기화 함수
# ==========================================

def reset_search():

    for key in [
        "start_stops",
        "end_stops",
        "start_selection",
        "end_selection",
        "search_errors",
        "result",
        "selection",
        "preview_selection",
        "location_confirmed"
    ]:

        st.session_state.pop(key, None)


# 현재 입력값 저장
current_query = (
    start.strip(),
    destination.strip()
)

# 입력값이 변경되면 이전 결과 초기화
if st.session_state.get("searched_query") != current_query:

    reset_search()


# ==========================================
# 6. 출발 및 도착 정류장 검색
# ==========================================

if st.button(
    "정류장 검색",
    use_container_width=True
):

    # 이전 검색 결과 초기화
    reset_search()

    # 현재 검색 조건 저장
    st.session_state["searched_query"] = current_query

    # 오류 메시지 저장 리스트
    errors = []

    with st.spinner("정류장을 검색하고 있습니다."):

        # 출발 정류장 존재 여부 확인
        start_stops, start_error = validate_stop(
            start,
            "출발지"
        )

        # 도착 정류장 존재 여부 확인
        end_stops, end_error = validate_stop(
            destination,
            "목적지"
        )

    # 검색 결과 저장
    st.session_state["start_stops"] = start_stops
    st.session_state["end_stops"] = end_stops

    # 출발지 오류 저장
    if start_error:
        errors.append(start_error)

    # 목적지 오류 저장
    if end_error:
        errors.append(end_error)

    st.session_state["search_errors"] = errors


# ==========================================
# 7. 존재하지 않는 정류장 안내
# ==========================================

for message in st.session_state.get("search_errors", []):

    st.error(message)


# 정류장 검색 결과 불러오기
start_stops = st.session_state.get("start_stops", [])
end_stops = st.session_state.get("end_stops", [])

# API 원본 데이터 확인
if debug_mode:

    with st.expander("정류장 API 응답"):

        st.json({
            "출발지": start_stops,
            "목적지": end_stops
        })


# ==========================================
# 8. 출발 및 도착 정류장 선택
# ==========================================

start_id = None
end_id = None

start_map = None
end_map = None

# 출발지 또는 목적지 검색 결과가 있는 경우
if start_stops or end_stops:

    st.subheader("정류장 선택 및 위치 확인")

    st.caption(
        "지도에서 실제 정류장 위치를 확인한 후 "
        "경로를 탐색하세요."
    )

    col1, col2 = st.columns(2)

    # ======================================
    # 9. 출발 정류장 선택 및 지도 표시
    # ======================================

    with col1:

        st.markdown("### 출발 정류장")

        if start_stops:

            # 정류장 ID 기준 선택 목록 생성
            start_options = {
                s["bstopid"]: s
                for s in start_stops
            }

            # 출발 정류장 선택
            start_id = st.selectbox(
                "출발 정류장 선택",
                list(start_options),
                format_func=lambda sid: stop_label(
                    start_options[sid]
                ),
                key="start_selection"
            )

            # 출발지 위치 지도 생성
            start_map = create_preview_map(
                start_stops,
                start_id,
                "blue"
            )

            # 출발지 위치 지도 출력
            if start_map is not None:

                st_folium(
                    start_map,
                    height=350,
                    use_container_width=True,
                    returned_objects=[],
                    key=f"start_preview_{start_id}"
                )

                st.caption("🔵 현재 선택한 출발 정류장")

            else:

                st.warning(
                    "출발 정류장의 GPS 좌표가 없습니다."
                )

        else:

            st.info("검색된 출발 정류장이 없습니다.")

    # ======================================
    # 10. 도착 정류장 선택 및 지도 표시
    # ======================================

    with col2:

        st.markdown("### 도착 정류장")

        if end_stops:

            # 정류장 ID 기준 선택 목록 생성
            end_options = {
                s["bstopid"]: s
                for s in end_stops
            }

            # 도착 정류장 선택
            end_id = st.selectbox(
                "도착 정류장 선택",
                list(end_options),
                format_func=lambda sid: stop_label(
                    end_options[sid]
                ),
                key="end_selection"
            )

            # 목적지 위치 지도 생성
            end_map = create_preview_map(
                end_stops,
                end_id,
                "red"
            )

            # 목적지 위치 지도 출력
            if end_map is not None:

                st_folium(
                    end_map,
                    height=350,
                    use_container_width=True,
                    returned_objects=[],
                    key=f"end_preview_{end_id}"
                )

                st.caption("🔴 현재 선택한 도착 정류장")

            else:

                st.warning(
                    "도착 정류장의 GPS 좌표가 없습니다."
                )

        else:

            st.info("검색된 도착 정류장이 없습니다.")

    st.caption(
        "회색 마커는 검색된 다른 후보 정류장입니다."
    )


# ==========================================
# 11. 정류장 위치 확인
# ==========================================

if start_id and end_id:

    # 선택한 정류장 이름
    start_name = start_options[start_id].get("bstopnm")
    end_name = end_options[end_id].get("bstopnm")

    st.write(f"**{start_name} → {end_name}**")

    # 현재 정류장 선택 조건
    preview_selection = (start_id, end_id)

    # 선택한 정류장이 변경되면 확인 상태 초기화
    if st.session_state.get(
        "preview_selection"
    ) != preview_selection:

        st.session_state["location_confirmed"] = False

        st.session_state["preview_selection"] = (
            preview_selection
        )

    # 지도 생성 가능 여부
    preview_available = (
        start_map is not None
        and end_map is not None
    )

    # 지도에서 위치 확인
    location_confirmed = st.checkbox(
        "지도에서 출발지와 목적지 위치를 확인했습니다.",
        key="location_confirmed",
        disabled=not preview_available
    )

    # 현재 경로 탐색 조건
    selection = (start_id, end_id, mode)

    # 선택 조건 변경 시 이전 경로 삭제
    if st.session_state.get("selection") != selection:

        st.session_state.pop("result", None)


    # ======================================
    # 12. 최적 경로 탐색
    # ======================================

    if st.button(
        "최적 경로 탐색",
        use_container_width=True,
        type="primary",
        disabled=not (
            location_confirmed
            and preview_available
        )
    ):

        # 이전 경로 결과 초기화
        st.session_state.pop("result", None)

        # 출발지와 목적지가 동일한 경우
        if start_id == end_id:

            st.warning(
                "출발지와 목적지가 동일합니다."
            )

        else:

            try:

                # 전체 버스 네트워크 생성
                with st.spinner(
                    "버스 네트워크를 구성합니다."
                ):

                    graph, stop_db, routes, stats = (
                        build_network()
                    )

                # 다익스트라 알고리즘 경로 탐색
                path = find_path(
                    graph,
                    start_id,
                    end_id,
                    mode
                )

                # 경로가 존재하지 않는 경우
                if path is None:

                    st.warning(
                        "수집된 노선에서 경로를 "
                        "찾지 못했습니다."
                    )

                    if debug_mode:
                        st.json(stats)

                else:

                    # 경로를 사용자 안내 정보로 변환
                    result = summarize_path(
                        graph,
                        path,
                        stop_db
                    )

                    # 경로 탐색 결과 저장
                    st.session_state["result"] = result

                    st.session_state["selection"] = (
                        selection
                    )

            except ValueError as e:

                st.error(str(e))


# ==========================================
# 13. 최적 경로 결과 출력
# ==========================================

result = st.session_state.get("result")

if result:

    graph, stop_db, routes, stats = build_network()

    st.divider()

    st.subheader("① 추천 이동 경로")

    col1, col2, col3 = st.columns(3)

    # 추정 소요시간
    col1.metric(
        "추정 소요시간",
        f"{result['time']:.0f}분"
    )

    # 환승 횟수
    col2.metric(
        "환승 횟수",
        f"{result['transfers']}회"
    )

    # 도보 거리
    col3.metric(
        "추정 도보 거리",
        f"{result['walk']:.0f}m"
    )

    # 이용하는 버스 번호
    numbers = [
        leg["number"]
        for leg in result["legs"]
    ]

    if numbers:

        st.success(
            " → ".join(
                f"{n}번 버스"
                for n in numbers
            )
        )

    else:

        st.info(
            "버스 탑승 없이 도보로 연결되는 경로입니다."
        )

    # 상세 이동 과정
    for i, step in enumerate(result["steps"], 1):

        st.write(f"{i}. {step}")

    # 네트워크 구축 상태 확인
    if (
        stats["노선 조회 실패"]
        or stats["연결되지 않은 정류장 레코드 수"]
    ):

        st.warning(
            "일부 노선 또는 정류장이 연결되지 않아 "
            "탐색 결과가 불완전할 수 있습니다."
        )

    # 네트워크 원본 정보 출력
    if debug_mode:

        with st.expander("버스 네트워크 구축 결과"):

            st.json(stats)


    # ======================================
    # 14. 실시간 정보 60초 자동 갱신
    # ======================================

    @st.fragment(run_every="60s")
    def show_live_information():

        st.subheader("② 실시간 버스 도착 예정시간")

        # 실시간 도착정보 조회
        arrival_df, arrival_raw, arrival_errors = (
            collect_arrivals(
                result,
                stop_db
            )
        )

        # 실시간 도착정보 표 출력
        if not arrival_df.empty:

            st.dataframe(
                arrival_df,
                hide_index=True,
                use_container_width=True
            )

        else:

            st.info("조회된 버스 도착정보가 없습니다.")

        # API 오류 안내
        for error in arrival_errors:

            st.warning(error)

        # API 원본 정보 출력
        if debug_mode:

            with st.expander("도착정보 API 원본"):

                st.json(arrival_raw)

        st.caption(
            "현재 시점 기준 도착정보이며 "
            "미래 환승 시점의 도착시간은 아닙니다."
        )


        # ==================================
        # 15. 이동 경로 및 실시간 위치 지도
        # ==================================

        st.subheader("③ 이동 경로 및 실시간 버스 위치")

        # 이동 경로 지도 생성
        m, location_df, location_raw, location_errors = (
            create_route_map(
                graph,
                result,
                stop_db
            )
        )

        # 지도 출력
        st_folium(
            m,
            height=550,
            use_container_width=True,
            returned_objects=[],
            key="live_route_map"
        )

        # 지도 색상 안내
        st.caption(
            "🔵 출발지 | 🔴 목적지 | "
            "🟠 환승 | 🟢 실시간 버스"
        )

        st.caption(
            "지도 선은 정류장 좌표를 연결한 "
            "개략적인 경로입니다."
        )

        # 실시간 버스 위치 표
        if not location_df.empty:

            st.dataframe(
                location_df,
                hide_index=True,
                use_container_width=True
            )

        else:

            st.info(
                "현재 조회된 차량 GPS 정보가 없습니다."
            )

        # API 오류 안내
        for error in location_errors:

            st.warning(error)

        # API 원본 정보 출력
        if debug_mode:

            with st.expander("실시간 위치 API 원본"):

                st.json(location_raw)

        # 현재 조회시간 출력
        now = datetime.now(
            ZoneInfo("Asia/Seoul")
        )

        st.caption(
            "조회 시각: "
            + now.strftime("%Y-%m-%d %H:%M:%S")
        )

        st.caption("60초마다 실시간 정보 자동 갱신")

    # 실시간 정보 출력 함수 실행
    show_live_information()