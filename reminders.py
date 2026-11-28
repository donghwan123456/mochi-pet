# -*- coding: utf-8 -*-
"""채팅으로 만든 알림/타이머 — 캘린더와 무관하게 PC 안(reminders.json)에만 저장

AI가 대답 끝에 붙이는 태그:
  <<REMIND {"text": "약 먹기", "at": "2026-11-28T15:00:00+09:00"}>>     정해진 시각
  <<REMIND {"text": "라면 불 끄기", "in_minutes": 10}>>                 지금부터 N분 뒤
  <<REMIND {"text": "퇴근", "at": "...", "repeat": "weekdays"}>>        반복: daily | weekdays | weekly
  <<CANCEL_REMIND a1b2c3>>                                              예약 취소
"""
import datetime as dt
import json
import os
import re
import threading
import uuid

from settings import DATA_DIR

FILE = DATA_DIR / "reminders.json"
MAX_PENDING = 100
REPEATS = ("daily", "weekdays", "weekly")
REPEAT_LABEL = {"daily": "매일", "weekdays": "평일마다", "weekly": "매주"}
WD = "월화수목금토일"
TAG = re.compile(r"<<REMIND\s*(\{.*?\})\s*>>", re.S)
CANCEL = re.compile(r"<<CANCEL_REMIND\s*\[?\s*([0-9A-Za-z]{3,12})\s*\]?\s*>>")      # [상황]의 "[id]" 를 그대로 베껴도 통하게
LEFTOVER = re.compile(r"<<(?:CANCEL_)?REMIND\b.*?(?:>>|>?\s*\Z)", re.S)              # 모양이 어긋나 처리 못 한 알림 태그
_lock = threading.RLock()


def _now():
    return dt.datetime.now().astimezone()


# ------------------------------------------------------------------ 저장
def load():
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save(items):
    tmp = FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, FILE)


def _due(item):
    try:
        d = dt.datetime.fromisoformat(item["due"])
        return d if d.tzinfo else d.astimezone()
    except Exception:
        return None


# ------------------------------------------------------------------ 시각 계산
def parse_when(spec, now=None):
    """{"in_minutes": n} 또는 {"at": ISO 시각} → 지역 시간대 aware datetime. 못 읽으면 None"""
    now = now or _now()
    if spec.get("in_minutes") is not None:
        try:
            m = float(spec["in_minutes"])
        except (TypeError, ValueError):
            return None
        if not (0 < m <= 60 * 24 * 366):
            return None
        return now + dt.timedelta(minutes=m)
    at = str(spec.get("at") or "").strip()
    if not at or len(at) <= 10:         # 날짜만 있으면("2026-11-30") 자정으로 잡히므로 시각이 없는 것으로 봄
        return None
    try:
        d = dt.datetime.fromisoformat(at)
    except ValueError:
        return None
    return d.astimezone()       # 시간대 표시가 없으면 '그 날짜의' 내 시간대로 (서머타임 지역에서도 맞게)


def next_occurrence(due, repeat, now):
    """반복 알림의 다음 시각: now 이후 첫 번째. 지역 시각의 시:분을 유지 (서머타임에도)"""
    step = 7 if repeat == "weekly" else 1
    local = due.astimezone().replace(tzinfo=None)
    for _ in range(800):
        local += dt.timedelta(days=step)
        nxt = local.astimezone()
        if repeat == "weekdays" and nxt.weekday() >= 5:
            continue
        if nxt > now:
            return nxt
    return None


# ------------------------------------------------------------------ 등록/취소/조회
def add(text, due, repeat=None):
    item = {"id": uuid.uuid4().hex[:6], "text": text.strip()[:200], "due": due.isoformat(timespec="seconds"),
            "repeat": repeat if repeat in REPEATS else None,
            "created": _now().isoformat(timespec="seconds"), "done": False}
    with _lock:
        items = load()
        if sum(1 for i in items if not i.get("done")) >= MAX_PENDING:
            raise ValueError("예약된 알림이 너무 많아 (최대 100개)")
        items.append(item)
        _save(items)
    return item


def cancel(rid):
    with _lock:
        items = load()
        keep = [i for i in items if not (i.get("id") == rid and not i.get("done"))]
        if len(keep) == len(items):
            return False
        _save(keep)
    return True


def pending():
    out = [i for i in load() if not i.get("done") and _due(i) is not None]
    out.sort(key=_due)
    return out


def overdue(now=None):
    """시각이 지났는데 아직 안 울린 알림들 (목록은 건드리지 않음) — 펫이 숨어 있는 동안 소리만 낼 때 사용"""
    now = now or _now()
    return [i for i in pending() if _due(i) <= now]


def today_count(now=None):
    """오늘 남은 알림 개수 (아침 브리핑용)"""
    now = now or _now()
    return sum(1 for i in pending() if _due(i) > now and _due(i).astimezone().date() == now.date())


