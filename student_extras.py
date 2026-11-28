"""공통 사이드바·주간 시간표·이동시간 비교·도착 카운트다운."""
import html
import json
import math
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import folium
from folium.plugins import FastMarkerCluster
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from bus_api import get_all_stops, coordinates, stop_label, format_time
from timetable import DAYS
from schedule_logic import KST, occurrence_key
from live_commute import matching_rows, arrival_seconds, countdown_color


def esc(value):
    return html.escape(str(value),quote=True)


def minutes(hm):
    h,m=map(int,hm.split(':'))
    return h*60+m


def timetable_html(courses, week_start=None, cancellations=(), selected=None):
    """확정 시간표의 실제 시작/종료 위치와 수업별 색상 반영."""
    if not courses:
        return '',0
    today=datetime.now(KST).date()
    week_start=week_start or today-timedelta(days=today.weekday())
    canceled=set(cancellations)
    days=DAYS[:5] if all(r['day'] in DAYS[:5] for r in courses) else DAYS
    start=min(9*60,min(minutes(r['start']) for r in courses))//60*60
    end=max(17*60,math.ceil(max(minutes(r['end']) for r in courses)/60)*60)
    height=max(300,int((end-start)/60*47))
    colors=['#f38a7c','#eac66d','#a38adb','#f8ad6b','#83ade8','#a8c975','#7bcbbb','#e8a9cb']
    subjects=list(dict.fromkeys(r['subject'] for r in courses))
    header=''.join(f'<div class="day">{d}<br><small>{(week_start+timedelta(days=DAYS.index(d))).strftime("%m/%d")}</small></div>' for d in days)
    labels=''.join(f'<span class="hour" style="top:{(m-start)/(end-start)*100:.4f}%">{m//60:02d}</span>' for m in range(start,end,60))
    cols=[]
    for d in days:
        blocks=[]
        # 중복 수업도 겹침을 감추지 않도록 동일 요일의 충돌을 표시
        day_rows=sorted((r for r in courses if r['day']==d),key=lambda r:r['start'])
        for r in day_rows:
            a,b=minutes(r['start']),minutes(r['end'])
            overlaps=[q for q in day_rows if q is not r and minutes(q['start'])<b and minutes(q['end'])>a]
            top=(a-start)/(end-start)*100; h=(b-a)/(end-start)*100
            color=colors[subjects.index(r['subject'])%len(colors)]
            room='-'.join(x for x in (r.get('building',''),r.get('room','')) if x)
            label=f"{r['subject']} {r['start']}–{r['end']} {room}"
            warn=' ⚠' if overlaps else ''
            day_date=week_start+timedelta(days=DAYS.index(d))
            key=occurrence_key(day_date,r)
            off=key in canceled
            classes='course'+(' canceled' if off else '')+(' selected' if key==selected else '')
            status=' · 휴강' if off else ''
            badge='<span class="offlabel">휴강</span>' if off else ''
            blocks.append(f'<div class="{classes}" role="button" tabindex="0" data-course="{esc(key)}" aria-label="{esc(label+status)}" title="{esc(label+status)}" style="top:{top:.4f}%;height:{h:.4f}%;background:{color}"><div class="coursecontent"><b>{esc(r["subject"])}{warn}</b><small>{esc(room)}</small><small>{esc(r["start"])}–{esc(r["end"])}</small></div>{badge}</div>')
        cols.append('<div class="column">'+''.join(blocks)+'</div>')
    interval=100/((end-start)/60)
    markup=f'''<html><head><meta charset="utf-8"><style>
    *{{box-sizing:border-box}}body{{margin:0;font-family:system-ui,sans-serif;color:#334155}}
    .wrap{{border:1px solid #dbe2e9;border-radius:8px;overflow:hidden;min-width:{36+len(days)*44}px}}
    .header,.body{{display:grid;grid-template-columns:26px repeat({len(days)},minmax(0,1fr))}}
    .header{{background:#f8fafc;border-bottom:1px solid #dbe2e9;text-align:center;font-size:12px;font-weight:600}}
    .day{{padding:6px 0;border-left:1px solid #dbe2e9}}
    .body{{height:{height}px;background:#fff}}.times,.column{{position:relative;min-width:0;background:repeating-linear-gradient(to bottom,#e5e7eb 0px,#e5e7eb 1px,transparent 1px,transparent {interval:.6f}%);border-right:1px solid #e5e7eb}}
    .hour{{position:absolute;left:2px;font-size:10px;color:#64748b}}
    .course{{position:absolute;left:1px;right:1px;padding:3px 2px;color:#172033;overflow:hidden;font-size:10px;line-height:1.16;overflow-wrap:anywhere;border-radius:2px}}
    .course small{{display:block;font-size:9px;margin-top:2px}}.course{{cursor:pointer}}.course:hover,.course:focus,.course.selected{{z-index:5;outline:2px solid #334155}}
    .course.canceled{{background:#d9e0e6!important;opacity:.66}}.canceled .coursecontent{{filter:blur(.65px);text-decoration:line-through}}.offlabel{{position:absolute;left:2px;bottom:2px;right:2px;text-align:center;background:#f8fafc;color:#334155;font-size:10px;font-weight:bold;border-radius:3px;filter:none}}
    </style></head><body><div class="wrap"><div class="header"><div></div>{header}</div><div class="body"><div class="times">{labels}</div>{''.join(cols)}</div></div></body></html>'''
    return markup,height+38


