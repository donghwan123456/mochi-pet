# -*- coding: utf-8 -*-
"""오늘 브리핑: 하루 한 번, AI 호출 없이(기다림 0, 사용량 0) 일정·알림·날씨를 한 말풍선으로"""
import datetime as dt
import json
import os
import re

from settings import DATA_DIR

STATE = DATA_DIR / "state.json"
MAX_LINES = 3                   # 말풍선에 보여줄 일정 수 (나머지는 '외 N개')


def _load():
    try:
        d = json.loads(STATE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(d):
    tmp = STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, STATE)


def should_show(now=None, start_hour=6):
    """오늘 아직 안 보여줬고, 새벽이 아니면 True"""
    now = now or dt.datetime.now()
    if now.hour < start_hour:
        return False
    return _load().get("briefing_date") != now.date().isoformat()


def mark_shown(now=None):
    now = now or dt.datetime.now()
    d = _load()
    d["briefing_date"] = now.date().isoformat()
    _save(d)


def interest_due(now=None, start_hour=6):
    """관심 분야 브리핑(AI + 웹 검색)을 오늘 아직 안 했으면 True"""
    now = now or dt.datetime.now()
    if now.hour < start_hour:
        return False
    return _load().get("interest_date") != now.date().isoformat()


def mark_interest_done(now=None):
    now = now or dt.datetime.now()
    d = _load()
    d["interest_date"] = now.date().isoformat()
    _save(d)


def hm(t):
    ap = "오전" if t.hour < 12 else "오후"
    h = t.hour % 12 or 12
    return f"{ap} {h}시" + (f" {t.minute}분" if t.minute else "")


def todays_events(events, now):
    """오늘 남은 일정: 종일 일정 먼저, 그다음 시간순. (gcal 이벤트 dict: start/end aware, all_day, title)"""
    today = now.date()
    all_day, timed = [], []
    for e in events:
        if e.get("all_day"):
            if e["start"].date() <= today < e["end"].date():      # 종일 일정의 end 는 다음 날(제외)
                all_day.append(e)
        elif e["start"].astimezone().date() == today and e["end"] > now:
            timed.append(e)
    timed.sort(key=lambda e: e["start"])
    return all_day + timed


def weather_today(fetch_text):
    """weather.fetch() 결과에서 오늘 줄을 뽑아 말풍선 한 줄로 줄임:
    '오늘(토): 맑음, 최저 6° / 최고 13°, 강수확률 0%' → '맑음 6°~13°, 강수 0%'"""
    for line in (fetch_text or "").splitlines():
        if line.startswith("오늘("):
            rest = line.split(":", 1)[-1].strip()
            m = re.match(r"(.*?),\s*최저\s*(-?\d+)°\s*/\s*최고\s*(-?\d+)°,\s*강수확률\s*(\d+)%", rest)
            if not m:
                return rest
            rain = int(m.group(4))
            return f"{m.group(1)} {m.group(2)}°~{m.group(3)}°, 강수 {rain}%" + (" (우산 챙겨!)" if rain >= 60 else "")
    return ""


def compose(events, weather_line="", reminders_today=0, now=None):
    """말풍선에 띄울 글 (말풍선에 다 들어가게 짧게). events 는 gcal.Calendar.events 그대로 넘기면 됨.
    events=None 이면 '캘린더를 못 읽음'이라 일정 얘기는 하지 않음. 할 말이 하나도 없으면 빈 문자열."""
    now = now or dt.datetime.now().astimezone()
    tail = []
    if reminders_today:
        tail.append(f"오늘 알림 {reminders_today}개")
    if weather_line:
        tail.append(f"날씨: {weather_line}")
    if events is None:
        hello = "좋은 아침!" if now.hour < 11 else "오늘 브리핑!"
        return "\n".join([hello] + tail) if tail else ""
    hello = "좋은 아침!" if now.hour < 11 else "오늘 브리핑!" if now.hour < 17 else "오늘 남은 일정!"
    evs = todays_events(events, now)
    if evs:
        lines = [f"{hello} 일정 {len(evs)}개"]
        for e in evs[:MAX_LINES]:
            when = "종일" if e.get("all_day") else hm(e["start"].astimezone())
            lines.append(f"· {when} {e['title'][:16]}")
        if len(evs) > MAX_LINES:
            lines.append(f"· 외 {len(evs) - MAX_LINES}개")
    else:
        lines = [f"{hello} 오늘은 일정이 없어" if now.hour < 17 else "오늘 남은 일정은 없어!"]
    return "\n".join(lines + tail)
