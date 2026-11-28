# -*- coding: utf-8 -*-
"""캘린더 연결 (구글 OAuth / iCal 주소) + 알림 계산"""
import json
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
        except Exception:
            if not interactive:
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
    """date/datetime → 로컬 aware datetime"""
    if isinstance(x, dt.datetime):
        return (x if x.tzinfo else x.replace(tzinfo=dt.datetime.now().astimezone().tzinfo)).astimezone()
    return dt.datetime.combine(x, dt.time()).astimezone()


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
                location=(ev.get("location") or "").strip())


def declined(ev):
    return any(a.get("self") and a.get("responseStatus") == "declined"
               for a in ev.get("attendees", []))


def fetch_ical(url, tmin, tmax):
    import requests
    import icalendar
    import recurring_ical_events
    url = url.replace("webcal://", "https://")
    r = requests.get(url, timeout=30)
    r.raise_for_status()
    cal = icalendar.Calendar.from_ical(r.content)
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

    def can_add(self):
        return self.mode == "oauth" and self.connected()

    def _run(self):
        while True:
            try:
                self.fetch()
            except Exception as e:
                self.status = "오류"
                self.error = str(e)[:300]
            self._wake.wait(self.cfg["calendar"].get("refresh_minutes", 5) * 60)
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
            out = fetch_ical(c["ical_url"], tmin, tmax)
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
                    if ev.get("status") == "cancelled" or declined(ev):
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
        """반환: 'api' (바로 추가됨) 또는 'browser' (브라우저에 추가 창 띄움)"""
        creds = load_creds(False) if self.mode == "oauth" else None
        if not creds:
            import webbrowser
            webbrowser.open(template_url(item))
            return "browser"
        start = item["start"]
        end = item.get("end")
        if len(start) == 10:
            if not end:
                end = (dt.date.fromisoformat(start) + dt.timedelta(days=1)).isoformat()
            when = {"start": {"date": start}, "end": {"date": end}}
        else:
            if not end:
                end = (dt.datetime.fromisoformat(start) + dt.timedelta(hours=1)).isoformat()
            when = {"start": {"dateTime": start}, "end": {"dateTime": end}}
        body = {"summary": item.get("summary", "새 일정"), **when}
        if item.get("location"):
            body["location"] = item["location"]
        cal_id = self.cfg["calendar"].get("calendars", ["primary"])[0]
        service(creds).events().insert(calendarId=cal_id, body=body).execute()
        self.refresh()
        return "api"


def describe(e):
    if e["all_day"]:
        days = (e["end"].date() - e["start"].date()).days
        span = "종일" if days <= 1 else f"종일, {days}일간"
        s = f"{e['start'].strftime('%Y-%m-%d')}({WD[e['start'].weekday()]}) {span}"
    else:
        s = (f"{e['start'].strftime('%Y-%m-%d')}({WD[e['start'].weekday()]}) "
             f"{e['start'].strftime('%H:%M')}~{e['end'].strftime('%H:%M')}")
    s += f" {e['title']}"
    if e["location"]:
        s += f" @{e['location']}"
    return s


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
                    left = max(1, int((st - now).total_seconds() // 60))
                    txt = f"{left // 60}시간 {left % 60}분" if left >= 60 else f"{left}분"
                    txt = txt.replace(" 0분", "")
                    loc = f"\n장소: {e['location']}" if e["location"] else ""
                    out.append((keys, f"{txt} 뒤에\n'{title}' 시작해!{loc}"))
    return out