def stop_matches(stops,query):
    q=''.join(query.lower().split())
    if not q: return []
    norm=lambda x: ''.join(str(x or '').lower().split())
    exact=[s for s in stops if q in (norm(s.get('bstopnm')),norm(s.get('bstopid')),norm(s.get('arsno')))]
    result=exact or [s for s in stops if q in norm(s.get('bstopnm'))]
    return sorted(result,key=stop_label)


def all_stops_map(stops, focus=None):
    points=[]
    for stop in stops:
        coord=coordinates(stop)
        if coord:
            points.append([*coord,stop_label(stop)])
    focus_coord=coordinates(focus) if focus else None
    m=folium.Map(location=focus_coord or [35.1796,129.0756],zoom_start=17 if focus_coord else 11,control_scale=True)
    if points:
        # 클러스터로 수천 개 마커를 묶고 확대하면 개별 정류장에 마우스 오버 가능
        callback='''function(row){
          var marker=L.marker([row[0],row[1]],{icon:L.divIcon({className:'',html:'<div style="width:10px;height:10px;background:#2563eb;border:2px solid white;border-radius:50%;box-shadow:0 0 2px #334155"></div>',iconSize:[10,10]})});
          var tip=document.createElement('span');tip.textContent=row[2];
          var pop=document.createElement('span');pop.textContent=row[2];
          marker.bindTooltip(tip,{direction:'top'});marker.bindPopup(pop);return marker;
        }'''
        FastMarkerCluster(points,callback=callback,options={'disableClusteringAtZoom':17,'maxClusterRadius':45,'chunkedLoading':True}).add_to(m)
        if not focus_coord:
            m.fit_bounds([[min(p[0] for p in points),min(p[1] for p in points)],[max(p[0] for p in points),max(p[1] for p in points)]])
    if focus_coord:
        folium.Marker(focus_coord,tooltip=esc(stop_label(focus)),popup=esc(stop_label(focus)),icon=folium.Icon(color='blue',icon='bus',prefix='fa')).add_to(m)
        folium.Circle(focus_coord,radius=50,color='#2563eb',fill=True,fill_opacity=.12).add_to(m)
    return m,len(points)


# Streamlit 양방향 컴포넌트: 시간표 블록 클릭을 Python 세션 상태로 전달
_timetable_component = components.declare_component(
    'pnu_timetable_v6', path=str(Path(__file__).resolve().parent/'pnu_timetable_component'))


def render_clickable_timetable(courses):
    ss=st.session_state
    today=datetime.now(KST).date()
    if 'cancellations' not in ss: ss.cancellations=[]
    view=st.date_input('시간표 확인 날짜',value=today,key='pnu_week_date',
                       help='선택한 날짜가 속한 주의 시간표입니다. 휴강은 해당 날짜 1회만 적용됩니다.')
    monday=view-timedelta(days=view.weekday())
    st.caption(f'{monday:%m/%d} ~ {monday+timedelta(days=6):%m/%d} · 수업 블록을 클릭하세요.')
    entries={occurrence_key(monday+timedelta(days=DAYS.index(r['day'])),r):r for r in courses}
    widget='pnu_cancel_select_'+monday.isoformat()
    pending=ss.pop('pnu_pending_course',None)
    if pending in entries: ss[widget]=pending
    elif ss.get(widget) not in entries: ss[widget]=None
    selected=ss.get(widget)
    markup,h=timetable_html(courses,monday,ss.cancellations,selected)
    event=_timetable_component(markup=markup,height=h,key='pnu_week_component',default=None)
    if isinstance(event,dict) and event.get('nonce')!=ss.get('pnu_timetable_event'):
        ss.pnu_timetable_event=event.get('nonce')
        if event.get('key') in entries:
            ss.pnu_pending_course=event['key']
            st.rerun()
    def label(k):
        if k is None: return '시간표에서 수업 선택'
        r=entries[k]; off=' · 휴강' if k in ss.cancellations else ''
        return f"{k[:10]} ({r['day']}) {r['start']} {r['subject']}{off}"
    chosen=st.selectbox('선택한 수업', [None]+list(entries),format_func=label,key=widget,
                         help='시간표 블록 클릭이 어려우면 여기서 직접 선택할 수 있습니다.')
    if chosen:
        off=chosen in ss.cancellations
        if st.button('휴강 취소 (수업 복원)' if off else '휴강', key='pnu_cancel_action',use_container_width=True):
            updated=set(ss.cancellations)
            if off: updated.discard(chosen)
            else: updated.add(chosen)
            ss.cancellations=sorted(updated)
            # 휴강/복원은 다음 수업 결정에 즉시 반영. 기존 결과는 수업 식별자로 검증.
            st.rerun()
    st.caption('흐리게 표시된 블록은 해당 날짜의 휴강입니다. 다음 주 정규 수업에는 영향을 주지 않습니다. ⚠ 시간 중복')


