# -*- coding: utf-8 -*-
"""모찌 - 바탕화면 위를 돌아다니는 AI 펫

조작
  왼쪽 클릭        : 쓰다듬기 / 말풍선 닫기
  더블 클릭        : 말 걸기 (AI)
  왼쪽 드래그      : 집어서 옮기기 (던지면 날아감)
  오른쪽 클릭      : 메뉴
"""
import ctypes
import datetime as dt
import json
import math
import os
import queue
import random
import re
import sys
import threading
import time
import tkinter as tk
import winsound
from pathlib import Path
from tkinter import messagebox

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import gcal          # noqa: E402
import memory        # noqa: E402
import providers     # noqa: E402
import settings      # noqa: E402
import sprite        # noqa: E402
from setup_ui import SetupWindow, CharacterPicker   # noqa: E402
from chat_ui import ChatWindow     # noqa: E402
from ui import C, PopupMenu        # noqa: E402

# 하나만 실행되게
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_mutex = _k32.CreateMutexW(None, False, "MochiDesktopPet")
if ctypes.get_last_error() == 183:
    sys.exit(0)

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

KEY = C["key"]
BODY = "#fff4e6"
LINE = "#5b463c"
CHEEK = "#ffb3c1"
EAR_IN = "#ffc9d4"
EYE = "#2d2320"
HEART = "#ff6b8a"
ZZZ = "#7b8cde"
ALERT = "#f0a020"
FPS_MS = 30
HUNGRY_AT = 9000
STICKY = ("alert", "list", "think", "answer")

LINES = {
    "hello": ["안녕!", "{name} 등장!", "반가워~"],
    "idle": ["심심해~", "뭐 해?", "놀아줘!", "흠흠~", "오늘도 화이팅", "...", "여기 좋다",
             "더블클릭하면 대화할 수 있어!"],
    "click": ["헤헤", "간지러워!", "좋아!", "또 해줘"],
    "grab": ["으앗!", "놔줘~", "높다!!", "어디 가?"],
    "land": ["아야", "휴~", "착지!", "어지러워.."],
    "eat": ["냠냠", "맛있다!", "더 줘", "배불러~"],
    "wake": ["으음..", "잘 잤다!", "몇 시야?"],
    "hungry": ["배고파...", "밥 줘!", "꼬르륵"],
    "follow": ["따라간다!", "기다려~"],
    "remember": ["기억해둘게!", "메모 완료!", "안 잊을게~"],
    "avoid": ["비켜줄게~", "방해 안 할게!", "여기 있을게"],
}


class RECT(ctypes.Structure):
    _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long),
                ("r", ctypes.c_long), ("b", ctypes.c_long)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("flags", ctypes.c_ulong),
                ("hwndActive", ctypes.c_void_p), ("hwndFocus", ctypes.c_void_p),
                ("hwndCapture", ctypes.c_void_p), ("hwndMenuOwner", ctypes.c_void_p),
                ("hwndMoveSize", ctypes.c_void_p), ("hwndCaret", ctypes.c_void_p),
                ("rcCaret", RECT)]


_u32 = ctypes.windll.user32
# 타이핑 감지용 키 (글자, 숫자, 스페이스, 엔터, 백스페이스, 기호). 마우스/수식키 제외
_TYPING_KEYS = list(range(0x08, 0x0E)) + list(range(0x20, 0x5B)) + list(range(0x60, 0x70)) + \
    list(range(0xBA, 0xC1)) + list(range(0xDB, 0xE3)) + [0x15, 0x19]


def work_area():
    r = RECT()
    _u32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)
    return r.l, r.t, r.r, r.b


def caret_pos():
    """포커스된 앱의 커서(캐럿) 화면 좌표. 못 얻으면 None (브라우저/전자앱은 보통 None)"""
    try:
        hwnd = _u32.GetForegroundWindow()
        if not hwnd:
            return None
        tid = _u32.GetWindowThreadProcessId(hwnd, None)
        gti = GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(gti)
        if not _u32.GetGUIThreadInfo(tid, ctypes.byref(gti)) or not gti.hwndCaret:
            return None
        pt = POINT(gti.rcCaret.l, gti.rcCaret.t)
        _u32.ClientToScreen(gti.hwndCaret, ctypes.byref(pt))
        return pt.x, pt.y
    except Exception:
        return None


def typing_now():
    """최근 폴링 이후 글자키가 눌렸는지"""
    try:
        return any(_u32.GetAsyncKeyState(k) & 0x8001 for k in _TYPING_KEYS)
    except Exception:
        return False


def mouse_down():
    return bool(_u32.GetAsyncKeyState(0x01) & 0x8000) or bool(_u32.GetAsyncKeyState(0x02) & 0x8000)


