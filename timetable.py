import json, re
from datetime import datetime
DAYS = ['월','화','수','목','금','토','일']
COLS = ['day','subject','start','end','building','room']

def validate_courses(rows):
    clean = []
    for i, row in enumerate(rows, 1):
        r = {k: str(row.get(k) or '').strip() for k in COLS}
        if not any(r.values()):
            continue
        if r['day'] not in DAYS or not r['subject'] or not r['building']:
            raise ValueError(f'{i}행: 요일, 과목, 건물을 확인하세요.')
        for k in ['start','end']:
            if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', r[k]):
                raise ValueError(f'{i}행: 시간은 HH:MM 형식으로 입력하세요.')
        if r['start'] >= r['end']:
            raise ValueError(f'{i}행: 종료 시각은 시작 시각 이후여야 합니다.')
        clean.append(r)
    return sorted(clean, key=lambda r: (DAYS.index(r['day']), r['start']))

def export_profile(courses, campus, home):
    return json.dumps({'courses':courses,'campus':campus,'home':home}, ensure_ascii=False, indent=2)

def load_profile(data):
    obj = json.loads(data)
    courses = validate_courses(obj['courses'])
    campus = obj.get('campus', {})
    home = obj.get('home', '')
    if not isinstance(campus, dict) or not isinstance(home, str):
        raise ValueError('설정 파일 형식 오류')
    for name, item in campus.items():
        if not isinstance(item, dict) or not isinstance(item.get('stop'), str) or not isinstance(item.get('walk'), (int,float)) or not 0 <= item['walk'] <= 120:
            raise ValueError('건물 설정 형식 오류')
    return courses, campus, home