def render_sidebar():
    """메인 앱 양쪽 페이지에서 동일한 시간표/정류장 지도 사용."""
    with st.sidebar:
        st.markdown('### 나의 시간표')
        courses=st.session_state.get('courses',[])
        if courses:
            render_clickable_timetable(courses)
        else:
            st.caption('시간표 관리에서 확정 및 저장하면 표시됩니다.')
        st.divider()
        st.markdown('### 부산 전체 정류장 지도')
        if not st.toggle('전체 정류장 지도 표시',value=True,key='all_stops_visible'):
            return
        try:
            with st.spinner('전체 정류장 목록 불러오는 중'):
                rows=get_all_stops()
            stops=list({s['bstopid']:s for s in rows if s.get('bstopid')}.values())
        except Exception:
            st.warning('정류장 목록 조회 실패 · API 키 또는 서버 연결을 확인하세요.'); return
        if not stops:
            st.warning('정류장 목록이 비어 있습니다.'); return
        slot=st.container()
        st.caption('확대하면 개별 정류장에 마우스를 올려 이름과 ID/ARS 번호를 확인할 수 있습니다.')
        with st.form('all_stop_search_form'):
            query=st.text_input('정류장 검색',placeholder='예: 부산대역 또는 ARS 번호')
            submit=st.form_submit_button('지도에서 찾기',use_container_width=True)
        ss=st.session_state
        if submit:
            ss.all_stop_query=query.strip()
            ss.all_stop_rev=ss.get('all_stop_rev',0)+1
        focus=None
        if 'all_stop_query' in ss:
            q=ss.all_stop_query
            matches=stop_matches(stops,q)
            if not q:
                st.warning('정류장 이름을 입력하세요.')
            elif not matches:
                st.error('존재하지 않는 역입니다.')
            else:
                byid={s['bstopid']:s for s in matches}
                sid=st.selectbox('이동할 정류장',list(byid),format_func=lambda k:stop_label(byid[k]),key=f'all_stop_choice_{ss.get("all_stop_rev",0)}')
                focus=byid[sid]
                if not coordinates(focus): st.warning('해당 정류장 GPS 좌표가 없습니다.')
                else: st.success(f'{stop_label(focus)} 위치 표시')
        m,n=all_stops_map(stops,focus)
        with slot:
            components.html(m.get_root().render(),height=340,scrolling=False)
            st.caption(f'API 반환 정류장 {len(stops):,}개 중 GPS 유효 {n:,}개 표시')


COLORS={'도보':'#0e7490','버스 이동':'#2563eb','버스 대기':'#d97706','건물 내부':'#64748b'}


def travel_chart(options):
    if not options: return
    st.markdown('#### 경로별 소요시간 구성')
    maximum=max(1,max(sum(o['parts'].values()) for o in options))
    for option in options:
        parts=option['parts']; total=sum(parts.values())
        segments=[]; details=[]
        for label,color in COLORS.items():
            value=max(0,parts.get(label,0))
            if value>0:
                width=value/maximum*100
                text=f'{value:.1f}' if width>=9 else ''
                segments.append(f'<div title="{esc(label)} {value:.1f}분" style="background:{color};width:{width:.8f}%;height:30px;display:flex;align-items:center;justify-content:center;overflow:hidden;color:#fff;font-size:12px;white-space:nowrap">{text}</div>')
            details.append(f'{label} {value:.1f}분')
        st.markdown(f'''<div style="margin:9px 0 13px"><div style="display:flex;justify-content:space-between;gap:8px;font-size:14px"><b>{esc(option['mode'])}</b><b>{total:.1f}분</b></div><div style="background:rgba(127,127,127,.12);height:30px;display:flex;border-radius:5px;overflow:hidden;margin:5px 0" aria-label="{esc(', '.join(details))}">{''.join(segments)}</div><div style="font-size:12px;opacity:.85">{esc(' · '.join(details))}</div></div>''',unsafe_allow_html=True)
    legend=' '.join(f'<span style="display:inline-flex;align-items:center;margin-right:13px;font-size:12px"><span style="width:10px;height:10px;background:{c};border-radius:2px;margin-right:5px"></span>{l}</span>' for l,c in COLORS.items())
    st.markdown(legend,unsafe_allow_html=True)
    st.caption('공통 시간 척도 · 대기시간과 이동시간을 구분 · 목표 여유시간은 이동시간에 포함하지 않음')


