# -*- coding: utf-8 -*-
"""캘린더 연결 (구글 OAuth / iCal 주소) + 알림 계산"""
import json
import re
import threading
import datetime as dt
from pathlib import Path

from settings import DATA_DIR, resource

TOKEN = DATA_DIR / "google_token.json"
SENT = DATA_DIR / "sent.json"
SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
WD = "월화수목금토일"


def client_file():
    """OAuth 클라이언트 파일: 사용자가 넣은 것 → 프로그램에 번들된 것"""
    for p in (DATA_DIR / "credentials.json", resource("credentials.json")):
        if p.exists():
            return p
    return None


def find_downloaded_client():
    """다운로드 폴더에서 구글 콘솔이 내려준 client_secret*.json 찾기 (최신 것)"""
    import os
    cands = []
    for d in (Path.home() / "Downloads", Path(os.environ.get("USERPROFILE", "")) / "Downloads"):
        if d.exists():
            cands += list(d.glob("client_secret*.json")) + list(d.glob("credentials*.json"))
    cands = [c for c in cands if c.is_file()]
    if not cands:
        return None
    cands.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for c in cands:
        try:
            data = json.loads(c.read_text(encoding="utf-8"))
            if "installed" in data or "web" in data:
                return c
        except Exception:
            continue
    return None