class Pet:
    def __init__(self, root, cfg):
        self.root = root
        self.cfg = cfg
        self.cal = gcal.Calendar(cfg)
        self.brain = providers.make(cfg)
        self.mem = memory.Memory()
        self.sent = gcal.load_sent()
        self.q = queue.Queue()
        self.alerts = []
        self.last_answer = ""
        self.chat = None
        self.settings_win = None

        root.title(self.name)
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.attributes("-transparentcolor", KEY)
        root.config(bg=KEY)

        S = self.S = max(1.0, root.winfo_fpixels("1i") / 96.0)
        self.W, self.H = int(300 * S), int(260 * S)
        self.margin = self.W / 2 - 60 * S
        self.c = tk.Canvas(root, width=self.W, height=self.H, bg=KEY,
                           highlightthickness=0, bd=0)
        self.c.pack()
        self.font = ("Malgun Gothic", -int(13 * S), "bold")

        self.L, self.T, self.R, self.B = work_area()
        self.x = float(random.uniform(self.minx, self.maxx))
        self.y = float(self.T - self.H // 2)
        self.vx = self.vy = 0.0
        self.dir = random.choice((-1, 1))
        self.state = "fall"
        self.timer = 0
        self.t = 0
        self.blink = 0
        self.squash = 0.0
        self.happy = 0
        self.particles = []
        self.bubble = None
        self.follow = False
        self.hunger = 0
        self.first_land = True
        self.drag = None
        self.dragged = False
        self.trail = []
        self.sprite = sprite.load(S, cfg)
        self.near_since = None      # 커서가 가까이 온 시각
        self.last_type = 0.0        # 마지막 타이핑 시각
        self.last_avoid_say = 0.0
        self.alpha = 1.0

        c = self.c
        c.bind("<ButtonPress-1>", self.on_press)
        c.bind("<B1-Motion>", self.on_drag)
        c.bind("<ButtonRelease-1>", self.on_release)
        c.bind("<Double-Button-1>", lambda e: self.open_chat())
        c.bind("<Button-3>", self.on_menu)

        self.chat = ChatWindow(root, self)
        self.cal.start()
        self.place()
        self.loop()

    def chat_visible(self):
        return self.chat is not None and self.chat.visible

    # ------------------------------------------------------------ settings
    @property
    def name(self):
        return self.cfg["pet"]["name"]

    def apply(self, cfg):
        self.cfg = cfg
        self.cal.cfg = cfg
        self.cal.status = "미연결"
        self.cal.refresh()
        self.brain = providers.make(cfg)
        self.sprite = sprite.load(self.S, cfg)
        self.root.title(self.name)
        self.show_window()
        self.happy = 40
        self.add_hearts(3)
        self.show(f"{self.name} 준비 완료!" if self.brain else f"{self.name}야! AI 없이 돌아다닐게~", "talk", 90)

    def show_window(self):
        self.root.deiconify()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-transparentcolor", KEY)
        self.place()

    def open_settings(self):
        if self.settings_win is not None and self.settings_win.winfo_exists():
            self.settings_win.focus_force()
            return
        self.settings_win = SetupWindow(self.root, self.cfg, self.apply, first_run=False)

    def open_picker(self):
        if self.settings_win is not None and self.settings_win.winfo_exists():
            self.settings_win.focus_force()
            return
        self.settings_win = CharacterPicker(self.root, self.cfg, self.apply)

    # ------------------------------------------------------------ helpers
    @property
    def ground(self):
        return self.B - self.H

    @property
    def minx(self):
        return self.L - self.margin

    @property
    def maxx(self):
        return self.R - self.W + self.margin

    def place(self):
        self.root.geometry(f"{self.W}x{self.H}+{int(self.x)}+{int(self.y)}")

    def sticky(self):
        return self.bubble is not None and self.bubble["kind"] in STICKY

    def say(self, kind, frames=90):
        if not self.sticky():
            text = random.choice(LINES[kind]).replace("{name}", self.name)
            self.bubble = dict(text=text, frames=frames, kind="talk")

    def show(self, text, kind, frames=None):
        self.bubble = dict(text=text, frames=frames, kind=kind)

    def set_state(self, st, frames):
        self.state, self.timer = st, frames

    def body_center(self):
        return self.W / 2, self.H - 50 * self.S

    def add_hearts(self, n=3):
        S = self.S
        cx, cy = self.body_center()
        for _ in range(n):
            self.particles.append(dict(
                k="heart", x=cx + random.uniform(-25, 25) * S, y=cy - 30 * S,
                vx=random.uniform(-0.4, 0.4) * S, vy=-random.uniform(0.8, 1.6) * S,
                life=random.randint(40, 60), size=random.uniform(5, 8) * S))

    def add_z(self):
        S = self.S
        cx, cy = self.body_center()
        self.particles.append(dict(k="z", x=cx + 28 * S, y=cy - 30 * S,
                                   vx=0.5 * S, vy=-0.7 * S, life=70, size=10 * S))

    def jump(self, power=13):
        if self.state in ("fall", "grab"):
            return
        self.vy = -power * self.S
        self.vx = self.dir * random.uniform(0, 4) * self.S
        self.set_state("fall", 0)

    def holding(self):
        return (self.chat_visible() or (self.brain is not None and self.brain.busy)
                or (self.bubble is not None and self.bubble["kind"] in ("alert", "list")))

    # ------------------------------------------------------------ 커서/타이핑 피하기
    def avoid_zones(self):
        """피해야 할 원들 [(x, y, 반지름)]"""
        S = self.S
        now = time.time()
        if self.drag or self.chat_visible():
            self.near_since = None
            return []
        if self.t % 3 == 0 and typing_now():
            self.last_type = now
        mx, my = self.root.winfo_pointerxy()
        px, py = self.x + self.W / 2, self.y + self.H - 60 * S
        zones = []
        # 마우스: 가까이 온 뒤 잠깐(클릭하려는 건지 보고) 지나도 그대로면 비킴
        if math.hypot(mx - px, my - py) < 160 * S:
            self.near_since = self.near_since or now
            if now - self.near_since > 0.8 and not mouse_down():
                zones.append((mx, my, 160 * S))
        else:
            self.near_since = None
        # 타이핑: 캐럿 위치를 알면 거기, 모르면 커서 위치를 입력 위치로 추정
        if now - self.last_type < 3.0:
            cp = caret_pos()
            zones.append((cp[0], cp[1], 240 * S) if cp else (mx, my, 240 * S))
        return zones

    def in_zone(self, zones):
        S = self.S
        px, py = self.x + self.W / 2, self.y + self.H - 60 * S
        worst = None
        for zx, zy, r in zones:
            # 펫 몸 크기만큼 여유를 둠
            if math.hypot(zx - px, zy - py) < r + 50 * S:
                if worst is None or r > worst[2]:
                    worst = (zx, zy, r)
        return worst

    def set_alpha(self, a):
        a = round(a, 2)
        if a != self.alpha:
            self.alpha = a
            try:
                self.root.attributes("-alpha", a)
            except Exception:
                pass

    # ------------------------------------------------------------ events
    def on_press(self, e):
        self.drag = (e.x_root - self.x, e.y_root - self.y)
        self.press_at = (e.x_root, e.y_root)
        self.dragged = False
        self.trail = [(e.x_root, e.y_root)]

    def on_drag(self, e):
        if not self.drag:
            return
        px, py = self.press_at
        if not self.dragged and math.hypot(e.x_root - px, e.y_root - py) > 6 * self.S:
            self.dragged = True
            self.set_state("grab", 0)
            self.say("grab", 60)
        if self.dragged:
            self.x = min(max(e.x_root - self.drag[0], self.minx), self.maxx)
            self.y = min(max(e.y_root - self.drag[1], self.T - self.H / 2), self.ground)
            self.trail = (self.trail + [(e.x_root, e.y_root)])[-5:]

    def on_release(self, e):
        if self.dragged:
            (x0, y0), (x1, y1) = self.trail[0], self.trail[-1]
            n = max(1, len(self.trail) - 1)
            lim = 30 * self.S
            self.vx = max(-lim, min(lim, (x1 - x0) / n))
            self.vy = max(-lim, min(lim, (y1 - y0) / n))
            self.set_state("fall", 0)
        else:
            if self.bubble and self.bubble["kind"] in ("alert", "list", "answer"):
                if self.bubble["kind"] == "answer":
                    self.open_chat()
                self.bubble = None
            elif self.state == "sleep":
                self.set_state("idle", 60)
                self.say("wake")
            else:
                self.say("click", 60)
            self.squash = 0.2
            self.happy = 40
            self.add_hearts(3)
        self.drag = None
        self.dragged = False

    def on_menu(self, e):
        ai = providers.PROVIDERS.get(self.cfg["ai"]["provider"], "연결 안 됨")
        cal = self.cal.status if self.cal.mode != "none" else "사용 안 함"
        items = [
            ("대화창 숨기기" if self.chat_visible() else "대화창 열기  (더블클릭)", self.toggle_chat),
            ("다가오는 일정", self.show_upcoming),
            ("-",),
            ("밥 주기", self.feed, "#f6b26b"),
            ("점프!", self.jump, "#f6b26b"),
            ("따라와 모드 끄기" if self.follow else "따라와 모드 켜기", self.toggle_follow, "#f6b26b"),
            ("깨우기" if self.state == "sleep" else "재우기", self.toggle_sleep, "#f6b26b"),
            ("-",),
            (f"#AI: {ai}   ·   캘린더: {cal}",),
            ("캐릭터 바꾸기", self.open_picker, "#7b8cde"),
            ("설정 / 계정 연결", self.open_settings, "#7b8cde"),
            ("캘린더 새로고침", self.cal.refresh, "#7b8cde"),
            ("대화 새로 시작", self.new_chat, "#7b8cde"),
            ("-",),
            ("잘 가 (종료)", self.root.destroy, "#e06c6c"),
        ]
        PopupMenu(self.root, items, e.x_root, e.y_root, self.S)

    def feed(self):
        if self.state in ("fall", "grab"):
            return
        self.set_state("eat", 150)

    def toggle_follow(self):
        self.follow = not self.follow
        if self.follow:
            self.say("follow", 60)
        elif self.state == "walk":
            self.set_state("idle", 60)

    def toggle_sleep(self):
        if self.state == "sleep":
            self.set_state("idle", 60)
            self.say("wake")
        elif self.state not in ("fall", "grab"):
            self.set_state("sleep", random.randint(400, 800))

    def new_chat(self):
        if self.brain:
            self.brain.reset()
        self.show("새 마음으로 대화하자!", "talk", 80)

    # ------------------------------------------------------------ calendar
    def show_upcoming(self):
        if self.cal.mode == "none":
            self.show("캘린더가 꺼져 있어.\n설정에서 연결해줘!", "list")
            return
        if not self.cal.connected():
            msg = ("캘린더가 아직 연결 안 됐어.\n설정에서 연결해줘!"
                   if self.cal.status == "미연결" else f"캘린더 오류가 났어 ㅠㅠ\n{self.cal.error[:80]}")
            self.show(msg, "list")
            return
        evs = self.cal.upcoming(4)
        if not evs:
            self.show("2주 안에 일정이 없어!\n푹 쉬어~", "list")
            return
        lines = []
        for e in evs:
            when = "종일" if e["all_day"] else gcal.hm(e["start"])
            lines.append(f"{gcal.day_label(e['start'])} {when}  {e['title']}")
        self.show("\n".join(lines), "list")

    def check_reminders(self):
        if not self.cal.connected():
            return
        due = gcal.due_reminders(self.cal.events, self.cfg, self.sent)
        if not due:
            return
        now = time.time()
        for keys, msg in due:
            for k in (keys if isinstance(keys, list) else [keys]):
                self.sent[k] = now
            self.alerts.append(msg)
        self.sent = gcal.save_sent(self.sent)

    def pop_alert(self):
        if not self.alerts or (self.bubble and self.bubble["kind"] in ("alert", "think")):
            return
        msg = self.alerts.pop(0)
        self.show(msg, "alert")
        if self.chat_visible():
            self.chat.system_line("알림: " + msg.replace("\n", " "))
        try:
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            pass
        if self.state == "sleep":
            self.set_state("idle", 60)
        if self.state not in ("fall", "grab"):
            self.jump(9)

    # ------------------------------------------------------------ chat (AI)
    def context(self):
        now = dt.datetime.now().astimezone()
        off = now.strftime("%z")
        lines = [f"현재 시각: {now.strftime('%Y-%m-%d')}({gcal.WD[now.weekday()]}) "
                 f"{now.strftime('%H:%M')}, 시간대 오프셋 {off[:3]}:{off[3:]}", ""]
        lines.append(self.mem.context())
        lines.append("")
        if self.cal.connected():
            evs = self.cal.upcoming()[:40]
            lines.append(f"다가오는 캘린더 일정 ({self.cfg['calendar'].get('lookahead_days', 14)}일 이내):")
            lines += [f"- {gcal.describe(e)}" for e in evs] or ["- (없음)"]
            if not self.cal.can_add():
                lines.append("(일정 추가는 브라우저 창으로 진행됨)")
        else:
            lines.append("캘린더: 연결 안 됨 (일정 목록을 알 수 없음. 일정 추가는 브라우저 창으로 가능)")
        return "\n".join(lines)

    def open_chat(self):
        if self.brain is None:
            self.show("아직 AI가 연결 안 됐어.\n설정 화면 열어줄게!", "talk", 120)
            self.open_settings()
            return
        if self.bubble and self.bubble["kind"] in ("talk", "answer"):
            self.bubble = None
        self.chat.open()

    def toggle_chat(self):
        if self.chat_visible():
            self.chat.hide()
        else:
            self.open_chat()

    def send_chat(self, text):
        """대화창에서 보낸 메시지"""
        text = text.strip()
        if not text or self.brain is None:
            return
        ctx = self.context()
        if self.brain.ask(text, ctx, lambda a, err: self.q.put(("answer", a, err))):
            self.mem.log("user", text)
            self.chat.set_thinking(True)
            if not self.chat_visible():
                self.show("", "think")

    def handle_answer(self, ans, err):
        actions, facts = [], []
        for m in re.finditer(r"<<ADD_EVENT\s*(\{.*?\})\s*>>", ans, re.S):
            try:
                actions.append(json.loads(m.group(1)))
            except Exception:
                pass
        for m in re.finditer(r"<<REMEMBER\s+(.*?)>>", ans, re.S):
            facts.append(m.group(1))
        clean = re.sub(r"<<(ADD_EVENT|REMEMBER).*?>>", "", ans, flags=re.S).strip() or "확인창 띄웠어!"
        self.last_answer = clean
        self.chat.set_thinking(False)
        if not err:
            self.mem.log("assistant", clean)
            self.chat.add("assistant", clean, dt.datetime.now(), dt.date.today().isoformat())
        else:
            self.chat.system_line(clean)
        if self.chat_visible():
            self.bubble = None
        else:
            shown = clean if len(clean) <= 110 else clean[:105] + "…\n(클릭하면 대화창)"
            self.show(shown, "answer", min(1500, 200 + len(shown) * 8))
        self.happy = 0 if err else 40
        if any(self.mem.remember(f) for f in facts):
            self.add_hearts(2)
        for a in actions:
            self.root.after(400, lambda a=a: self.confirm_add(a))

    def confirm_add(self, item):
        def fmt(s):
            s = s or ""
            if len(s) == 10:
                return s
            try:
                d = dt.datetime.fromisoformat(s)
                return f"{d.strftime('%Y-%m-%d')} {gcal.hm(d)}"
            except Exception:
                return s
        direct = self.cal.can_add()
        msg = (("이 일정을 구글 캘린더에 추가할까?" if direct else
                "구글 캘린더 '일정 추가' 창을 브라우저에 띄울까?\n(내용은 채워져 있고 저장만 누르면 돼)") +
               f"\n\n제목: {item.get('summary', '')}\n"
               f"시작: {fmt(item.get('start'))}\n"
               f"끝: {fmt(item.get('end'))}")
        if item.get("location"):
            msg += f"\n장소: {item['location']}"
        if not messagebox.askyesno(self.name, msg, parent=self.root):
            self.show("알겠어, 안 넣을게!", "talk", 80)
            return

        def run():
            try:
                how = self.cal.add_event(item)
                self.q.put(("added", "캘린더에 넣었어!" if how == "api"
                            else "브라우저에 띄웠어!\n저장만 눌러줘", False))
            except Exception as e:
                self.q.put(("added", f"추가 실패 ㅠㅠ\n{str(e)[:80]}", True))
        threading.Thread(target=run, daemon=True).start()

    def show_last_answer(self):
        messagebox.showinfo(f"{self.name}의 대답", self.last_answer, parent=self.root)

    # ------------------------------------------------------------ 웹 채팅으로 이어가기
    def transcript(self, n):
        lines = []
        for item in self.mem.history[-n:]:
            who = "나" if item["role"] == "user" else self.name
            lines.append(f"{who}: {item['text']}")
        return "\n".join(lines)

    def handoff(self, target):
        """지금까지 대화를 가지고 claude.ai / chatgpt.com 새 대화 열기 (내용은 입력칸에 채워짐)"""
        import webbrowser
        from urllib.parse import quote
        facts = "\n".join(f"- {f}" for f in self.mem.facts[-30:])
        full = (f"[바탕화면 펫 '{self.name}'과 나눈 대화를 이어서 도와줘. 아래는 지금까지의 맥락이야.]\n\n"
                + (f"기억해둔 것:\n{facts}\n\n" if facts else "")
                + "최근 대화:\n" + self.transcript(60) + "\n\n이어서 질문할게.")
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(full)
        except Exception:
            pass
        if target is None:
            self.chat.system_line("대화 전체를 클립보드에 복사했어요. 원하는 곳에 붙여넣으세요.")
            return
        # URL에는 길이 제한이 있어서 최근 것만 넣고, 전체는 클립보드에
        short = (f"[바탕화면 펫 '{self.name}'과 나눈 대화를 이어서 도와줘.]\n"
                 + (f"기억: {'; '.join(self.mem.facts[-8:])}\n" if facts else "")
                 + "최근 대화:\n" + self.transcript(12))
        short = short[:1800]
        if target == "claude":
            url = "https://claude.ai/new?q=" + quote(short)
            site = "claude.ai"
        else:
            url = "https://chatgpt.com/?q=" + quote(short)
            site = "chatgpt.com"
        webbrowser.open(url)
        self.chat.system_line(f"{site}에 새 대화를 열었어요. 최근 내용이 채워져 있고, 전체 대화는 클립보드에 복사해뒀어요"
                              "(길면 붙여넣기). 거기선 그 사이트 계정으로 로그인해야 해요.")

    def drain_queue(self):
        while True:
            try:
                kind, text, err = self.q.get_nowait()
            except queue.Empty:
                return
            if kind == "answer":
                self.handle_answer(text, err)
            elif kind == "added":
                self.chat.system_line(text.replace("\n", " "))
                if not self.chat_visible():
                    self.show(text, "answer", 150)
                if not err:
                    self.happy = 60
                    self.add_hearts(4)

    # ------------------------------------------------------------ logic
    def choose(self):
        if self.follow:
            opts = [("idle", 60), ("sit", 30), ("jump", 10)]
        else:
            opts = [("walk", 40), ("idle", 30), ("sit", 15), ("jump", 6), ("sleep", 4)]
        st = random.choices([o[0] for o in opts], [o[1] for o in opts])[0]
        if self.state == "sleep":
            self.say("wake")
            st = "idle"
        if st == "walk":
            self.dir = random.choice((-1, 1))
            self.set_state("walk", random.randint(60, 220))
        elif st == "idle":
            self.set_state("idle", random.randint(60, 160))
            if random.random() < 0.25:
                self.say("hungry" if self.hunger > HUNGRY_AT else "idle")
            if random.random() < 0.3:
                self.dir = -self.dir
        elif st == "sit":
            self.set_state("sit", random.randint(100, 260))
        elif st == "sleep":
            self.set_state("sleep", random.randint(300, 700))
        elif st == "jump":
            self.jump(random.uniform(9, 14))

    def update(self):
        S = self.S
        self.t += 1
        self.hunger += 1
        if self.t % 200 == 0:
            self.L, self.T, self.R, self.B = work_area()
        if self.t % 150 == 0 and (self.settings_win is None or not self.settings_win.winfo_exists()):
            self.root.attributes("-topmost", True)
            self.root.lift()
        if self.t % 330 == 5:
            self.check_reminders()
        self.drain_queue()
        if not self.first_land:
            self.pop_alert()

        if self.blink > 0:
            self.blink -= 1
        elif random.random() < 0.012:
            self.blink = 6
        self.squash = max(0.0, self.squash - 0.03)
        self.happy = max(0, self.happy - 1)
        if self.bubble and self.bubble["frames"] is not None:
            self.bubble["frames"] -= 1
            if self.bubble["frames"] <= 0:
                self.bubble = None
        if self.bubble and self.bubble["kind"] == "think" and \
                (self.brain is None or not self.brain.busy) and self.q.empty():
            self.bubble = None
        for p in self.particles:
            p["x"] += p["vx"]
            p["y"] += p["vy"]
            p["life"] -= 1
        self.particles = [p for p in self.particles if p["life"] > 0]
        if self.hunger > HUNGRY_AT and self.t % 1500 == 0 and self.state != "sleep":
            self.say("hungry")

        if self.drag and self.dragged:
            return
        st = self.state

        if st == "fall":
            self.set_alpha(1.0)
            self.vy += 0.9 * S
            self.x += self.vx
            self.y += self.vy
            self.vx *= 0.99
            if self.x < self.minx:
                self.x, self.vx = self.minx, abs(self.vx) * 0.6
            elif self.x > self.maxx:
                self.x, self.vx = self.maxx, -abs(self.vx) * 0.6
            if self.y < self.T - self.H / 2:
                self.y, self.vy = self.T - self.H / 2, abs(self.vy) * 0.3
            if self.vx:
                self.dir = 1 if self.vx > 0 else -1
            if self.y >= self.ground:
                impact = self.vy
                self.y, self.vx, self.vy = self.ground, 0.0, 0.0
                self.squash = min(0.35, impact / (45 * S))
                self.set_state("idle", random.randint(40, 90))
                if self.first_land:
                    self.first_land = False
                    self.say("hello")
                elif impact > 22 * S:
                    self.say("land")
            return

        self.y = self.ground

        # 커서/타이핑 영역 피하기 (못 피하는 동안엔 반투명)
        zones = self.avoid_zones()
        zone = self.in_zone(zones)
        self.set_alpha(0.4 if zone else 1.0)
        if zone and st not in ("eat",):
            zx = zone[0]
            px = self.x + self.W / 2
            if st != "flee":
                self.dir = -1 if zx > px else 1 if zx < px else random.choice((-1, 1))
                self.set_state("flee", 0)
                if time.time() - self.last_avoid_say > 30:
                    self.last_avoid_say = time.time()
                    self.say("avoid", 60)
            self.x += self.dir * 4.2 * S
            if self.x <= self.minx:
                self.x, self.dir = self.minx, 1
            elif self.x >= self.maxx:
                self.x, self.dir = self.maxx, -1
            return
        if st == "flee":
            self.set_state("idle", random.randint(40, 90))
            st = "idle"

        if self.holding() and st != "eat":
            if st in ("walk", "sleep"):
                self.set_state("idle", 60)
            return

        self.timer -= 1

        if self.follow and st not in ("sleep", "eat"):
            mx, _ = self.root.winfo_pointerxy()
            target = mx - self.W / 2
            if abs(target - self.x) > 30 * S:
                self.dir = 1 if target > self.x else -1
                if st != "walk":
                    self.set_state("walk", 10 ** 6)
                st = "walk"
            elif st == "walk":
                self.set_state("idle", 60)
                self.happy = 20
                st = "idle"

        if st == "walk":
            speed = (3.4 if self.follow else 2.0) * S
            self.x += self.dir * speed
            if self.x <= self.minx:
                self.x, self.dir = self.minx, 1
            elif self.x >= self.maxx:
                self.x, self.dir = self.maxx, -1
        elif st == "sleep":
            if self.t % 45 == 0:
                self.add_z()
        elif st == "eat":
            if self.timer <= 0:
                self.hunger = 0
                self.happy = 60
                self.add_hearts(5)
                self.say("eat")
                self.set_state("idle", 90)
                return

        if self.timer <= 0:
            self.choose()

    # ------------------------------------------------------------ drawing
    def draw_heart(self, x, y, s, color=HEART):
        c = self.c
        c.create_oval(x - s, y - s * 0.6, x, y + s * 0.4, fill=color, outline="")
        c.create_oval(x, y - s * 0.6, x + s, y + s * 0.4, fill=color, outline="")
        c.create_polygon(x - s * 0.95, y, x + s * 0.95, y, x, y + s * 1.1,
                         fill=color, outline="")

    def draw(self):
        c, S, st, t = self.c, self.S, self.state, self.t
        c.delete("all")
        W, H = self.W, self.H
        cx = W / 2
        base = H - 12 * S
        bw, bh = 46 * S, 37 * S
        thinking = self.bubble is not None and self.bubble["kind"] == "think"

        sx = 1 + self.squash
        sy = 1 - self.squash
        hop = 0.0
        if st in ("walk", "flee"):
            hop = abs(math.sin(t * 0.25)) * 5 * S
            sy *= 1 + 0.03 * math.sin(t * 0.5)
        elif st in ("idle", "sit", "eat"):
            sy *= 1 + 0.025 * math.sin(t * (0.3 if thinking else 0.12))
        elif st == "sleep":
            sy *= 0.9 + 0.035 * math.sin(t * 0.06)
            sx *= 1.05
        elif st == "grab":
            sx, sy = 0.88, 1.12
        elif st == "fall":
            sx, sy = (0.92, 1.08) if self.vy < 0 else (1.0, 1.0)
        if st == "sit":
            sy *= 0.93
            sx *= 1.04

        feet_h = 0 if st in ("sit", "sleep") else 4 * S
        bottom = base - hop - feet_h
        cy = bottom - bh * sy
        top = cy - bh * sy

        if st != "grab":
            above = max(0.0, self.ground - self.y)
            k = max(0.35, 1 - above / (350 * S))
            c.create_oval(cx - 38 * S * k, base - 4 * S, cx + 38 * S * k, base + 5 * S,
                          fill="#555555", outline="", stipple="gray50")

        drawn = self.sprite is None
        if not drawn:
            img, iw, ih = self.sprite.frame(sx, sy, self.dir < 0)
            c.create_image(cx, bottom, image=img, anchor="s")
            top = bottom - ih
            if st == "sleep":
                c.create_oval(cx - 30 * S, bottom - 8 * S, cx + 30 * S, bottom + 2 * S,
                              fill="", outline="")

        if drawn and st not in ("sit", "sleep"):
            for i, side in enumerate((-1, 1)):
                fx = cx + side * 20 * S
                lift = 0.0
                if st in ("walk", "flee"):
                    lift = max(0.0, math.sin(t * 0.25 + i * math.pi)) * 5 * S
                fy = base - hop - lift
                if st in ("grab", "fall"):
                    fy = bottom + 10 * S + math.sin(t * 0.4 + i * math.pi) * 3 * S
                c.create_oval(fx - 8 * S, fy - 9 * S, fx + 8 * S, fy,
                              fill=BODY, outline=LINE, width=2 * S)

        droop = 8 * S if st == "sleep" else 0
        wiggle = math.sin(t * 0.3) * 2 * S if st in ("walk", "grab") or thinking else 0
        for side in ((-1, 1) if drawn else ()):
            ex = cx + side * 26 * S * sx
            ey = top + 10 * S
            tipx = ex + side * 10 * S + wiggle
            tipy = top - 14 * S + droop
            c.create_polygon(ex - 13 * S, ey, tipx, tipy, ex + 13 * S, ey,
                             fill=BODY, outline=LINE, width=2 * S, smooth=True)
            c.create_polygon(ex - 6 * S, ey - 2 * S, (ex + tipx) / 2 + side * 2 * S,
                             (ey + tipy) / 2, ex + 6 * S, ey - 2 * S,
                             fill=EAR_IN, outline="", smooth=True)

        if drawn:
            c.create_oval(cx - bw * sx, cy - bh * sy, cx + bw * sx, cy + bh * sy,
                          fill=BODY, outline=LINE, width=2.5 * S)

        face_x = self.dir * 5 * S
        lx = ly = 0.0
        if thinking:
            face_x = 0
            lx, ly = 2.5 * S * math.sin(t * 0.05), -3 * S
        elif st in ("walk", "flee"):
            lx = self.dir * 2.5 * S
        elif st in ("idle", "sit", "fall"):
            mx, my = self.root.winfo_pointerxy()
            dx = mx - (self.x + cx)
            dy = my - (self.y + cy)
            d = math.hypot(dx, dy) or 1
            lx, ly = dx / d * 3.5 * S, dy / d * 3 * S
            face_x = max(-6 * S, min(6 * S, dx / 40))

        fcx = cx + face_x
        eye_y = cy - 3 * S
        for side in ((-1, 1) if drawn else ()):
            ex = fcx + side * 16 * S
            c.create_oval(ex + side * 5 * S - 7 * S, eye_y + 8 * S,
                          ex + side * 5 * S + 7 * S, eye_y + 15 * S,
                          fill=CHEEK, outline="")
            exx, eyy = ex + lx, eye_y + ly
            if st == "sleep" or (self.blink and st != "grab"):
                c.create_line(exx - 5 * S, eyy, exx, eyy + 3 * S, exx + 5 * S, eyy,
                              fill=EYE, width=2.5 * S, smooth=True, capstyle="round")
            elif st == "grab":
                c.create_line(ex + side * 4 * S, eye_y - 4 * S, ex - side * 3 * S, eye_y,
                              ex + side * 4 * S, eye_y + 4 * S,
                              fill=EYE, width=2.5 * S, capstyle="round", joinstyle="round")
            elif self.happy:
                c.create_line(ex - 5 * S, eye_y + 2 * S, ex, eye_y - 3 * S, ex + 5 * S,
                              eye_y + 2 * S, fill=EYE, width=2.5 * S,
                              capstyle="round", joinstyle="round")
            else:
                c.create_oval(exx - 4.5 * S, eyy - 6 * S, exx + 4.5 * S, eyy + 6 * S,
                              fill=EYE, outline="")
                c.create_oval(exx - 2.5 * S, eyy - 4.5 * S, exx + 0.5 * S, eyy - 1.5 * S,
                              fill="white", outline="")

        mx_, my_ = fcx, eye_y + 10 * S
        if not drawn:
            pass
        elif st == "eat":
            open_ = (math.sin(t * 0.45) + 1) / 2
            c.create_oval(mx_ - 4 * S, my_ - 1 * S, mx_ + 4 * S, my_ + (2 + 5 * open_) * S,
                          fill="#c0505e", outline=LINE, width=1.5 * S)
        elif (st in ("grab", "fall") and self.vy >= 0) or \
                (self.bubble and self.bubble["kind"] == "alert"):
            c.create_oval(mx_ - 3 * S, my_ - 1 * S, mx_ + 3 * S, my_ + 5 * S,
                          fill="#c0505e", outline=LINE, width=1.5 * S)
        elif st == "sleep" or thinking:
            c.create_line(mx_ - 3 * S, my_ + 2 * S, mx_ + 3 * S, my_ + 2 * S,
                          fill=LINE, width=2 * S, capstyle="round")
        else:
            c.create_line(mx_ - 6 * S, my_, mx_ - 3 * S, my_ + 3 * S, mx_, my_,
                          mx_ + 3 * S, my_ + 3 * S, mx_ + 6 * S, my_,
                          fill=LINE, width=2 * S, smooth=True, capstyle="round")

        if st == "eat":   # 주먹밥 (이미지 캐릭터도 같이 먹음)
            left = max(0.0, self.timer / 150)
            s = (8 + 10 * left) * S
            ox, oy = fcx + self.dir * 4 * S, cy + 24 * S
            c.create_polygon(ox, oy - s, ox - s, oy + s * 0.7, ox + s, oy + s * 0.7,
                             fill="white", outline=LINE, width=2 * S, smooth=True)
            c.create_rectangle(ox - s * 0.45, oy + s * 0.05, ox + s * 0.45, oy + s * 0.75,
                               fill="#2f3b2f", outline="")

        for p in self.particles:
            fade = min(1.0, p["life"] / 20)
            if p["k"] == "heart":
                self.draw_heart(p["x"], p["y"], p["size"] * (0.5 + 0.5 * fade))
            else:
                size = int(p["size"] * (1.6 - p["life"] / 70 * 0.6))
                c.create_text(p["x"], p["y"], text="z", fill=ZZZ,
                              font=("Arial", -size, "bold"))

        if self.bubble:
            b = self.bubble
            txt = b["text"]
            if b["kind"] == "think":
                txt = "생각 중" + "." * (1 + (t // 12) % 3)
            border = ALERT if b["kind"] == "alert" else LINE
            bw_ = (2.5 if b["kind"] == "alert" else 1.5) * S
            pad = 8 * S
            tail_h = 8 * S
            bottom_y = top - 18 * S - tail_h
            tid = c.create_text(cx, bottom_y - pad / 1.4, text=txt, font=self.font,
                                fill=LINE, width=int(230 * S), justify="center", anchor="s")
            x0, y0, x1, y1 = c.bbox(tid)
            vis_l = max(4, self.L - self.x + 4)
            vis_r = min(W - 4, self.R - self.x - 4)
            shift = 0.0
            if x0 - pad < vis_l:
                shift = vis_l - (x0 - pad)
            elif x1 + pad > vis_r:
                shift = vis_r - (x1 + pad)
            c.move(tid, shift, 0)
            x0, x1 = x0 + shift, x1 + shift
            ry0, ry1 = y0 - pad / 1.4, y1 + pad / 1.4
            tx = min(max(cx, x0 + 4 * S), x1 - 4 * S)
            c.create_polygon(tx - 6 * S, ry1 - 1, tx + 6 * S, ry1 - 1, tx, ry1 + tail_h,
                             fill="white", outline=border, width=bw_)
            c.create_rectangle(x0 - pad, ry0, x1 + pad, ry1,
                               fill="white", outline=border, width=bw_)
            c.create_line(tx - 5 * S, ry1, tx + 5 * S, ry1, fill="white", width=bw_ + 1)
            c.tag_raise(tid)
            if b["kind"] == "alert":
                c.create_text(x0 - pad + 2 * S, ry0 + 1 * S, text="!", fill=ALERT,
                              font=("Arial Black", -int(16 * S)), anchor="center")

    # ------------------------------------------------------------ main loop
    def loop(self):
        try:
            self.update()
            self.draw()
            self.place()
        except tk.TclError:
            return
        self.root.after(FPS_MS, self.loop)


def main():
    cfg = settings.load()
    root = tk.Tk()
    pet = Pet(root, cfg)
    if not cfg.get("setup_done"):
        root.withdraw()
        pet.settings_win = SetupWindow(root, cfg, pet.apply, first_run=True)
    root.mainloop()


if __name__ == "__main__":
    main()