def countdown_html(cards):
    """브라우저에서 1초마다 표시 갱신. API는 60초 주기로만 요청."""
    safe_json=json.dumps(cards,ensure_ascii=False).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
    return '''<html><head><meta charset="utf-8"><style>
    *{box-sizing:border-box}body{margin:0;font-family:system-ui,sans-serif}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(155px,1fr));gap:8px}.tile{border-radius:10px;padding:12px 10px;color:white;min-height:112px}.name{font-size:13px;font-weight:600}.timer{font-size:23px;font-weight:750;line-height:1.35;margin:5px 0;font-variant-numeric:tabular-nums}.note{font-size:11px;line-height:1.25}
    </style></head><body><div id="grid" class="grid"></div><script>
    const cards='''+safe_json+''';const base=performance.now();const grid=document.getElementById('grid');
    const views=cards.map(c=>{const box=document.createElement('div');box.className='tile';const name=document.createElement('div');name.className='name';name.textContent=c.label;const timer=document.createElement('div');timer.className='timer';const note=document.createElement('div');note.className='note';note.textContent=c.note;box.append(name,timer,note);grid.appendChild(box);return {box,timer,note,c};});
    function update(){const elapsed=(performance.now()-base)/1000;for(const v of views){const c=v.c;if(c.seconds===null){v.box.style.background='#64748b';v.timer.textContent=c.raw||'정보 없음';continue;}const remain=c.seconds-elapsed;const s=Math.max(0,Math.ceil(remain));v.box.style.background=remain>=300?'#15803d':remain>120?'#c2410c':'#b91c1c';v.timer.textContent=Math.floor(s/60)+'분 '+String(s%60).padStart(2,'0')+'초';v.note.textContent=remain<=0?'예정 시각 경과 · 다음 조회 대기':c.note;}}
    update();setInterval(update,1000);
    </script></body></html>'''


def render_arrivals(result,db,snapshots):
    st.markdown('#### 버스 도착 카운트다운')
    if not result['legs']:
        st.info('도보 전용 경로입니다. 탑승할 버스가 없습니다.'); return
    table=[]; epoch=time.time()
    for i,leg in enumerate(result['legs']):
        sid=leg['boarding_stop']; name=db[sid].get('bstopnm',sid)
        snap=snapshots.get(sid,{})
        matched=matching_rows(snap,leg['route'],leg['boarding_index'])
        st.markdown(f"**{'첫 승차' if i==0 else f'환승 {i}'} · {esc(name)} · {esc(leg['number'])}번**")
        if snap.get('error'): st.warning(f"{name}: 실시간 조회 실패")
        cards=[]
        if matched:
            for row in matched:
                table.append({'탑승 정류장':name,'버스 번호':leg['number'],'앞차 도착':format_time(row.get('min1')),'남은 정류장':row.get('station1','-'),'뒷차 도착':format_time(row.get('min2'))})
                for field,label in [('min1','앞차'),('min2','뒷차')]:
                    raw=row.get(field,'')
                    sec=arrival_seconds(raw,snap['received_at'],epoch)
                    cards.append({'label':label,'seconds':sec,'raw':str(raw or '정보 없음'),'note':'분 단위 API 기준 추정' if i==0 else '현재 정류장 기준 · 환승 시각 예측 아님'})
        else:
            table.append({'탑승 정류장':name,'버스 번호':leg['number'],'앞차 도착':'정보 없음','남은 정류장':'-','뒷차 도착':'정보 없음'})
            cards=[{'label':'앞차','seconds':None,'raw':'정보 없음','note':'실시간 차량 미확인'}, {'label':'뒷차','seconds':None,'raw':'정보 없음','note':'실시간 차량 미확인'}]
        components.html(countdown_html(cards),height=125*math.ceil(len(cards)/2),scrolling=True)
    st.caption('초록: 5분 이상 · 주황: 2분 초과~5분 미만 · 빨강: 2분 이하 · 회색: 수치 미확인. API가 분 단위이므로 초는 경과시간을 차감한 추정값입니다. 0초는 실제 차량 도착을 확정하지 않습니다.')
    st.dataframe(pd.DataFrame(table),hide_index=True)
