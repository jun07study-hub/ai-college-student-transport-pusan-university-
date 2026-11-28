import streamlit as st
import pandas as pd
import json
from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo
from bus_api import search_stop, stop_label
from routing import build_network
from live_info import collect_arrivals, create_route_map
from stop_preview import create_preview_map
from streamlit_folium import st_folium
from gemini_api import analyze_timetable
from timetable import COLS, DAYS, validate_courses, export_profile, load_profile
from commute import recommend, live_estimate, MODES
from live_commute import (prepare_live_candidates, fetch_snapshots,
                          rank_live, breakdown)
from student_extras import travel_chart, render_arrivals
from schedule_logic import (KST, next_class, active_courses, occurrence_key,
                            class_start, target_token, validate_cancellations)

st.title('🎓 PNU Smart Commute')
st.caption('시간표 기반 부산대 학생 맞춤형 통학 지원')
for key, value in [('courses',[]),('draft',[]),('campus',{}),('home',''),('revision',0),('cancellations',[])]:
    if key not in st.session_state:
        st.session_state[key] = value
ss = st.session_state
menu = st.radio('메뉴', ['오늘의 통학','시간표 관리','통학 설정'], horizontal=True)

if menu == '시간표 관리':
    st.subheader('AI 시간표 등록')
    if ss.pop('timetable_saved_notice',False):
        st.success('시간표 저장 완료 · 사이드바 시간표 갱신')
    img = st.file_uploader('시간표 사진', type=['png','jpg','jpeg'])
    consent = st.checkbox('이미지가 Gemini API로 전송되는 데 동의합니다.')
    if img and st.button('AI 시간표 분석', disabled=not consent):
        if img.size > 10*1024*1024:
            st.error('10MB 이하 이미지로 등록하세요.')
        else:
            try:
                with st.spinner('시간표 분석 중'):
                    ss.draft = analyze_timetable(img.getvalue(), img.type)
                    ss.revision += 1
            except Exception as e:
                st.error('Gemini 분석 실패: '+type(e).__name__+' — 모델 접근 권한, 키, 할당량 및 이미지 확인')
    st.caption('AI 추출 결과를 반드시 확인하세요. 직접 입력도 가능합니다. 요일: 월~일, 시간: HH:MM')
    df = pd.DataFrame(ss.draft, columns=COLS).fillna('')
    edited = st.data_editor(df, num_rows='dynamic', hide_index=True,
        column_config={k:st.column_config.TextColumn(v) for k,v in zip(COLS,['요일','과목','시작','종료','건물','호실'])},
        key=f'editor_{ss.revision}')
    if st.button('시간표 확정 및 저장'):
        try:
            ss.courses = validate_courses(edited.fillna('').to_dict('records'))
            ss.draft = ss.courses.copy()
            ss.revision += 1
            ss.timetable_saved_notice = True
            st.rerun()
        except ValueError as e:
            st.error(str(e))
    st.dataframe(pd.DataFrame(ss.courses,columns=COLS),hide_index=True)

elif menu == '통학 설정':
    st.subheader('통학 출발지 및 건물별 하차 정류장')
    home = st.text_input('집 인근 정류장 이름', value=ss.home)
    if st.button('출발지 저장'):
        ss.home = home.strip()
        st.success('출발지 저장 완료')
    buildings = sorted({r['building'] for r in ss.courses})
    if buildings:
        b = st.selectbox('강의 건물', buildings)
        saved = ss.campus.get(b,{})
        stop = st.text_input('건물 인근 하차 정류장 이름', value=saved.get('stop',''), key=f'stop_{b}')
        walk = st.number_input('하차 정류장 → 건물 도보 시간(분)',0,120,int(saved.get('walk',10)),key=f'walk_{b}')
        if st.button('건물 설정 저장'):
            if stop.strip():
                ss.campus[b] = {'stop':stop.strip(),'walk':walk}
                st.success('저장 완료')
            else:
                st.error('정류장 이름을 입력하세요.')
    else:
        st.info('먼저 시간표를 등록하세요.')
    st.caption('실제 보행 경로를 확인하여 도보 시간을 입력하세요. 교내 건물 GPS 및 순환버스는 자동 연동되지 않습니다.')
    st.json(ss.campus)
    profile_data=json.loads(export_profile(ss.courses,ss.campus,ss.home))
    profile_data['cancellations']=ss.cancellations
    st.download_button('설정 파일 다운로드', json.dumps(profile_data,ensure_ascii=False,indent=2), 'pnu_profile.json','application/json')
    profile = st.file_uploader('이전 설정 복원', type=['json'])
    if profile and st.button('설정 불러오기'):
        try:
            raw=profile.getvalue()
            restored=load_profile(raw)
            canceled=validate_cancellations(json.loads(raw).get('cancellations',[]))
            ss.courses,ss.campus,ss.home=restored
            ss.cancellations=canceled
            ss.pop('student_result',None)
            ss.draft=ss.courses.copy(); ss.revision+=1
            st.success('복원 완료'); st.rerun()
        except Exception:
            st.error('설정 파일을 확인하세요.')
    st.caption('설정은 세션에만 보관됩니다. 다음 접속을 위해 JSON을 내려받으세요. API 키는 저장하지 않습니다.')