def install_client(path):
    """고른 JSON을 검사해서 앱 데이터 폴더에 복사"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if "installed" not in data:
        if "web" in data:
            raise ValueError("'웹 애플리케이션' 유형이에요. '데스크톱 앱' 유형으로 만든 클라이언트를 써주세요.")
        raise ValueError("구글 OAuth 클라이언트 JSON이 아니에요.")
    dst = DATA_DIR / "credentials.json"
    dst.write_text(json.dumps(data), encoding="utf-8")
    return dst


def template_url(item):
    """API 없이 브라우저에서 일정 추가: 구글 캘린더 '일정 만들기' 페이지에 내용 채워서 열기"""
    from urllib.parse import urlencode
    start, end = item["start"], item.get("end")
    if len(start) == 10:
        s = start.replace("-", "")
        e = (end or (dt.date.fromisoformat(start) + dt.timedelta(days=1)).isoformat()).replace("-", "")
        dates = f"{s}/{e}"
    else:
        sd = dt.datetime.fromisoformat(start)
        ed = dt.datetime.fromisoformat(end) if end else sd + dt.timedelta(hours=1)
        fmt = "%Y%m%dT%H%M%SZ"
        dates = f"{sd.astimezone(dt.timezone.utc).strftime(fmt)}/{ed.astimezone(dt.timezone.utc).strftime(fmt)}"
    q = {"action": "TEMPLATE", "text": item.get("summary", "새 일정"), "dates": dates}
    if item.get("location"):
        q["location"] = item["location"]
    return "https://calendar.google.com/calendar/render?" + urlencode(q)


# ------------------------------------------------------------------ 인증
def load_creds(interactive=False):
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request

    creds = None
    if TOKEN.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
        except Exception:
            creds = None
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            TOKEN.write_text(creds.to_json(), encoding="utf-8")
            return creds
        except Exception as e:
            if "invalid_grant" in str(e):
                # 로그인이 만료·취소됨: 죽은 토큰을 지워 '미연결'로 돌림 → 설정 창이 '연결 안 됨'으로 보이고,
                # 펫이 다시 연결해 달라고 부탁하고, 일정 추가는 브라우저 방식으로 넘어감
                disconnect()
                creds = None
            elif not interactive:
                raise
    if not interactive:
        return None
    cf = client_file()
    if not cf:
        raise RuntimeError("구글 OAuth 클라이언트 파일(credentials.json)이 없어요")
    from google_auth_oauthlib.flow import InstalledAppFlow
    flow = InstalledAppFlow.from_client_secrets_file(str(cf), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True, timeout_seconds=300)
    TOKEN.write_text(creds.to_json(), encoding="utf-8")
    return creds


def disconnect():
    try:
        TOKEN.unlink()
    except Exception:
        pass


def service(creds):
    from googleapiclient.discovery import build
    return build("calendar", "v3", credentials=creds, cache_discovery=False)


# ------------------------------------------------------------------ 표시용
def hm(t):
    ap = "오전" if t.hour < 12 else "오후"
    h = t.hour % 12 or 12
    return f"{ap} {h}시" + (f" {t.minute}분" if t.minute else "")


def day_label(d):
    return f"{d.month}/{d.day}({WD[d.weekday()]})"


def _local(x):
    """date/datetime → 로컬 aware datetime. 시간대 표시가 없는 값은 '그 날짜의' 로컬 규칙으로 해석 (서머타임 지역 대비)"""
    if isinstance(x, dt.datetime):
        return x.astimezone()
    return dt.datetime.combine(x, dt.time()).astimezone()


def when_of(item):
    """AI가 준 일정(start/end 문자열)을 구글 API 형식으로 다듬음. 흔한 실수를 여기서 바로잡음:
    시간대 누락(→ 내 시간대), 끝이 없거나 시작보다 이름(→ 1시간짜리 / 하루짜리), 종일 일정의 끝이 같은 날(→ 다음 날)"""
    start, end = str(item["start"]).strip(), str(item.get("end") or "").strip()
    if len(start) == 10:
        s = dt.date.fromisoformat(start)
        e = dt.date.fromisoformat(end[:10]) if end else s
        if e <= s:
            e = s + dt.timedelta(days=1)
        return {"start": {"date": s.isoformat()}, "end": {"date": e.isoformat()}}
    s = dt.datetime.fromisoformat(start).astimezone()
    e = dt.datetime.fromisoformat(end).astimezone() if len(end) > 10 else None
    if e is None or e <= s:
        e = s + dt.timedelta(hours=1)
    return {"start": {"dateTime": s.isoformat()}, "end": {"dateTime": e.isoformat()}}


def when_text(item):
    """확인창에 보여줄 문구: 요일 포함, 내 시간대 기준, 종일 일정은 실제 마지막 날까지"""
    w = when_of(item)
    s, e = w["start"], w["end"]
    if "date" in s:
        a = dt.date.fromisoformat(s["date"])
        b = dt.date.fromisoformat(e["date"]) - dt.timedelta(days=1)
        return f"{a}({WD[a.weekday()]}) 종일" + ("" if a == b else f" ~ {b}({WD[b.weekday()]})")
    a, b = dt.datetime.fromisoformat(s["dateTime"]), dt.datetime.fromisoformat(e["dateTime"])
    tail = hm(b) if a.date() == b.date() else f"{b:%m-%d}({WD[b.weekday()]}) {hm(b)}"
    return f"{a:%Y-%m-%d}({WD[a.weekday()]}) {hm(a)} ~ {tail}"


def parse_google(ev):
    s, e = ev.get("start", {}), ev.get("end", {})
    if "dateTime" in s:
        start = _local(dt.datetime.fromisoformat(s["dateTime"]))
        end = _local(dt.datetime.fromisoformat(e.get("dateTime", s["dateTime"])))
        all_day = False
    else:
        start = _local(dt.date.fromisoformat(s["date"]))
        end = _local(dt.date.fromisoformat(e.get("date", s["date"])))
        all_day = True
    return dict(id=ev["id"], title=(ev.get("summary") or "(제목 없음)").strip(),
                start=start, end=end, all_day=all_day,
                location=(ev.get("location") or "").strip(),
                kind=ev.get("eventType") or "default")      # default | focusTime | outOfOffice | ...


def declined(ev):
    return any(a.get("self") and a.get("responseStatus") == "declined"
               for a in ev.get("attendees", []))


_ical_seen = {}     # url → (ETag, Last-Modified, 본문 해시, 마지막으로 풀어낸 시각)


def fetch_ical(url, tmin, tmax, cached=False):
    """iCal 주소에서 일정 읽기. cached=True 면 내용이 지난번과 같을 때 None 을 돌려줌
    (몇 MB짜리 캘린더를 5~15분마다 통째로 다시 풀어내면 펫이 주기적으로 끊기고 데이터도 많이 씀).
    같아도 6시간에 한 번은 다시 풀어냄: 날짜가 지나면 반복 일정의 '다가오는 구간'이 달라지기 때문"""
    import hashlib
    import time
    import requests
    import icalendar
    import recurring_ical_events
    url = url.replace("webcal://", "https://")
    prev = _ical_seen.get(url) if cached else None
    if prev and time.time() - prev[3] > 6 * 3600:
        prev = None
    headers = {}
    if prev:
        if prev[0]:
            headers["If-None-Match"] = prev[0]
        if prev[1]:
            headers["If-Modified-Since"] = prev[1]
    r = requests.get(url, timeout=30, headers=headers)
    if prev and r.status_code == 304:
        return None
    r.raise_for_status()
    # 구글 피드는 받을 때마다 DTSTAMP 와 항목 순서가 달라져서, 그 부분을 빼고 순서를 맞춘 뒤 비교
    norm = re.sub(rb"(?m)^DTSTAMP[:;].*\r?\n", b"", r.content)
    norm = re.sub(rb"(?s)BEGIN:VTIMEZONE.*?END:VTIMEZONE\r?\n", b"", norm)
    digest = hashlib.sha1(b"".join(sorted(norm.split(b"BEGIN:VEVENT")))).hexdigest()
    if prev and prev[2] == digest:
        return None
    cal = icalendar.Calendar.from_ical(r.content)
    if cached:      # 설정 창의 '테스트'(cached=False)는 기록을 건드리지 않음
        _ical_seen[url] = (r.headers.get("ETag"), r.headers.get("Last-Modified"), digest, time.time())
    out = []
    for ev in recurring_ical_events.of(cal).between(tmin, tmax):
        ds = ev.get("DTSTART")
        if ds is None:
            continue
        s = ds.dt
        de = ev.get("DTEND")
        all_day = not isinstance(s, dt.datetime)
        if de is not None:
            e = de.dt
        else:
            e = s + (dt.timedelta(days=1) if all_day else dt.timedelta(hours=1))
        if ev.get("STATUS") and str(ev.get("STATUS")).upper() == "CANCELLED":
            continue
        start = _local(s)
        out.append(dict(id=f"{ev.get('UID')}|{start.isoformat()}",
                        title=str(ev.get("SUMMARY") or "(제목 없음)").strip(),
                        start=start, end=_local(e), all_day=all_day,
                        location=str(ev.get("LOCATION") or "").strip()))
    return out


# ------------------------------------------------------------------ 캘린더
class Calendar:
    def __init__(self, cfg):
        self.cfg = cfg
        self.events = []
        self.status = "미연결"
        self.error = ""
        self.loaded = False            # 첫 조회 시도가 끝났는지 (아침 브리핑이 일정을 기다릴지 판단)
        self.fetched_at = 0.0          # 일정을 마지막으로 제대로 받아온 시각
        self._wake = threading.Event()
        self._started = False

    @property
    def mode(self):
        return self.cfg["calendar"].get("mode", "none")

    def start(self):
        if not self._started:
            self._started = True
            threading.Thread(target=self._run, daemon=True).start()

    def refresh(self):
        self._wake.set()

    def connected(self):
        return self.status == "연결됨"

    def usable(self):
        """받아둔 일정 목록을 써도 되는지: 연결돼 있거나, 잠깐의 오류(오프라인·VPN 끊김) 중이지만
        12시간 안에 받아둔 목록이 있을 때. 알림·브리핑·AI 문맥은 이걸 기준으로 함"""
        import time
        if self.status == "연결됨":
            return True
        return self.mode != "none" and self.status == "오류" and time.time() - self.fetched_at < 12 * 3600

    def can_add(self):
        return self.mode == "oauth" and self.connected()

    def _run(self):
        fails = 0
        while True:
            try:
                self.fetch()
                fails = 0
            except Exception as e:
                self.status = "오류"
                self.error = str(e)[:300]
                fails += 1
            self.loaded = True
            mins = self.cfg["calendar"].get("refresh_minutes", 5)
            wait = (max(15, mins) if self.mode == "ical" else mins) * 60     # iCal 은 파일 전체를 받으므로 더 드물게
            if 0 < fails <= 4:              # 부팅 직후 인터넷이 아직 안 붙은 경우 등: 금방 다시 시도
                wait = min(wait, 30 * fails)
            self._wake.wait(wait)
            self._wake.clear()

    def fetch(self):
        c = self.cfg["calendar"]
        now = dt.datetime.now().astimezone()
        tmin = now - dt.timedelta(days=1)
        tmax = now + dt.timedelta(days=c.get("lookahead_days", 14))
        if self.mode == "oauth":
            out = self._fetch_google(tmin, tmax)
        elif self.mode == "ical":
            if not c.get("ical_url"):
                self.status = "미연결"
                return
            out = fetch_ical(c["ical_url"], tmin, tmax, cached=self.status == "연결됨")
            if out is None:
                self.error = ""
                self.fetched_at = now.timestamp()
                return                  # 지난번과 같은 내용 → 그대로 둠
        else:
            self.status = "사용 안 함"
            self.events = []
            return
        if out is None:
            return
        out.sort(key=lambda e: e["start"])
        self.events = out
        self.status = "연결됨"
        self.error = ""
        self.fetched_at = now.timestamp()

    def _fetch_google(self, tmin, tmax):
        if not TOKEN.exists():
            self.status = "미연결"
            return None
        creds = load_creds(False)
        if not creds:
            self.status = "미연결"
            return None
        svc = service(creds)
        out = []
        for cal_id in self.cfg["calendar"].get("calendars", ["primary"]):
            token = None
            while True:
                res = svc.events().list(calendarId=cal_id, timeMin=tmin.isoformat(),
                                        timeMax=tmax.isoformat(), singleEvents=True,
                                        orderBy="startTime", maxResults=250,
                                        pageToken=token).execute()
                for ev in res.get("items", []):
                    # 취소·거절한 일정과 '근무 위치'(사무실/집 표시)는 일정이 아니므로 뺌
                    if ev.get("status") == "cancelled" or declined(ev) or ev.get("eventType") == "workingLocation":
                        continue
                    out.append(parse_google(ev))
                token = res.get("nextPageToken")
                if not token:
                    break
        return out

    def upcoming(self, n=None):
        now = dt.datetime.now().astimezone()
        evs = [e for e in self.events if e["end"] > now]
        return evs[:n] if n else evs

    def add_event(self, item):
        """반환: ('api', 추가된 일정) 바로 추가됨 / ('browser', None) 브라우저에 추가 창을 띄움.
        날짜·시각은 when_of() 로 다듬어서 보냄 (확인창에 보여준 것과 같은 값)"""
        when = when_of(item)
        creds = load_creds(False) if self.mode == "oauth" else None
        if not creds:
            import webbrowser
            flat = dict(item, start=when["start"].get("date") or when["start"]["dateTime"],
                        end=when["end"].get("date") or when["end"]["dateTime"])
            webbrowser.open(template_url(flat))
            return "browser", None
        body = {"summary": item.get("summary") or "새 일정", **when}
        if item.get("location"):
            body["location"] = item["location"]
        cal_id = self.cfg["calendar"].get("calendars", ["primary"])[0]
        try:
            ev = service(creds).events().insert(calendarId=cal_id, body=body).execute()
        except Exception as e:
            reason = getattr(e, "reason", None)             # 구글 오류는 주소가 섞인 긴 문장이라 이유만 추림
            raise RuntimeError(str(reason or e)[:200]) from e
        self.refresh()
        try:
            return "api", parse_google(ev)
        except Exception:
            return "api", None


def describe(e):
    if e["all_day"]:
        days = (e["end"].date() - e["start"].date()).days
        span = "종일" if days <= 1 else f"종일, {days}일간"
        s = f"{e['start'].strftime('%Y-%m-%d')}({WD[e['start'].weekday()]}) {span}"
    else:
        end = e["end"].strftime("%H:%M")
        if e["end"].date() != e["start"].date():        # 여러 날에 걸친 일정은 끝 날짜도 (없으면 첫날에 끝난 걸로 읽힘)
            end = f"{e['end'].strftime('%m-%d')}({WD[e['end'].weekday()]}) {end}"
        s = (f"{e['start'].strftime('%Y-%m-%d')}({WD[e['start'].weekday()]}) "
             f"{e['start'].strftime('%H:%M')}~{end}")
    s += f" {plain(e['title'], 120)}"
    if e["location"]:
        s += f" @{plain(e['location'], 80)}"
    return s


def plain(text, limit=120):
    """남이 쓴 글(초대받은 일정의 제목·장소 등)을 AI에게 넘기기 전에 다듬음: 한 줄로, 길이 제한, 동작 태그 표시(<< >>) 무력화.
    (일정 제목에 '<<REMEMBER …>>' 같은 걸 심어 보내도 펫의 기억·알림이 조작되지 않게)"""
    return " ".join(str(text or "").replace("<<", "‹‹").replace(">>", "››").split())[:limit]


# ------------------------------------------------------------------ 알림
def load_sent():
    try:
        return json.loads(SENT.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_sent(sent):
    cutoff = (dt.datetime.now() - dt.timedelta(days=10)).timestamp()
    sent = {k: v for k, v in sent.items() if v > cutoff}
    SENT.write_text(json.dumps(sent, ensure_ascii=False), encoding="utf-8")
    return sent


def due_reminders(events, cfg, sent, now=None):
    """지금 띄워야 할 알림 [(key, 문구)]"""
    now = now or dt.datetime.now().astimezone()
    r = cfg.get("reminders", {})
    days_before = r.get("days_before", [2, 1, 0])
    hh, mm = map(int, r.get("day_notice_time", "09:00").split(":"))
    mins = sorted(r.get("minutes_before", [60, 10]))
    label = {0: "오늘", 1: "내일", 2: "모레"}
    out = []
    for e in events:
        if e.get("kind") in ("focusTime", "outOfOffice"):      # 집중 시간·부재중 블록은 알리지 않음 (AI 문맥에는 남김)
            continue
        st = e["start"]
        deadline = e["end"] if e["all_day"] else st
        if now >= deadline:
            continue
        base = f"{e['id']}|{st.isoformat()}"
        title = e["title"]
        when = "종일" if e["all_day"] else hm(st)

        for d in days_before:
            day = st.date() - dt.timedelta(days=d)
            fire = dt.datetime.combine(day, dt.time(hh, mm)).astimezone()
            if now.date() != day or now < fire:
                continue
            if d == 0 and not e["all_day"] and mins and (
                    st - fire <= dt.timedelta(minutes=max(mins))
                    or now >= st - dt.timedelta(minutes=max(mins))):
                continue  # '몇 분 전' 알림이 대신 뜨니까 생략
            key = f"{base}|d{d}"
            if key not in sent:
                out.append((key, f"{label.get(d, f'{d}일 뒤')} {when}\n'{title}' 있어!"))

        if not e["all_day"]:
            hit = [m for m in mins if st - dt.timedelta(minutes=m) <= now]
            if hit:
                m = min(hit)
                keys = [f"{base}|m{x}" for x in hit]
                if f"{base}|m{m}" not in sent:
                    left = max(1, round((st - now).total_seconds() / 60))       # 반올림 (버림이면 늘 59분·9분으로 보임)
                    txt = f"{left // 60}시간 {left % 60}분" if left >= 60 else f"{left}분"
                    txt = txt.replace(" 0분", "")
                    loc = f"\n장소: {e['location']}" if e["location"] else ""
                    # 시작 시각도 같이: 말풍선을 한참 뒤에 봐도 언제 일정인지 알 수 있게
                    out.append((keys, f"{txt} 뒤 ({hm(st)})\n'{title}' 시작해!{loc}"))
    return out
