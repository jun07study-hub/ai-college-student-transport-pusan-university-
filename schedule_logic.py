"""한국 표준시 기준 다음 수업 선택 및 날짜별 휴강 관리 (외부 API 불필요)."""
import hashlib
import json
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

KST = ZoneInfo('Asia/Seoul')
DAYS = ['월','화','수','목','금','토','일']
FIELDS = ('day','subject','start','end','building','room')


def course_id(row):
    # 시간표 편집 순서와 무관하며, 동일 과목이라도 요일/시간/강의실이 다르면 별개
    raw = json.dumps([str(row.get(k,'')).strip() for k in FIELDS], ensure_ascii=False)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def occurrence_key(day, row):
    return day.isoformat() + '|' + course_id(row)


def class_start(day, row):
    return datetime.combine(day, datetime.strptime(row['start'],'%H:%M').time(), tzinfo=KST)


def validate_cancellations(values):
    if not isinstance(values, list):
        raise ValueError('휴강 데이터는 리스트여야 합니다.')
    valid = set()
    for value in values:
        if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}\|[0-9a-f]{64}',value):
            raise ValueError('휴강 날짜/수업 식별 정보 오류')
        date.fromisoformat(value.split('|',1)[0])
        valid.add(value)
    return sorted(valid)


def active_courses(courses, day, cancellations=()):
    canceled = set(cancellations)
    return sorted((r for r in courses if r['day']==DAYS[day.weekday()]
                   and occurrence_key(day,r) not in canceled),
                  key=lambda r:(r['start'], r['subject'], r['building'],r['room']))


def next_class(courses, now, cancellations=(), selected_day=None):
    """자동: 지금 이후 첫 수업, 오늘 없으면 다음 수업일. 수동: 지정일의 다음 수업.
    시작 시각에 도달한 수업은 제외하며, 휴강 날짜만 제외한다.
    """
    if now.tzinfo is None:
        raise ValueError('시간대가 포함된 현재 시각이 필요합니다.')
    now = now.astimezone(KST)
    if not courses:
        return None
    if selected_day is not None and selected_day < now.date():
        return None
    # 휴강이 여러 주 이어져도 마지막 휴강일 다음 7일까지 검색하면 다음 정규 수업을 찾을 수 있음.
    if selected_day is not None:
        dates = [selected_day]
    else:
        # 날짜 전체를 훑지 않고 각 과목의 다음 요일을 계산하여 휴강만 건너뜀.
        choices = []
        blocked = set(cancellations)
        for r in courses:
            offset = (DAYS.index(r['day']) - now.weekday()) % 7
            d = now.date() + timedelta(days=offset)
            if class_start(d,r) <= now:
                d += timedelta(days=7)
            while occurrence_key(d,r) in blocked:
                d += timedelta(days=7)
            choices.append((class_start(d,r), d, r))
        _,d,r = min(choices,key=lambda x:(x[0],x[2]['subject'],course_id(x[2])))
        return d,r
    for d in dates:
        for r in active_courses(courses,d,cancellations):
            if class_start(d,r)>now:
                return d,r
    return None


def target_token(target, now):
    # 날짜가 바뀌면 미래 계획 → 실시간 통학 모드 전환도 감지
    return (now.astimezone(KST).date().isoformat(),
            occurrence_key(*target) if target else None)