else:
    now=datetime.now(KST)
    schedule_mode=st.radio('수업 선택 방식',['현재 시각 기준 자동 선택','날짜 지정 (사전 계획)'],horizontal=True)
    selected_day=None
    if schedule_mode=='날짜 지정 (사전 계획)':
        # 자정 이후 어제 날짜가 남아 있는 경우 오늘로 보정
        if ss.get('pnu_manual_day',now.date())<now.date(): ss.pnu_manual_day=now.date()
        selected_day=st.date_input('통학 날짜',value=now.date(),min_value=now.date(),key='pnu_manual_day')
    target=next_class(ss.courses,now,ss.cancellations,selected_day)
    original_token=target_token(target,now)

    @st.fragment(run_every='1s')
    def clock_and_target():
        current=datetime.now(KST)
        current_target=next_class(ss.courses,current,ss.cancellations,selected_day)
        # 다음 수업 변경/자정 전환 시에만 전체 앱 다시 실행. API를 매초 호출하지 않음.
        if target_token(current_target,current)!=original_token:
            st.rerun()
        st.metric('현재 한국 시각 (KST)', current.strftime('%H:%M:%S'))
        st.caption(current.strftime('%Y.%m.%d')+f' ({DAYS[current.weekday()]}) · 1초 갱신')
        if current_target:
            d,r=current_target
            seconds=max(0,int((class_start(d,r)-current).total_seconds()))
            hours,rem=divmod(seconds,3600); mins,secs=divmod(rem,60)
            st.caption(f"다음 수업까지 {hours}시간 {mins:02d}분 {secs:02d}초")
    clock_and_target()
    if target is None:
        st.info('선택한 날짜에 남은 수업이 없습니다. 자동 선택 또는 다른 날짜를 이용하세요.' if selected_day else '등록된 수업이 없습니다. 시간표를 등록하세요.')
        st.stop()
    day,c=target
    deadline=class_start(day,c)
    today_mode=day==now.date()
    st.subheader(f"다음 수업: {day:%m/%d} ({DAYS[day.weekday()]}) {c['start']} {c['subject']}")
    st.write(f"{c['building']} {c['room']}")
    courses=active_courses(ss.courses,day,ss.cancellations)
    st.dataframe(pd.DataFrame(courses,columns=COLS),hide_index=True)
    conf=ss.campus.get(c['building'])
    if today_mode:
        st.caption('실시간 통학 모드 · 현재 시각 이후 수업 선택 · 60초마다 후보 경로 재평가')
    else:
        st.info('다음 수업일 사전 통학 계획 · 미래 배차는 평균 추정값을 사용합니다.')
    if not ss.home or not conf:
        st.warning('통학 설정 메뉴에서 출발 정류장과 건물별 하차 정류장을 설정하세요.')
        st.stop()
    home_walk = st.number_input('집 → 정류장 도보(분)',0,120,5)
    inside = st.number_input('건물 내부 이동(분)',0,30,3)
    buffer = st.number_input('수업 전 목표 여유시간(분)',0,60,10)
    preference = st.radio('여유가 충분할 때 선호 경로',MODES,horizontal=True)
    query = (ss.home,conf['stop'])
    if st.button('정류장 검색'):
        try:
            ss.student_stops = (query,search_stop(query[0]),search_stop(query[1]))
        except ValueError as e:
            st.error(str(e))
    stored = ss.get('student_stops')
    if not stored or stored[0]!=query:
        st.info('다음 수업의 출발·하차 정류장을 검색하여 위치를 확인하세요.')
        st.stop()
    a={s['bstopid']:s for s in stored[1] if s.get('bstopid')}
    b={s['bstopid']:s for s in stored[2] if s.get('bstopid')}
    if not a or not b:
        st.error('존재하지 않는 역입니다. 출발 또는 하차 정류장 설정을 확인하세요.'); st.stop()
    start=st.selectbox('출발 정류장',list(a),format_func=lambda x:stop_label(a[x]))
    end=st.selectbox('하차 정류장',list(b),format_func=lambda x:stop_label(b[x]))
    # 1. 경로 탐색 전: 선택한 정류장 위치 미리보기
    st.subheader('출발·하차 정류장 위치 확인')
    left, right = st.columns(2)
    for col, stops, sid, color, label, prefix in [
        (left, a, start, 'blue', '출발 정류장', 'start'),
        (right, b, end, 'red', '하차 정류장', 'end')
    ]:
        with col:
            st.markdown(f"**{label}: {stop_label(stops[sid])}**")
            preview = create_preview_map(list(stops.values()), sid, color)
            if preview is None:
                st.warning('선택한 정류장의 GPS 좌표가 없습니다.')
            else:
                st_folium(preview, height=330, use_container_width=True,
                          returned_objects=[], key=f'student_preview_{prefix}_{sid}')
    st.caption('파란색: 출발 · 빨간색: 하차 · 회색: 검색된 다른 후보 정류장')
    signature=(occurrence_key(day,c),day,start,end,home_walk,inside,buffer,preference,conf['walk'],today_mode)
    prior=ss.get('student_result')
    # 이미 확인된 동일 정류장/이동 설정은 다음 수업으로 바뀌면 자동 재계산.
    # 다른 하차 정류장은 사용자가 직접 검색/확인하도록 기존 절차 유지.
    auto_replan=bool(prior and len(prior[0])==len(signature) and prior[0]!=signature
                     and prior[0][2:-1]==signature[2:-1])
    clicked=st.button('맞춤 통학 경로 탐색',type='primary')
    if clicked or auto_replan:
        ss.pop('student_result',None)
        now=datetime.now(KST)
        if target_token(next_class(ss.courses,now,ss.cancellations,selected_day),now)!=original_token:
            st.rerun()
        try:
            with st.spinner('버스 네트워크 및 통학 경로 분석 중'):
                graph,db,_,stats=build_network()
                # 미래 날짜에는 현재 지각 위험으로 경로를 고르지 않음.
                ref=now if day==now.date() else deadline.replace(hour=0,minute=0)
                best,options=recommend(graph,db,start,end,deadline,ref,home_walk,conf['walk'],inside,buffer,preference)
                candidates, live_stops = (prepare_live_candidates(graph,db,start,end,options)
                                          if today_mode and best else ([],[]))
            check_time=datetime.now(KST)
            if target_token(next_class(ss.courses,check_time,ss.cancellations,selected_day),check_time)!=original_token:
                st.rerun()
            if best:
                ss.student_result=(signature,best,options,candidates,live_stops)
            else:
                st.warning('경로를 찾지 못했습니다.')
        except ValueError as e:
            st.error(str(e))
    saved=ss.get('student_result')
    if not saved or saved[0]!=signature:
        st.stop()
    _,best,options,candidates,live_stops=saved
    graph,db,_,stats=build_network()
    if any(not graph.has_edge(u,v) for item in [o['result'] for o in options]+candidates
           for u,v in zip(item['path'][:-1],item['path'][1:])):
        ss.pop('student_result',None)
        st.warning('버스 네트워크가 갱신되었습니다. 통학 경로를 다시 탐색하세요.')
        st.stop()
    if stats['노선 조회 실패'] or stats['연결되지 않은 정류장 레코드 수']:
        st.warning('일부 노선 또는 정류장 연결이 불완전할 수 있습니다.')
    def show_planned():
        st.subheader('평균 추정 추천 경로: '+best['mode'])
        x,y,z=st.columns(3)
        x.metric('권장 출발 (평균 추정)',best['depart'].strftime('%m/%d %H:%M'))
        y.metric('총 예상 이동',f"{best['total']:.0f}분")
        z.metric('환승',f"{best['result']['transfers']}회")
        st.dataframe(pd.DataFrame([{'경로':o['mode'],'총 이동(분)':round(o['total'],1),'권장 출발':o['depart'].strftime('%m/%d %H:%M')} for o in options]),hide_index=True)
        travel_chart([dict(o,parts=breakdown(graph,o['result'],home_walk,conf['walk'],inside)) for o in options])
        for step in best['result']['steps']:
            st.write(step)
        st.write(f"하차 후 건물 이동 {conf['walk']}분 + 내부 이동 {inside}분")
        st.caption('권장 출발은 평균 배차 및 추정 이동시간 기준입니다. 실제 운행 여부와 미래 배차는 보장되지 않습니다.')
        # 2. 경로 탐색 후: 날짜와 관계없이 예상 경로 지도 표시
        st.subheader('예상 통학 경로 지도')
        selected_index = st.selectbox(
            '지도에서 확인할 경로', list(range(len(options))),
            index=next((i for i, o in enumerate(options) if o['mode']==best['mode']), 0),
            format_func=lambda i: f"{options[i]['mode']} · {options[i]['total']:.0f}분",
            key=f'student_route_choice_{signature!r}'
        )
        selected = options[selected_index]
        route_map, _, _, _ = create_route_map(
            graph, selected['result'], db, include_live=False
        )
        st_folium(route_map, height=500, use_container_width=True,
                  returned_objects=[], key=f'student_planned_map_{signature!r}_{selected_index}')
        st.caption('파란 마커: 출발 · 빨간 마커: 하차 · 주황: 환승 · 녹색/보라: 중간 탑승/하차 · 버스 노선별 색상 · 회색 점선: 정류장 간 추정 도보')
        st.caption('정류장 GPS를 연결한 개략 경로입니다. 실제 도로 및 집·강의실까지의 보행 경로는 포함하지 않습니다.')
        if selected['mode'] != best['mode']:
            st.caption('비교용 지도입니다. 실시간 추천 결과는 별도 영역에서 확인하세요.')
    if today_mode:
        @st.fragment(run_every='60s')
        def live():
            current=datetime.now(KST)
            if target_token(next_class(ss.courses,current,ss.cancellations,selected_day),current)!=original_token:
                st.rerun()
            st.subheader('실시간 추천 통학 경로')
            with st.spinner('실시간 도착정보 및 대체 경로 비교 중'):
                snapshots=fetch_snapshots(tuple(live_stops))
                current=datetime.now(KST)
                if target_token(next_class(ss.courses,current,ss.cancellations,selected_day),current)!=original_token:
                    st.rerun()
                live_best,live_options=rank_live(graph,candidates,snapshots,current,deadline,
                    home_walk,conf['walk'],inside,buffer,preference)
            if not live_best:
                st.warning('실시간 후보 경로가 없습니다. 평균 추정 계획을 확인하세요.'); return
            result=live_best['result']
            st.markdown('**현재 추천: '+live_best['mode']+'**')
            x,y,z=st.columns(3)
            x.metric('지금 출발 시 예상 강의실 도착',live_best['eta'].strftime('%H:%M'))
            y.metric('총 예상 이동',f"{live_best['total']:.1f}분")
            z.metric('환승',f"{result['transfers']}회")
            margin=live_best['margin']
            if margin<0: st.error(f'약 {-margin:.0f}분 지각 예상')
            elif margin<buffer: st.warning(f'예상 여유 {margin:.0f}분 · 목표 여유시간 부족')
            else: st.success(f'예상 여유 {margin:.0f}분')
            st.caption(live_best['basis']+' · 현재 위치는 집이라고 가정')
            if live_best['first'] and not live_best['confirmed']:
                st.warning('탑승 가능한 실시간 차량이 확인되지 않았습니다. 추천 소요시간은 평균값입니다.')
            st.dataframe(pd.DataFrame([{'경로':o['mode'],'총 이동(분)':round(o['total'],1),
                '예상 도착':o['eta'].strftime('%H:%M'),'환승':o['result']['transfers'],
                '계산 기준':o['basis']} for o in live_options]),hide_index=True)
            travel_chart(live_options)
            for step in result['steps']: st.write(step)
            st.write(f"하차 후 건물 이동 {conf['walk']}분 + 내부 이동 {inside}분")
            st.caption(f'실시간 재평가: {current.strftime("%H:%M:%S")} · {len(candidates)}개 후보 · 최초 탑승 정류장 {len(live_stops)}개 조회 · 60초 갱신')
            st.caption('최초 승차 대기시간을 실시간 반영합니다. 버스 주행·향후 환승 및 도보는 추정값이며, 전체 노선의 실시간 전역 최적해를 보장하지 않습니다.')
            # 최종 추천 경로에 포함된 환승 정류장 정보도 기존처럼 표시
            extra=tuple(dict.fromkeys(leg['boarding_stop'] for leg in result['legs'] if leg['boarding_stop'] not in snapshots))
            if extra:
                snapshots.update(fetch_snapshots(extra))
            render_arrivals(result,db,snapshots)
            st.subheader('추천 경로 실시간 교통 지도')
            m,loc,_,errors=create_route_map(graph,result,db)
            st_folium(m,height=450,use_container_width=True,returned_objects=[],key='student_live_map')
            st.dataframe(loc,hide_index=True)
            for e in errors: st.warning(e)
            st.caption('지도는 정류장 연결 개략도 · GPS는 API 제공 차량만 표시')
        live()
        with st.expander('평균 추정 통학 계획 · 권장 출발 시각 및 경로 지도',expanded=True):
            show_planned()
    else:
        show_planned()
        st.info('미래 날짜에는 현재 실시간 정보를 통학 예측에 사용하지 않습니다.')