def pop_due(now=None):
    """지금 울려야 할 알림들. 일회성은 done 처리, 반복은 다음 시각으로 옮김.
    펫이 꺼져 있던 동안 지난 것도 한 번 울림 (late_minutes 로 얼마나 늦었는지 표시)."""
    now = now or _now()
    fired = []
    with _lock:
        items = load()
        changed = False
        for i in items:
            if i.get("done"):
                continue
            d = _due(i)
            if d is None:
                i["done"] = True
                changed = True
                continue
            if d > now:
                continue
            shot = dict(i, late_minutes=int((now - d).total_seconds() // 60))
            fired.append(shot)
            changed = True
            nxt = next_occurrence(d, i["repeat"], now) if i.get("repeat") in REPEATS else None
            if nxt is not None:
                i["due"] = nxt.isoformat(timespec="seconds")
            else:
                i["done"] = True
        if changed:
            done = [i for i in items if i.get("done")][-50:]        # 끝난 것은 최근 50개만 보관
            _save([i for i in items if not i.get("done")] + done)
    return fired


# ------------------------------------------------------------------ AI 대답 처리
def process(answer, now=None):
    """대답에서 태그를 찾아 등록/취소하고 태그를 지운 글을 돌려줌.
    반환: (clean_text, [등록된 알림], [취소된 id], [오류 문구])"""
    now = now or _now()
    added, cancelled, errors = [], [], []
    for m in TAG.finditer(answer):
        try:
            spec = json.loads(m.group(1))
            if not isinstance(spec, dict):
                raise ValueError
        except Exception:
            errors.append("알림 형식을 못 읽었어")
            continue
        text = str(spec.get("text") or "").strip()
        due = parse_when(spec, now)
        repeat = spec.get("repeat") if spec.get("repeat") in REPEATS else None
        if not text or due is None:
            errors.append("알림 내용이나 시각이 빠졌어")
            continue
        if due <= now - dt.timedelta(seconds=30):
            due = next_occurrence(due, repeat, now) if repeat else None
            if due is None:
                errors.append(f"'{text}' 알림 시각이 이미 지났어")
                continue
        if repeat == "weekdays" and due.astimezone().weekday() >= 5:      # 주말에 만든 '평일마다' 알림은 월요일부터
            due = next_occurrence(due, repeat, due)
        try:
            added.append(add(text, due, repeat))
        except ValueError as e:
            errors.append(str(e))
    for m in CANCEL.finditer(answer):
        if cancel(m.group(1)):
            cancelled.append(m.group(1))
        else:
            errors.append("취소할 알림을 못 찾았어")
    clean = CANCEL.sub("", TAG.sub("", answer))
    if LEFTOVER.search(clean):          # 태그 모양이 어긋남: 조용히 넘어가면 '맞춰놨어!'만 보이고 실제로는 안 맞춰짐
        errors.append("알림 형식을 못 읽었어. 한 번만 다시 말해줘")
        clean = LEFTOVER.sub("", clean)
    return clean.strip(), added, cancelled, errors


# ------------------------------------------------------------------ 표시용
def hm(t):
    ap = "오전" if t.hour < 12 else "오후"
    h = t.hour % 12 or 12
    return f"{ap} {h}시" + (f" {t.minute}분" if t.minute else "")


def when_label(d, now=None):
    now = now or _now()
    days = (d.date() - now.date()).days
    day = {0: "오늘", 1: "내일", 2: "모레"}.get(days) or f"{d.month}/{d.day}({WD[d.weekday()]})"
    return f"{day} {hm(d)}"


def describe(item, now=None):
    d = _due(item)
    rep = f" ({REPEAT_LABEL[item['repeat']]})" if item.get("repeat") in REPEAT_LABEL else ""
    return f"{when_label(d, now)} {item['text']}{rep}" if d else item.get("text", "")


def format_alert(item):
    """울릴 때 말풍선 문구"""
    late = int(item.get("late_minutes") or 0)
    if late >= 2:
        ago = f"{late}분" if late < 60 else f"{late // 60}시간" if late < 60 * 24 else f"{late // (60 * 24)}일"
        return f"놓친 알림 ({ago} 전)\n{item['text']}"
    d = _due(item)
    return f"{hm(d.astimezone())} 알림이야!\n{item['text']}" if d else f"알림 시간이야!\n{item['text']}"


def context_lines(now=None, limit=20):
    """AI에게 넘기는 예약 목록 (취소할 때 쓸 id 포함). 없으면 빈 문자열"""
    items = pending()[:limit]
    if not items:
        return ""
    return "예약된 알림:\n" + "\n".join(f"- [{i['id']}] {describe(i, now)}" for i in items)
