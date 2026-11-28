# -*- coding: utf-8 -*-
"""대화창: 둥근 말풍선, 크기 조절, 스트리밍 표시, 클릭 복사

그리기 원칙 (대화창이 멈칫하지 않게):
- 창이 화면에 없을 때는 '전체 다시 그리기'를 하지 않고 표시만 해둠 (self._ok = False).
  처음 열 때(또는 다시 열 때) 실제 폭으로 딱 한 번 그림. 한 번도 안 연 창은 self.msgs 만 채움.
- 전체를 그릴 때는 최신 DRAW_FIRST 개만 그림. 더 옛날 대화는 맨 위 '이전 대화 더 보기'를 누르면 이어서 그림.
- 새 메시지는 추가분만 그림. 써지는 중인 답변은 이미 끝난 앞부분은 그대로 두고 마지막 조각만 다시 배치함.
- 캔버스 글은 만들 때 바로 제자리에 둠 (만든 뒤 옮기면 Tk 가 글 배치를 처음부터 다시 함).
- 말풍선 글의 줄 나눔은 여기서 직접 함 (_wrap). Tk 는 줄바꿈 없는 긴 문단을 폭에 맞춰 넘길 때 아주 느려서
  (한 문단 3만 자에 7초, 4만5천 자부터는 아예 안 그려짐) 글자 폭을 재서 Tk 와 같은 자리에서 미리 줄을 나눠 넘겨줌.
  그러면 Tk 는 줄마다 한 번만 재면 되고, 글이 아무리 길어도 걸리는 시간이 길이에 비례함.
"""
import datetime as dt
import os
import re
import sys
import time
import tkinter as tk
import tkinter.font as tkfont

import characters
import sprite
import osapi
from ui import C, FONT, Button, PopupMenu, ime_end, ime_text, rounded

BG = "#f7f1ea"
USER_BG = "#ffe56b"
PET_BG = "#ffffff"
INK = "#3d2f28"
TIME = "#a89a90"
SYS = "#9b8d83"

TRIM_AT, KEEP = 400, 300    # 메시지가 400개를 넘으면 최신 300개만 남김 (전체 다시 그리기는 100개에 한 번)
DRAW_FIRST = 40             # 전체를 그릴 때 그리는 최신 메시지 수 (창을 처음 열 때 멈칫하지 않을 만큼만)
MORE_STEP = 80              # '이전 대화 더 보기' 한 번에 더 그리는 수
LIMIT = 400                 # 답변은 원문 400자쯤마다 글 조각(캔버스 글 하나)으로 나눔. 조각은 항상 화면 줄 끝에서 끊음
USER_MAX, USER_LINES = 4000, 300    # 내 말풍선에 보여주는 한도(글자·줄). 넘으면 줄여서 보여줌 (복사·기록·AI 에게 가는 글은 전체)
SYS_MAX = 1000              # 안내 줄에 보여주는 한도(글자)
THINKING = "생각 중"
ALERT = "알림:"             # 이 말로 시작하는 안내 줄(회의·타이머 알림)은 눈에 띄게 그림
# 낱글자 폭을 더한 값과 실제 폭이 다를 수 있는 글자: 이런 글자가 든 글은 줄마다 실제 폭을 한 번 더 재서 확인함.
# 결합 문자·첫가끝 한글·오른쪽에서 쓰는 글자·인도 계열 글자, 이모지를 합치는 글자(폭 없는 이음표, 모양 선택자, 피부색, 국기),
# 그리고 BMP 밖의 글자 중 '더해도 같다'고 확인한 구역을 뺀 나머지.
# 확인한 구역(흔한 이모지·그림 문자 1F000~1FAFF, 수학 글자 1D400~1D7FF, 한자 확장 2xxxx·3xxxx)은 다시 재지 않음:
# 이모지가 줄마다 있는 긴 답을 줄마다 다시 재면 3만 자에 0.2초가 걸렸음
_RISKY = re.compile("[\u0300-\u036f\u0590-\u0fff\u1100-\u11ff\u1780-\u18af\u200b-\u200f\u202a-\u202e\u2060-\u2064"
                    "\u20d0-\u20ff\ud7b0-\udfff\ufe00-\ufe0f\ufe20-\ufe2f\ufeff"
                    "\U00010000-\U0001d3ff\U0001d800-\U0001efff\U0001f1e6-\U0001f1ff\U0001f3fb-\U0001f3ff"
                    "\U0001fb00-\U0001ffff\U00040000-\U0010ffff]")


class ChatWindow(tk.Toplevel):
    MIN_W, MIN_H = 340, 420

    def __init__(self, master, pet):
        super().__init__(master)
        self.withdraw()                # 만드는 동안 한순간도 화면에 뜨지 않게 맨 먼저 숨김
        self.pet = pet
        S = self.S = pet.S
        self.title(pet.name)
        self.config(bg=C["line"])
        self.attributes("-topmost", True)
        self.minsize(int(self.MIN_W * S), int(self.MIN_H * S))
        self.geometry(f"{int(420 * S)}x{int(600 * S)}")
        self.protocol("WM_DELETE_WINDOW", self.hide)
        self.visible = False           # 사용자 눈에 대화창이 보이는지 (숨김·최소화 상태면 False)
        self.placed = False
        self.msgs = []                 # [{"role","text","t","day"}]
        self.streaming = None          # 스트리밍 중인 메시지 dict (있으면 항상 self.msgs 의 맨 끝)
        self.thinking = False
        self.status = THINKING         # '생각 중' 표시의 문구 (set_status 로 바뀜)
        self.pending = None            # 자동 브리핑이 끝나면 보내려고 맡아 둔 말 (없으면 None)
        self.toast_id = None
        # 말풍선 글꼴은 이름 붙인 글꼴 하나를 재는 데와 그리는 데에 같이 씀 (입력칸이 늘 쓰고 있어서 Tk 안에 계속 살아 있음).
        # 아무 위젯도 안 쓰는 글꼴은 잴 때마다 새로 만들어져서 느리고(글자당 0.1ms, ✅ 같은 기호는 3ms),
        # 따로 만든 글꼴은 기호·이모지의 폭이 그리는 글꼴과 다르게 나올 수 있음
        self.font = self._mfont = tkfont.Font(root=self, font=(FONT, 10))
        self.small = (FONT, 7)
        # 입력칸 아래 도움말·맡아 둔 말 줄의 글꼴: 창 폭에 맞는지 재야 해서 이름 붙인 글꼴로 (그 줄들이 쓰고 있어 살아 있음)
        self.tip_font = tkfont.Font(root=self, font=self.small)
        self.pend_font = tkfont.Font(root=self, font=(FONT, 8))
        self.think_font = tkfont.Font(root=self, font=(FONT, 9))
        self._keep = tk.Label(self, font=self.think_font)          # (화면에 놓지 않음) '생각 중' 글꼴을 붙들어 두는 용도
        self.line_h = self._mfont.metrics("linespace")              # 글 한 줄의 높이(px)
        self._wd = {}                  # 글자 → 폭(px). 한 번 잰 글자는 다시 재지 않음
        self._hw = None                # 한글 음절 하나의 폭 (아직 안 쟀으면 None, 글자마다 폭이 다른 글꼴이면 0)
        self._tabw = self._mfont.measure("0") * 8 or 1             # 탭 한 칸 (Tk 와 같은 계산)
        self._wrapw = 0                # 말풍선 글의 최대 폭 (redraw 가 창 폭에 맞춰 정함)
        # Windows 는 낱글자 폭의 합이 곧 줄의 폭이라 따로 확인하지 않음. 다른 OS 는 글자 사이를 좁히기도 해서 줄마다 확인
        self._check = sys.platform != "win32"
        self.avatar = None
        self._avatar_key = ()
        self._resize_job = None
        self._flush_job = None
        self._pend_job = None
        self._flush_at = 0.0           # 이 시각(perf_counter) 전에는 스트리밍 화면 갱신을 하지 않음
        self._flush_gap = 0.0          # 마지막으로 정해진 갱신 간격(초)
        self._dots = 1
        self._dots_job = None
        self._busy = False             # 답을 만드는 중 → 보내기 버튼이 '중지'
        self._ok = False               # 캔버스가 self.msgs 와 맞게 그려져 있는지
        self._cw = 0                   # 마지막으로 통보받은 캔버스 폭
        self._first = 0                # 그려진 첫 메시지의 위치 (self.msgs[_first:] 만 그림)
        self._more = None              # '이전 대화 더 보기' 줄의 (y0, y1)
        self._seq = 0
        self._h = 0
        self.W = 0
        self.y = 0
        self.last_day = None
        self.hit = []

        root = tk.Frame(self, bg=BG)
        root.pack(fill="both", expand=True)

        # ---- 헤더
        head = tk.Frame(root, bg=C["accent"], padx=12, pady=8)
        head.pack(fill="x")
        self.title_lbl = tk.Label(head, text=pet.name, font=(FONT, 11, "bold"), bg=C["accent"], fg="white")
        self.title_lbl.pack(side="left")
        self.sub_lbl = tk.Label(head, text="  클릭 = 복사", font=(FONT, 8), bg=C["accent"], fg="#fff3f5")
        self.sub_lbl.pack(side="left")
        # 헤더 버튼은 Label 로 만듦: macOS 의 tk.Button 은 배경색을 못 바꿔서 흰 버튼 위 흰 글씨가 됨
        for txt, cmd, big in (("✕", self.hide, True), ("메뉴 ▾", self.handoff_menu, False)):
            b = tk.Label(head, text=txt, font=(FONT, 10 if big else 9, "bold" if big else "normal"),
                         bg=C["accent"], fg="white", bd=0, cursor="hand2", padx=8, pady=2)
            b.pack(side="right")
            b.bind("<Button-1>", lambda e, cmd=cmd: cmd())
            b.bind("<Enter>", lambda e, b=b: b.config(bg=C["accent_dark"]))
            b.bind("<Leave>", lambda e, b=b: b.config(bg=C["accent"]))
            if not big:
                self.handoff_btn = b

        # ---- 입력 (아래 먼저 배치)
        foot = tk.Frame(root, bg=BG, padx=10, pady=8)
        foot.pack(side="bottom", fill="x")
        box = tk.Frame(foot, bg="white", highlightbackground=C["line"], highlightthickness=1)
        box.pack(side="left", fill="both", expand=True)
        self.entry = tk.Text(box, height=3, width=10, font=self.font, relief="flat", bg="white", fg=INK,
                             insertbackground=INK, wrap="word", padx=10, pady=8, highlightthickness=0, undo=True)
        self.entry.pack(fill="both", expand=True)
        self.entry.bind("<Return>", self._enter)
        self.entry.bind("<Shift-Return>", lambda e: None)
        self.entry.bind("<Escape>", self._esc)
        self.last_key = 0.0
        self.entry.bind("<KeyPress>", self._on_key, add="+")
        self._ime_on = False           # 한글 조합 중이라 Tk 입력 커서를 숨겨 둔 상태
        self._ime_job = None
        if sys.platform == "win32":
            # 한글 조합 중 글자가 다른 폰트/네모로 보이는 것 방지: IME 조합 창 폰트를 입력칸과 같게 (Windows 에만 있는 문제)
            self.entry.bind("<FocusIn>", lambda e: self.after(30, self._fix_ime), add="+")   # 키마다 하면 커서가 튐
            # 조합 중에는 Tk 커서를 숨김 (조합 글자 앞에 커서가 남아 있다가 확정되면 뒤로 튀어 보이는 것 방지)
            self.entry.bind("<KeyRelease>", self._ime_sync, add="+")
            self.entry.bind("<FocusOut>", lambda e: self._ime_cursor(False), add="+")
        self.send_btn = Button(foot, "보내기", self._send_click, size=10, pad=14)
        self.send_btn.pack(side="left", padx=(8, 0), fill="y")
        self.tip_lbl = tk.Label(root, text=self._tip(), font=self.tip_font, bg=BG, fg=TIME)
        self.tip_lbl.pack(side="bottom", anchor="e", padx=12, pady=(0, 6))
        # 맡아 둔 말이 있을 때만 입력칸 위에 나타나는 줄 (캔버스 밖이라 대화 그리기와 상관없음)
        self.pend_lbl = tk.Label(root, font=self.pend_font, bg=C["soft"], fg=INK, anchor="w", justify="left", padx=12, pady=5,
                                 cursor="hand2")
        self.pend_lbl.bind("<Button-1>", lambda e: self.cancel_pending())
        self.pend_lbl.bind("<Configure>", lambda e: self._fit_pending(e.width))    # 창 폭이 바뀌면 미리보기를 다시 맞춤

        # ---- 메시지 캔버스
        body = tk.Frame(root, bg=BG)
        body.pack(side="top", fill="both", expand=True)
        self.cv = tk.Canvas(body, bg=BG, highlightthickness=0, bd=0)
        self.sb = tk.Scrollbar(body, orient="vertical", command=self.cv.yview)
        self.cv.configure(yscrollcommand=self.sb.set)
        self.sb.pack(side="right", fill="y")
        self.cv.pack(side="left", fill="both", expand=True)
        self.cv.bind("<Configure>", self._on_resize)
        self.cv.bind("<MouseWheel>", self._on_wheel)
        try:
            self.cv.bind("<TouchpadScroll>", self._on_touchpad)     # Tk 9 (맥 빌드): 트랙패드 두 손가락 쓸기는 따로 옴
        except tk.TclError:
            pass                                                    # Tk 8.6 에는 없는 이벤트
        self.cv.bind("<Button-1>", self._click)
        for ev in osapi.MENU_EVENTS:
            self.cv.bind(ev, self._click)           # 오른쪽 클릭으로도 복사 (macOS 는 버튼 번호가 다름)
        self.cv.tag_bind("more", "<Enter>", lambda e: self.cv.config(cursor="hand2"))
        self.cv.tag_bind("more", "<Leave>", lambda e: self.cv.config(cursor=""))
        # 최소화(작업 표시줄·Dock 으로 내림)와 되돌리기를 알아채서 visible 을 맞춤
        self.bind("<Unmap>", self._on_map, add="+")
        self.bind("<Map>", self._on_map, add="+")

        self.load_avatar()
        try:
            self.load_history()        # 여기서는 self.msgs 만 채움. 그리기는 처음 열 때 한 번
        except Exception:              # 기록이 어떻게 깨져 있든 펫이 켜지는 것을 막지 않음
            self.streaming, self.msgs = None, []
            self.add("sys", "지난 대화를 불러오지 못했어요. 새로 시작할게요.", redraw=False)

    # ---------------------------------------------------------------- 창
    def load_avatar(self):
        """말풍선 옆 캐릭터 그림. 캐릭터가 그대로면 다시 읽지 않음 (새로 만들면 이미 그려둔 그림이 지워짐).
        반환: 그림이 바뀌었는지"""
        try:
            c = characters.get(self.pet.cfg["pet"].get("character", "mochi"))
            path = c.get("sprite_path") or ""
            key = (path, bool(c.get("pixel")), os.path.getmtime(path) if path else 0)
        except Exception:
            c, key = {}, None
        if key == self._avatar_key:
            return False
        self._avatar_key = key
        try:
            self.avatar = sprite.thumbnail(key[0], int(34 * self.S), c.get("pixel")) if key and key[0] else None
        except Exception:
            self.avatar = None
        return True

    def place_near_pet(self):
        """펫 머리 위쪽에 창을 둠. 화면의 쓸 수 있는 영역(펫이 알려주는 L·T·R·B: 작업 표시줄·메뉴 막대·Dock 을 뺀 곳)
        밖으로는 나가지 않게 하고, 제목 표시줄과 테두리 몫도 셈에 넣음 (그것들이 어느 쪽에 있든 상관없게)"""
        p = self.pet
        self.update_idletasks()
        w, h = self.winfo_width(), self.winfo_height()
        try:        # 제목 표시줄 높이·테두리 두께: 창이 화면에 나온 뒤에만 알 수 있음. 못 믿을 값이면 0 으로 봄
            side, top = self.winfo_rootx() - self.winfo_x(), self.winfo_rooty() - self.winfo_y()
        except tk.TclError:
            side = top = 0
        if not (0 <= side <= 40 * self.S and 0 <= top <= 80 * self.S):
            side = top = 0
        x = int(p.x + p.W / 2 - w / 2)
        y = int(p.y + p.H - 60 * self.S - h - 40 * self.S)
        x = max(p.L, min(x, p.R - w - 2 * side))
        y = max(p.T, min(y, p.B - h - top - side))
        self.geometry(f"+{x}+{y}")

    def _iconic(self):
        try:
            return self.state() == "iconic"
        except tk.TclError:
            return False

    def open(self):
        self.title_lbl.config(text=self.pet.name)
        self.title(self.pet.name)
        self.tip_lbl.config(text=self._tip())
        if self.load_avatar():
            self._ok = False            # 캐릭터가 바뀜 → 말풍선 옆 그림까지 새로 그려야 함
        if not self.visible or self._iconic():
            self.deiconify()            # 숨긴 창도, 최소화해 둔 창도 이걸로 다시 나옴
            if not self.placed:
                self.place_near_pet()
                self.placed = True
            self.attributes("-topmost", True)
            self.visible = True
        if not self._ok:
            # 처음 열었거나 숨어 있는 동안 밀린 그리기를 한 번에. 아직 캔버스 폭을 모르면(처음 뜨는 순간)
            # 여기선 아무것도 안 하고, 곧 도착하는 <Configure> 가 실제 폭으로 그림
            self.redraw(keep_bottom=True)
            if not self._ok:
                self.after(150, self._ensure_drawn)     # 혹시 크기 통보가 안 오더라도 빈 창으로 남지 않게
        self.lift()
        self.entry.focus_force()
        self.after(50, self.scroll_end)

    def _ensure_drawn(self):
        if self.visible and not self._ok:
            self.redraw(keep_bottom=True)

    def hide(self):
        self.withdraw()
        self.visible = False

    def toggle(self):
        self.hide() if self.visible else self.open()

    def _on_map(self, e):
        """창이 화면에서 사라지거나(최소화·숨김) 다시 나타남. 최소화한 동안에는 펫이 '대화창이 닫혀 있다'고 알아야
        평소처럼 움직이고 답을 말풍선으로 보여줌 (예전엔 최소화해도 열린 것으로 남아 펫이 굳어 있었음)"""
        if e.widget is not self:
            return                      # 창 안의 위젯이 보낸 통보
        try:
            shown = self.state() in ("normal", "zoomed")
        except tk.TclError:
            return
        if not shown:
            self.visible = False
        elif not self.visible:          # 작업 표시줄에서 되살림
            self.visible = True
            if self._resize_job is None:
                self._resize_job = self.after_idle(self._resized)   # 그 사이 밀린 그리기가 있으면 지금

    # ---------------------------------------------------------------- 데이터
    def _ts(self, t):
        if isinstance(t, str):
            try:
                t = dt.datetime.fromisoformat(t)
            except Exception:
                return ""
        if not isinstance(t, dt.datetime):
            return ""
        ap = "오전" if t.hour < 12 else "오후"
        return f"{ap} {t.hour % 12 or 12}:{t.minute:02d}"

    @staticmethod
    def _when(t):
        """메시지 시각을 (값, 'YYYY-MM-DD') 로. 손상된 기록에서 엉뚱한 값이 와도 죽지 않게: 못 읽으면 시각·날짜 없이 ("", "")"""
        if t is None:
            t = dt.datetime.now()
        elif isinstance(t, (int, float)) and not isinstance(t, bool):
            try:                        # 숫자는 1970년부터 센 초(또는 밀리초)로 봄
                t = dt.datetime.fromtimestamp(t / 1000 if t > 1e11 else t)
            except (ValueError, OverflowError, OSError):
                t = ""
        if isinstance(t, dt.datetime):
            return t, t.date().isoformat()
        if isinstance(t, str):
            try:
                return t, dt.date.fromisoformat(t[:10]).isoformat()
            except ValueError:
                pass
        return "", ""

    def add(self, role, text, t=None, day=None, redraw=True):
        role = role if isinstance(role, str) else "assistant"
        text = text if isinstance(text, str) else "" if text is None else str(text)
        t, d = self._when(t)
        m = {"role": role, "text": text.strip(), "t": t, "day": day if day and isinstance(day, str) else d}
        s = self.streaming
        if s is not None and self.msgs and self.msgs[-1] is s:
            # 답변이 써지는 중에 끼어든 줄(안내 등)은 그 답변 위에 넣음 → 써지는 말풍선이 항상 맨 아래
            self.msgs.insert(len(self.msgs) - 1, m)
        else:
            s = None
            self.msgs.append(m)
        if len(self.msgs) > TRIM_AT:
            self.msgs = self.msgs[-KEEP:]
            self.redraw(keep_bottom=True)       # 100개에 한 번만 하는 전체 다시 그리기
        elif redraw and s is not None:
            self._insert_draw(m, s)
        elif redraw:
            self.append_draw(m, role in ("user", "assistant") or self._at_bottom())
        return m

    def system_line(self, text):
        self.add("sys", text)

    def load_history(self):
        self._drop_stream()
        self.msgs = []
        hist = getattr(self.pet.mem, "history", None)
        for item in (hist if isinstance(hist, list) else [])[-200:]:
            # 기록 파일이 손상돼 모양이 다른 줄은 건너뜀 (시각이 이상한 줄은 시각 없이 보여줌)
            if isinstance(item, dict) and isinstance(item.get("role"), str) and isinstance(item.get("text"), str):
                self.add(item["role"], item["text"], item.get("t") or "", redraw=False)
        if not self.msgs:
            self.add("sys", f"{self.pet.name}에게 뭐든 물어보세요. 일정, 날씨, 조사, 글쓰기, 잡담 다 돼요.", redraw=False)
        self.redraw(keep_bottom=True)           # 창이 안 보이면 그리지 않고 표시만 해둠

    # ---------------------------------------------------------------- 생각 중 / 스트리밍
    def set_thinking(self, on):
        if on:
            if self.streaming is not None:      # 앞 답변이 마무리 안 된 채 새 턴이 시작됨: 커서만 지우고 닫음
                self.finish_stream(self.streaming["text"])
            self.status = THINKING
            if not self.thinking:
                self.thinking = True
                self._dots = 1
                self._tick_dots()
            self._show_thinking(True)
        elif self.thinking:
            bottom = self._at_bottom()
            self._stop_thinking()
            if self._ok:
                self._finish_layout(bottom)

    def set_status(self, text):
        """'생각 중' 표시의 문구를 바꿈 (예: "웹에서 찾는 중"). 빈 문자열이면 기본 문구로.
        답변이 써지는 도중에 부르면 그 말풍선 아래에 잠깐 보여주고, 다음 글자가 도착하면 사라짐.
        생각 중도 아니고 써지는 답변도 없으면 아무것도 하지 않음"""
        text = (text or "").strip().rstrip(".…").strip()
        if self.thinking:
            if self.streaming is not None and not text:
                self.set_thinking(False)
                return
            text = text or THINKING
            if text != self.status:
                self.status = text
                self._show_thinking(self._at_bottom())
        elif self.streaming is not None and text:
            bottom = self._at_bottom()
            self.status = text
            self.thinking = True
            self._dots = 1
            self._tick_dots()
            self._show_thinking(bottom)

    def set_busy(self, on):
        """답을 만드는 중이면 True: 보내기 버튼이 '중지'가 되고 누르면 pet.cancel_turn() 을 부름"""
        on = bool(on)
        if on != self._busy:
            self._busy = on
            self.send_btn.set_text("중지" if on else "보내기")

    def _show_thinking(self, bottom):
        if self._ok:
            self.cv.delete("think")
            self._draw_thinking()
            self._finish_layout(bottom)

    def _stop_thinking(self):
        self.thinking = False
        if self._dots_job is not None:
            self.after_cancel(self._dots_job)
            self._dots_job = None
        if self._ok:
            self.cv.delete("think")

    def _tick_dots(self):
        """점 세 개가 차례로 늘어나는 애니메이션 (타이머는 하나만 돎)"""
        if self._dots_job is not None:
            self.after_cancel(self._dots_job)
        self._dots_job = self.after(400, self._next_dot)

    def _next_dot(self):
        self._dots_job = None
        if not self.thinking:
            return
        self._dots = self._dots % 3 + 1
        if self._ok and self.visible:
            self.cv.itemconfigure("dots", text=self.status + "." * self._dots)
        self._dots_job = self.after(400, self._next_dot)

    def stream_set(self, text):
        """답변 글자가 도착하는 대로 표시 (지금까지의 전체 텍스트).
        첫 조각은 바로 그리고, 그다음부터는 한 번 그리는 데 든 시간에 맞춰 간격을 둠 (_pace)"""
        text = (text or "").strip()
        if not text:
            return                              # 보여줄 글이 생길 때까지는 '생각 중' 표시를 그대로 둠
        m = self.streaming
        if m is None:
            if self.thinking:
                self._stop_thinking()
            m = self.streaming = self.add("assistant", "", redraw=False)
            self._flush_at = 0.0
        elif text == m["text"]:
            return
        elif self.thinking:                     # 답변 도중에 띄웠던 상태 문구(set_status)는 글이 이어지면 지움
            self._stop_thinking()
        m["text"] = text
        if self._flush_job is None:
            wait = int((self._flush_at - time.perf_counter()) * 1000)
            if wait <= 0:
                self._flush_stream()
            else:
                self._flush_job = self.after(wait, self._flush_stream)

    def _flush_stream(self):
        self._flush_job = None
        if self.streaming is None:
            return
        wait = int((self._flush_at - time.perf_counter()) * 1000)
        if wait > 5:                            # 직전 갱신이 (화면 그리기까지 재보니) 오래 걸렸으면 조금 더 쉼
            self._flush_job = self.after(wait, self._flush_stream)
            return
        if not self._ok:
            return                              # 화면에 없는 동안엔 글만 모아둠. 열 때 한 번에 그려짐
        t0 = time.perf_counter()
        self.update_last()
        self._pace(t0)
        self.after_idle(self._pace, t0)         # 캔버스가 실제로 화면을 칠한 뒤에 한 번 더 재서 반영

    def _pace(self, t0):
        """방금 갱신에 든 시간의 5배는 쉬고 다음 갱신 → 다시 그리기가 UI 시간의 20%를 넘지 않음 (60~500ms)"""
        now = time.perf_counter()
        self._flush_gap = min(0.5, max(0.06, (now - t0) * 5))
        self._flush_at = max(self._flush_at, now + self._flush_gap)

    def _drop_stream(self):
        if self._flush_job is not None:
            self.after_cancel(self._flush_job)
            self._flush_job = None
        self.streaming = None

    def finish_stream(self, final_text):
        """스트리밍이 끝나면 최종 텍스트로 교체 (태그 제거된 것). 반환: 말풍선이 남았는지"""
        m = self.streaming
        self._drop_stream()
        if m is None or not any(x is m for x in self.msgs):
            return False
        if self.thinking:                       # 답변 도중에 띄운 상태 문구(set_status)가 남아 있으면 같이 정리
            self._stop_thinking()
        m["text"] = (final_text or "").strip()
        if m["text"]:
            if self._ok:
                self.update_last()              # 글이 그대로면 커서만 지워짐 (글 배치는 다시 안 함)
            return True
        # 보여줄 글이 없는 답(태그만 있었음 등): 말풍선을 통째로 뺌. 맨 끝이라 나머지는 그대로
        if self.msgs[-1] is not m:              # (그럴 일은 없지만) 맨 끝이 아니면 안전하게 전체를 다시 그림
            self.msgs = [x for x in self.msgs if x is not m]
            self.redraw()
            return False
        self.msgs.pop()
        if self._ok and "_y" in m:
            bottom = self._at_bottom()
            self.cv.delete(m["_tag"])
            self.cv.delete("think")
            self.y, self.last_day = m["_y"], m.get("_prev_day")
            self.hit = [h for h in self.hit if h[2] is not m]
            self._draw_thinking()
            self._finish_layout(bottom)
        return False

    def new_chat(self):
        self.cancel_pending(quiet=True)         # 맡아 둔 말은 새 대화에 저절로 보내지 않고 입력칸에 돌려놓음
        self.pet.new_chat()
        self._drop_stream()
        self.msgs = []
        self.redraw(keep_bottom=True)
        self.add("sys", "새 대화를 시작했어요. (기억은 그대로예요)")

    # ---------------------------------------------------------------- 그리기
    def _on_resize(self, e):
        self._cw = e.width
        if not self.visible:
            return
        if not self._ok:
            # 처음 뜨는 순간: 크기 통보가 여러 번 이어질 수 있으니 다 지나간 뒤(한가해졌을 때) 한 번만 그림
            if self._resize_job is None:
                self._resize_job = self.after_idle(self._resized)
            return
        if self.W == max(e.width, int(200 * self.S)):
            return                      # 높이만 바뀐 경우는 다시 그릴 필요 없음
        if self._resize_job is not None:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(80, self._resized)

    def _resized(self):
        self._resize_job = None
        if self._ok and self.W == max(self._width(), int(200 * self.S)):
            return                      # 이미 지금 폭으로 그려져 있음 (최소화했다 되살린 경우 등)
        self.redraw(keep_bottom=None if self._ok else True)     # 처음 그릴 때는 맨 아래(최신 대화)부터

    def _width(self):
        """지금 캔버스 폭 (아직 화면에 안 나와 모르면 마지막으로 통보받은 폭)"""
        w = self.cv.winfo_width()
        return w if w > 1 else self._cw

    def _on_wheel(self, e):
        n = osapi.wheel_units(e)        # 윈도우·Tk 9 는 한 칸에 ±120, 맥의 Tk 8.6 은 ±1 단위로 옴 → osapi 가 칸 수로 바꿔 줌
        if n:
            self.cv.yview_scroll(n, "units")

    def _on_touchpad(self, e):
        """Tk 9 의 트랙패드 쓸기: 픽셀 단위로 오므로 30px 마다 한 칸"""
        dy = osapi.touchpad_dy(e)
        self._pad_acc = getattr(self, "_pad_acc", 0) - dy
        step = int(self._pad_acc / 30)
        if step:
            self._pad_acc -= step * 30
            self.cv.yview_scroll(step, "units")

    def _at_bottom(self):
        """지금 맨 아래를 보고 있는지 (위로 올려 읽는 중이면 새 글이 와도 끌어내리지 않으려고)"""
        try:
            return (1.0 - self.cv.yview()[1]) * self._h <= 12 * self.S
        except Exception:
            return True

    def _tag(self):
        self._seq += 1
        return f"m{self._seq}"

    # 그리기는 "추가분만" 그려요. 전체 다시 그리기는 처음 열 때/창 폭 변경/100개마다 정리할 때만.
    def redraw(self, keep_bottom=None):
        cv, S = self.cv, self.S
        w = self._width()
        if not self.visible or w <= 1:
            self._ok = False            # 화면에 없음(또는 아직 폭을 모름): 다음에 보일 때 한 번에 그림
            return
        if keep_bottom is None:
            keep_bottom = self._at_bottom()
        n = len(self.msgs)
        if keep_bottom:
            self._first = max(0, n - DRAW_FIRST)        # 맨 아래를 보는 중이면 최신 것만 그려 가볍게
        self._first = max(0, min(self._first, n - 1))
        cv.delete("all")
        cv.config(cursor="")        # 손가락 커서가 올라가 있던 '더 보기' 줄이 지워지면 <Leave> 가 안 와서 커서가 그대로 남음
        self.hit = []               # (y0, y1, msg). 말풍선의 가로 범위는 msg["_x"]
        self.W = max(w, int(200 * S))
        self._wrapw = int(self.W * 0.72)
        self.y = int(10 * S)
        self.last_day = None
        self._more = None
        self._ok = True
        for m in self.msgs[:self._first]:
            m.pop("_y", None)
            m.pop("_st", None)
        if self._first > 0:
            tid = cv.create_text(self.W / 2, self.y, anchor="n", font=(FONT, 8), fill=C["accent_dark"],
                                 text=f"▲ 이전 대화 더 보기 ({self._first}개)", tags="more")
            b = cv.bbox(tid)
            self._more = (b[1] - 4 * S, b[3] + 4 * S)
            self.y = b[3] + int(12 * S)
        for m in self.msgs[self._first:]:
            m["_tag"] = self._tag()
            self._draw_one(m)
        self._draw_thinking()
        self._finish_layout(keep_bottom)

    def show_more(self):
        """'이전 대화 더 보기': 옛날 메시지를 더 그리고, 보고 있던 자리는 그대로 유지"""
        if not self._ok or not 0 < self._first < len(self.msgs):
            return
        anchor = self.msgs[self._first]
        self._first = max(0, self._first - MORE_STEP)
        self.redraw(keep_bottom=False)
        if self._ok and "_y" in anchor and self._h > 0:
            self.cv.yview_moveto(max(0.0, anchor["_y"] - 30 * self.S) / self._h)

    def append_draw(self, m, bottom=True):
        if not self._ok:
            return                  # 화면에 없는 동안엔 self.msgs 만 갱신 (다음에 보일 때 한 번에 그림)
        self.cv.delete("think")
        m["_tag"] = self._tag()
        self._draw_one(m)
        self._draw_thinking()
        self._finish_layout(bottom)

    def _insert_draw(self, m, s):
        """써지는 중인 말풍선 s 바로 위에 m 을 끼워 그림 (s 만 한 번 다시 그림)"""
        if not self._ok:
            return
        if "_y" not in s:
            return self.redraw()
        bottom = self._at_bottom()
        self.cv.delete(s["_tag"])
        self.cv.delete("think")
        self.y, self.last_day = s["_y"], s.get("_prev_day")
        self.hit = [h for h in self.hit if h[2] is not s]
        m["_tag"] = self._tag()
        self._draw_one(m)
        self._draw_one(s)
        self._draw_thinking()
        self._finish_layout(bottom)

    def update_last(self):
        """마지막 메시지(스트리밍 중인 답변)의 달라진 부분만 다시 그리기"""
        if not self._ok or not self.msgs:
            return
        m = self.msgs[-1]
        bottom = self._at_bottom()
        if "_y" not in m:
            return self.append_draw(m, bottom)
        self.cv.delete("think")
        if "_st" not in m or not self._grow(m):
            # 앞부분이 달라졌거나 답변 말풍선이 아님: 이 말풍선만 통째로 다시 그림
            self.cv.delete(m["_tag"])
            self.y, self.last_day = m["_y"], m.get("_prev_day")
            self.hit = [h for h in self.hit if h[2] is not m]
            self._draw_one(m)
        self._draw_thinking()
        self._finish_layout(bottom)

    # ---- 줄 나눔 (Tk 대신 직접)
    def _line(self, text, i, b, lim):
        """text[i:b] 에서 화면 한 줄을 잘라냄. 반환 (줄 끝, 다음 줄 시작, 줄바꿈 글자로 끝났는지, 줄의 폭).
        Tk 캔버스 글이 폭에 맞춰 줄을 넘기는 규칙을 그대로 따름: 들어가는 데까지 채우고, 그 안의 마지막 빈칸 앞에서 끊고
        (빈칸이 없으면 글자 단위로), 끊은 자리의 빈칸들은 다음 줄로 넘기지 않음. 탭은 탭 칸에 맞춤"""
        wd, tabw = self._wd, self._tabw
        x, j, seg, brk, first = 0, i, i, -1, True      # seg: 줄 처음(또는 마지막 탭 뒤), brk: 끊을 수 있는 마지막 빈칸
        while j < b:
            c = text[j]
            if c == "\n":
                return j, j + 1, True, x
            if c == "\t":
                x = (x // tabw + 1) * tabw
                j += 1
                seg, brk, first = j, -1, False
                if j < b and x <= lim:
                    continue
                end = j
                break
            w = wd.get(c)
            if w is None:
                w = wd[c] = self._measure(c)
            if x + w > lim:
                if j == seg and first:      # 한 글자도 안 들어가는 폭이어도 줄마다 한 글자는 넣음
                    end = j + 1
                    x += w
                elif brk >= 0:
                    end = brk
                elif first:
                    end = j
                else:                       # 탭 뒤에는 낱말이 통째로 안 들어가면 다음 줄로
                    end = seg
                break
            if c == " " and j > seg and text[j - 1] != " ":
                brk = j
            x += w
            j += 1
        else:
            return b, b, False, x
        k = end
        while k < b and text[k] in " \x0b\x0c":
            k += 1
        return end, k, False, x

    def _measure(self, c):
        """글자 하나의 폭 (한 번 재면 _wd 에 적어 두고 다시 안 잼). 한글 음절(가~힣)은 폭이 모두 같은 글꼴이면
        하나만 재서 같이 씀 → 처음 보는 한글이 많은 글도 바로 그려짐"""
        if "가" <= c <= "힣":
            if self._hw is None:
                ws = {self._mfont.measure(x) for x in "가힣뷁이를쀍"}
                self._hw = ws.pop() if len(ws) == 1 else 0
            if self._hw:
                return self._hw
        return self._mfont.measure(c)

    def warm_fonts(self):
        """이모지·기호를 처음 그릴 때 Tk 가 그 글자가 든 글꼴을 PC 에서 찾느라 한 번 멈칫함 (0.1~0.9초, 켤 때마다 한 번).
        그 일을 미리 해 둠: 잠깐 멈춰도 티가 안 나는 때에 펫이 한 번 불러 주면 됨 (안 불러도 동작은 같음)"""
        for c in "✅😀❤👍→•":
            if c not in self._wd:
                self._wd[c] = self._mfont.measure(c)

    def _wrap(self, text, a, b):
        """text[a:b] 를 화면 줄로 나눔: [(줄 시작, 줄 끝)]. 줄과 줄 사이에서 빠지는 것은 줄을 넘긴 자리의 빈칸과 줄바꿈 글자뿐.
        글자 폭을 한 번씩만 재서 더하므로 문단이 아무리 길어도 길이에 비례하는 시간만 듦"""
        out, i, maxw = [], a, self._wrapw
        risky = not self._check and _RISKY.search(text, a, b) is not None
        while True:
            end, nxt, hard, x = self._line(text, i, b, maxw)
            if end - i > 1 and x > maxw * 0.8 and (self._check or (risky and _RISKY.search(text, i, end))):
                # 더한 폭이 실제와 다를 수 있는 글: 실제 폭을 재서 넘치면 그만큼 좁혀 다시 자름 (Tk 가 한 번 더 넘기지 않게)
                lim = maxw
                for _ in range(6):
                    s = text[i:end]     # (Windows 밖에서는 반올림 차이를 대비해 1px 여유를 둠)
                    over = 0 if "\t" in s else self._mfont.measure(s) + int(self._check) - maxw
                    if over <= 0 or end - i <= 1:
                        break
                    lim -= over
                    end, nxt, hard, x = self._line(text, i, b, lim)
            out.append((i, end))
            if hard and nxt >= b:
                out.append((b, b))      # 줄바꿈으로 끝난 글은 빈 줄이 하나 더 있는 것
                break
            if nxt >= b:
                break
            i = nxt
        return out

    @staticmethod
    def _join(text, lines):
        """나눈 줄들을 캔버스에 넘길 글로 (줄 끝의 탭은 뺌: 보이지 않는데 Tk 가 그 자리에서 줄을 한 번 더 넘김)"""
        return "\n".join(text[a:b].rstrip("\t") for a, b in lines)

    @staticmethod
    def _plain(text):
        """그릴 글: 줄바꿈 표기를 하나로 (\\r\\n 을 그대로 두면 Tk 가 줄을 두 번 바꿈)"""
        return text.replace("\r\n", "\n").replace("\r", "\n") if "\r" in text else text

    def _draw_one(self, m):
        cv, S, W = self.cv, self.S, self.W
        pad, gap = int(10 * S), int(6 * S)
        tag = m["_tag"]
        y = m["_y"] = self.y
        m["_prev_day"] = self.last_day
        m.pop("_st", None)
        m.pop("_x", None)
        if m["role"] != "sys" and m["day"] and m["day"] != self.last_day:
            self.last_day = m["day"]
            cv.create_text(W / 2, y + 6 * S, text=m["day"], font=self.small, fill=SYS, tags=tag)
            y += int(22 * S)
        if m["role"] == "sys":
            text = self._plain(m["text"])
            if len(text) > SYS_MAX:
                text = text[:SYS_MAX].rstrip() + " …"
            if text.startswith(ALERT):
                # 회의·타이머 알림: 회색 안내 줄 사이에 묻히지 않게 본문 글자색 + 연분홍 바탕 + 앞에 분홍 점
                tid = cv.create_text(W / 2 + 6 * S, y + 5 * S, text=text, font=self.think_font, fill=INK, width=int(W * 0.78),
                                     anchor="n", justify="center", tags=tag)
                x0, y0, x1, y1 = cv.bbox(tid)
                cv.tag_lower(rounded(cv, x0 - 20 * S, y0 - 3 * S, x1 + 10 * S, y1 + 3 * S, int(10 * S), fill=C["soft"],
                                     outline="", tags=tag), tid)
                cv.create_oval(x0 - 13 * S, y0 + 5 * S, x0 - 7 * S, y0 + 11 * S, fill=C["accent"], outline="", tags=tag)
                self.y = y1 + int(5 * S) + gap
                return
            tid = cv.create_text(W / 2, y + S, text=text, font=(FONT, 8), fill=SYS, width=int(W * 0.85),
                                 anchor="n", justify="center", tags=tag)      # 여러 줄이어도 윗줄을 덮지 않게 위 기준
            self.y = cv.bbox(tid)[3] + gap
            return
        if m["role"] == "user":
            # 아주 긴 글(붙여 넣은 로그 등)은 앞부분만 보여줌. m["text"] 는 그대로라 복사·기록·AI 에게 가는 글은 전체
            text = self._plain(m["text"])
            lines = self._wrap(text, 0, min(len(text), USER_MAX))[:USER_LINES]
            shown = self._join(text, lines)
            if lines[-1][1] < len(text):
                shown = shown.rstrip() + f"\n… (+{len(text) - lines[-1][1]:,}자 · 클릭하면 전체 복사)"
            # 오른쪽 정렬: 글의 오른쪽 위를 기준으로 바로 제자리에 만듦
            tid = cv.create_text(W - int(12 * S) - pad - 2, y + pad, text=shown or " ", font=self.font, fill=INK,
                                 width=self._wrapw, anchor="ne", justify="left", tags=tag)
            x0, y0, x1, y1 = cv.bbox(tid)
            bw, bh = (x1 - x0) + pad * 2, (y1 - y0) + pad * 2
            bx = W - int(12 * S) - bw
            cv.tag_lower(rounded(cv, bx, y, bx + bw, y + bh, int(14 * S), fill=USER_BG, outline="", width=1,
                                 tags=tag), tid)
            ts = self._ts(m["t"])
            if ts:
                cv.create_text(bx + bw, y + bh + 2 * S, text=ts, font=self.small, fill=TIME, anchor="ne", tags=tag)
            m["_x"] = (bx, bx + bw)
            self.hit.append((y, y + bh, m))
            self.y = y + bh + int(16 * S)
            return
        ax = int(10 * S)
        if self.avatar is not None:
            cv.create_image(ax + 17 * S, y + 17 * S, image=self.avatar, tags=tag)
            ax += int(42 * S)
        # 답변 말풍선의 그리기 상태: 굳은 조각들 + 다시 배치하는 마지막 조각(tail) + 테두리·커서·시각(deco)
        m["_st"] = {"bx": ax, "by": y, "x": ax + pad, "y": y + pad, "ty": y + pad, "done": 0, "head": "",
                    "fw": 0, "tail": None, "first": None, "shown": None, "size": (0, 0), "deco": ()}
        self._grow(m)

    def _grow(self, m):
        """답변 말풍선에 m["text"] 를 반영. 긴 글은 원문 LIMIT 글자쯤마다 조각(캔버스 글 하나)으로 나눠 두고, 끝난 조각은
        다시 건드리지 않음 → 스트리밍 중 한 번 갱신하는 비용이 답변 길이와 상관없이 작고, 조각 하나가 너무 커서
        안 그려지는 일도 없음. 조각은 항상 화면 줄이 끝나는 자리에서 끊으므로 (줄은 _wrap 이 나눔: 뒤에 글이 더 붙어도
        앞줄은 안 바뀜) 어떻게 나누든 통째로 배치한 것과 모양이 같음. 써지는 중이든 다 쓴 답이든 같은 방법.
        이미 굳힌 앞부분이 달라졌으면 False (부른 쪽이 말풍선을 통째로 다시 그림)"""
        cv, S, st, text = self.cv, self.S, m["_st"], self._plain(m["text"])
        tag, pad = m["_tag"], int(10 * S)
        if st["shown"] != text:
            s, n = st["done"], len(text)
            if not text.startswith(st["head"]):
                return False
            while n - s > LIMIT:
                e = s + LIMIT
                lines = self._wrap(text, s, e)
                while len(lines) < 2 and e < n:         # 창이 아주 넓어 이만큼이 한 줄에 다 들어감: 더 길게 봄
                    e = min(n, e + (e - s))
                    lines = self._wrap(text, s, e)
                if len(lines) < 2:
                    break
                # 마지막 줄은 아직 덜 찼을 수 있으니 남겨 두고, 그 앞줄들을 조각 하나로 굳힘
                box = self._put(st, self._join(text, lines[:-1]), tag)
                st["fw"] = max(st["fw"], box[2] - box[0])
                st["ty"] = box[3]
                st["tail"] = None
                s = lines[-1][0]
            if s != st["done"]:
                st["done"], st["head"] = s, text[:s]
            box = self._put(st, self._join(text, self._wrap(text, s, n)), tag)
            st["size"] = (max(st["fw"], box[2] - box[0]), box[3] - st["y"])
            st["shown"] = text
        # 테두리·커서·시각은 작아서 매번 새로 만듦
        if st["deco"]:
            cv.delete(*st["deco"])
        bx, by = st["bx"], st["by"]
        bw, bh = st["size"][0] + pad * 2, st["size"][1] + pad * 2
        box = rounded(cv, bx, by, bx + bw, by + bh, int(14 * S), fill=PET_BG, outline=C["line"], width=1, tags=tag)
        cv.tag_lower(box, st["first"])
        deco = [box]
        if m is self.streaming:
            deco.append(cv.create_text(bx + bw + 6 * S, by + bh - 8 * S, text="▌", font=self.font, fill=C["accent"],
                                       anchor="w", tags=tag))
        ts = self._ts(m["t"])
        if ts:
            deco.append(cv.create_text(bx, by + bh + 2 * S, text=ts, font=self.small, fill=TIME, anchor="nw",
                                       tags=tag))
        st["deco"] = deco
        m["_x"] = (bx, bx + bw)
        if self.hit and self.hit[-1][2] is m:
            self.hit[-1] = (by, by + bh, m)
        else:
            self.hit.append((by, by + bh, m))
        self.y = by + bh + int(16 * S)
        return True

    def _put(self, st, piece, tag):
        """답변 말풍선의 마지막 조각에 글을 넣음 (없으면 제자리에 새로 만듦). 반환: 그 조각의 bbox.
        piece 는 이미 줄을 나눈 글이라 Tk 는 줄마다 한 번만 재면 됨 (폭 제한은 혹시 넘치는 줄을 대비한 안전장치)"""
        cv = self.cv
        if st["tail"] is None:
            st["tail"] = cv.create_text(st["x"], st["ty"], text=piece or " ", font=self.font, fill=INK,
                                        width=self._wrapw, anchor="nw", justify="left", tags=tag)
            if st["first"] is None:
                st["first"] = st["tail"]
        else:
            cv.itemconfigure(st["tail"], text=piece or " ")
        return cv.bbox(st["tail"])

    def _draw_thinking(self):
        if not self.thinking or not self._ok:
            return
        cv, S, y = self.cv, self.S, self.y
        ax = int(10 * S)
        if self.avatar is not None:
            cv.create_image(ax + 17 * S, y + 17 * S, image=self.avatar, tags="think")
            ax += int(42 * S)
        tw = self.think_font.measure(self.status + "...")
        bw = max(int(92 * S), tw + int(28 * S))             # 문구 길이에 맞춘 말풍선 (점이 늘어도 글이 안 흔들림)
        rounded(cv, ax, y, ax + bw, y + int(34 * S), int(14 * S), fill=PET_BG, outline=C["line"], tags="think")
        cv.create_text(ax + (bw - tw) // 2, y + int(17 * S), text=self.status + "." * self._dots,
                       font=self.think_font, fill=SYS, anchor="w", tags=("think", "dots"))

    def _finish_layout(self, keep_bottom):
        extra = int(50 * self.S) if self.thinking else 0
        self._h = self.y + extra + int(10 * self.S)
        self.cv.configure(scrollregion=(0, 0, self.W, self._h))
        if keep_bottom:
            self.scroll_end()

    def scroll_end(self):
        self.cv.yview_moveto(1.0)

    # ---------------------------------------------------------------- 복사
    def _click(self, e):
        x, y = self.cv.canvasx(e.x), self.cv.canvasy(e.y)
        if self._more and self._more[0] <= y <= self._more[1]:
            self.show_more()
            return
        for y0, y1, m in self.hit:
            if y0 <= y <= y1:
                # 말풍선 안을 눌렀을 때만 복사 (말풍선 옆 빈 곳을 눌러 창을 앞으로 가져올 때 클립보드를 덮어쓰지 않게)
                x0, x1 = m.get("_x") or (0, -1)
                if x0 <= x <= x1 and m["text"]:
                    self.clipboard_clear()
                    self.clipboard_append(m["text"])
                    self.toast("복사했어요")
                return

    def copy_all(self):
        lines = []
        for m in self.msgs:
            if m["role"] == "sys":
                continue
            who = "나" if m["role"] == "user" else self.pet.name
            lines.append(f"{who}: {m['text']}")
        self.clipboard_clear()
        self.clipboard_append("\n".join(lines))
        self.toast("대화 전체를 복사했어요")

    def toast(self, text):
        self.sub_lbl.config(text="  " + text)
        if self.toast_id:
            self.after_cancel(self.toast_id)
        self.toast_id = self.after(1500, lambda: self.sub_lbl.config(text="  클릭 = 복사"))

    # ---------------------------------------------------------------- 입력
    def _tip(self):
        """입력칸 아래 도움말 한 줄. Windows 에서 전역 단축키가 켜져 있으면 크기 조절 안내 대신 그 키를 알려줌
        (다른 OS 에는 전역 단축키가 없고, 등록에 실패한 조합도 알려주지 않음).
        단축키 안내는 원래 도움말보다 길어서, 창을 가장 좁게 줄여도 잘리지 않는 것 중 가장 자세한 문구를 고름"""
        combo = ""
        if sys.platform == "win32":
            try:
                combo = str((self.pet.cfg.get("app") or {}).get("hotkey") or "").strip()
                on = getattr(getattr(self.pet, "hotkey", None), "combo", None)      # 펫이 실제로 등록해 둔 조합
                if combo and (on is None or on):
                    import hotkey
                    combo = hotkey.label(combo) if hotkey.parse(combo)[1] else ""
                else:
                    combo = ""
            except Exception:
                combo = ""
        if not combo:
            return "Enter 보내기 · Shift+Enter 줄바꿈 · Esc 숨기기 · 창 모서리를 끌면 크기 조절"
        hint = f"{combo} 어디서나 열기/닫기"
        room = int(self.MIN_W * self.S) - 2 * 12 - 8        # 가장 좁은 창 − 양옆 여백 − 글자 둘레 여유
        for tip in (f"Enter 보내기 · Shift+Enter 줄바꿈 · Esc 숨기기 · {hint}", f"Enter 보내기 · Shift+Enter 줄바꿈 · {hint}",
                    f"Enter 보내기 · {hint}"):
            if self.tip_font.measure(tip) <= room:
                return tip
        return hint

    def _on_key(self, e):
        self.last_key = time.time()
        self._ime_sync()

    def _ime_sync(self, e=None):
        """한글 조합 중에는 Tk 입력 커서를 숨기고, 끝나면 되돌림.
        Tk 는 조합 중인 글자를 입력칸에 넣지 않고(IME 가 커서 자리에 따로 그림) 커서는 그 글자 '앞'에 그대로 둠
        → 글자를 칠 때마다 커서가 글자 앞에 있다가 확정되면 뒤로 튀어 보임. 조합 상태는 키 입력 때만 바뀌므로 키마다 한 번 확인"""
        self._ime_cursor(bool(ime_text(self.entry)))

    def _ime_cursor(self, hide):
        if hide != self._ime_on:
            self._ime_on = hide
            try:
                # 색만 바꿈 (insertwidth 를 바꾸면 Tk 가 IME 창 위치를 1픽셀 옮겨서 또 튐)
                self.entry.config(insertbackground=self.entry.cget("bg") if hide else INK)
            except tk.TclError:
                return
        if hide and self._ime_job is None:
            # 키 입력 없이 조합이 끝나는 경우(마우스로 한/영 전환 등)에도 커서가 돌아오게, 조합 중에만 가끔 확인
            self._ime_job = self.after(250, self._ime_poll)

    def _ime_poll(self):
        self._ime_job = None
        self._ime_sync()

    def _fix_ime(self):
        """IME 조합 창(입력 중인 글자)의 폰트를 맑은 고딕 + 입력칸 크기로 맞춤 (Windows 전용)"""
        if sys.platform != "win32":
            return
        import ctypes
        from ctypes import wintypes
        try:
            hwnd = self.entry.winfo_id()
            imm = ctypes.windll.imm32
            imm.ImmGetContext.restype = wintypes.HANDLE
            imm.ImmGetContext.argtypes = [wintypes.HWND]
            imm.ImmReleaseContext.argtypes = [wintypes.HWND, wintypes.HANDLE]
            himc = imm.ImmGetContext(hwnd)
            if not himc:
                return

            class LOGFONTW(ctypes.Structure):
                _fields_ = [("lfHeight", ctypes.c_long), ("lfWidth", ctypes.c_long), ("lfEscapement", ctypes.c_long),
                            ("lfOrientation", ctypes.c_long), ("lfWeight", ctypes.c_long), ("lfItalic", ctypes.c_byte),
                            ("lfUnderline", ctypes.c_byte), ("lfStrikeOut", ctypes.c_byte), ("lfCharSet", ctypes.c_byte),
                            ("lfOutPrecision", ctypes.c_byte), ("lfClipPrecision", ctypes.c_byte),
                            ("lfQuality", ctypes.c_byte), ("lfPitchAndFamily", ctypes.c_byte),
                            ("lfFaceName", ctypes.c_wchar * 32)]
            lf = LOGFONTW()
            dpi = self.winfo_fpixels("1i")
            lf.lfHeight = -int(round(10 * dpi / 72))     # 입력칸 폰트 10pt
            lf.lfWeight = 400
            lf.lfCharSet = 129                            # HANGUL_CHARSET
            lf.lfQuality = 5                              # CLEARTYPE_QUALITY
            lf.lfFaceName = FONT
            imm.ImmSetCompositionFontW.argtypes = [wintypes.HANDLE, ctypes.POINTER(LOGFONTW)]
            imm.ImmSetCompositionFontW(himc, ctypes.byref(lf))
            imm.ImmReleaseContext(hwnd, himc)
        except Exception:
            pass

    def _enter(self, e):
        if e.state & 1:
            return None
        if ime_end(self.entry):             # 보통은 IME 가 Enter 보다 먼저 확정하지만, 아직 조합 중이면 확정시키고 그 뒤에 보냄
            self.after(40, self.send)
        else:
            self.send()
        return "break"

    def _esc(self, e=None):
        """Esc: 맡아 둔 말이 있으면 그것부터 취소, 없으면 창 숨기기"""
        if self.pending is not None:
            self.cancel_pending()
        else:
            self.hide()

    def _send_click(self):
        """보내기 버튼. 답을 만드는 중에는 '중지' 버튼이라 멈춤 요청을 보냄 (Enter 는 그대로 send)"""
        if self._busy:
            stop = getattr(self.pet, "cancel_turn", None)
            if stop is not None:
                stop()
            return
        self.send()

    def send(self):
        text = self.entry.get("1.0", "end").strip()
        if not text:
            if self.pending is not None:
                self.send_pending()             # 빈 칸에서 Enter: 맡아 둔 말을 보낼 수 있으면 지금 보냄
            return
        if self.pet.brain is None:
            self.toast("AI가 아직 연결 안 됐어요 (펫 오른쪽 클릭 → 설정)")
            return
        if self.pet.is_busy():
            if not self.pet.auto_turn:
                self.toast("아직 생각 중이에요")
                return
            # 자동 브리핑(사용자가 시킨 게 아닌 턴)을 만드는 중: 친 말을 버리지 않고 맡아 뒀다가 끝나면 바로 보냄
            self.entry.delete("1.0", "end")
            self._set_pending(f"{self.pending}\n{text}" if self.pending else text)
            self.toast("브리핑이 끝나면 바로 보낼게요")
            return
        if self.pending is not None:            # 맡아 둔 말이 아직 남아 있으면 그 뒤에 이어 붙여 한 번에
            text = f"{self.pending}\n{text}"
            self._set_pending(None)
        self.entry.delete("1.0", "end")
        self.add("user", text)
        self.pet.send_chat(text)

    # ---- 자동 브리핑 중에 맡아 둔 말
    def _set_pending(self, text):
        bottom = self._at_bottom()
        self.pending = text or None
        if self._pend_job is not None:
            self.after_cancel(self._pend_job)
            self._pend_job = None
        if self.pending is None:
            self.pend_lbl.pack_forget()
            return
        self._fit_pending()
        self.pend_lbl.pack(side="bottom", fill="x", after=self.tip_lbl)
        # 펫이 send_pending() 을 불러 주지만, 혹시 빠뜨려도 말이 묶여 있지 않게 가끔 직접 확인
        self._pend_job = self.after(500, self._pend_tick)
        if bottom:
            self.after(30, self.scroll_end)     # 줄이 생긴 만큼 대화가 가려지지 않게

    def _fit_pending(self, width=0):
        """맡아 둔 말 줄의 글을 채움: 미리보기 한 줄은 줄의 폭(= 창 폭)에 들어가는 데까지만 보여주고 '…' 으로 끝냄.
        (글자 수로 자르면 한글 서른 자쯤부터 창 밖으로 나가고, 잘렸다는 '…' 도 안 보였음)"""
        if self.pending is None:
            return
        if width <= 1:              # 아직 화면에 놓이기 전: 창 폭으로 어림 (놓이면 <Configure> 가 실제 폭으로 다시 부름)
            width = max(self.winfo_width(), int(self.MIN_W * self.S))
        room, f = width - 2 * 12 - 8, self.pend_font
        one = "보낼 말: " + " ".join(self.pending[:400].split())
        if len(self.pending) > 400 or f.measure(one) > room:
            lo, hi = 0, len(one)    # 들어가는 가장 긴 앞부분을 반씩 좁혀 가며 찾음 (재는 횟수 열 번 안쪽)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if f.measure(one[:mid] + "…") <= room:
                    lo = mid
                else:
                    hi = mid - 1
            one = one[:lo].rstrip() + "…"
        text = one + "\n브리핑이 끝나면 바로 보낼게요 · Esc(또는 여기 클릭)로 취소"
        if self.pend_lbl.cget("text") != text:
            self.pend_lbl.config(text=text)

    def _pend_tick(self):
        self._pend_job = None
        if self.pending is not None and not self.send_pending() and self.pending is not None:
            self._pend_job = self.after(500, self._pend_tick)

    def send_pending(self):
        """자동 브리핑 때문에 맡아 둔 말을 보냄. 펫이 자동 턴을 끝낸 직후에 부름 (아무 때나 불러도 됨:
        맡아 둔 말이 없거나 펫이 아직 답을 만드는 중이면 아무것도 안 함). 반환: 보냈는지"""
        text = self.pending
        if text is None or self.pet.is_busy():
            return False
        if self.pet.brain is None:              # 그사이 AI 연결이 끊김: 입력칸에 돌려놓고 알림
            self.cancel_pending(quiet=True)
            self.toast("AI가 아직 연결 안 됐어요 (펫 오른쪽 클릭 → 설정)")
            return False
        self._set_pending(None)
        self.add("user", text)
        return self.pet.send_chat(text) is not False

    def cancel_pending(self, quiet=False):
        """맡아 둔 말을 보내지 않기로 함: 다시 고치거나 지울 수 있게 입력칸에 돌려놓음. 반환: 맡아 둔 말이 있었는지"""
        text = self.pending
        if text is None:
            return False
        self._set_pending(None)
        rest = self.entry.get("1.0", "end").strip()
        self.entry.delete("1.0", "end")
        self.entry.insert("1.0", f"{text}\n{rest}" if rest else text)
        if not quiet:
            self.toast("보내지 않았어요 (입력칸에 돌려놨어요)")
        return True

    # ---------------------------------------------------------------- 웹으로 이어가기
    def handoff_menu(self):
        b = self.handoff_btn
        items = [
            ("새 대화 시작", self.new_chat),
            ("대화 전체 복사", self.copy_all),
            ("다른 AI 기억 가져오기...", self.pet.import_memory),
            ("-",),
            ("#지금까지 내용을 가지고 웹 채팅으로",),
            ("Claude (claude.ai)", lambda: self.pet.handoff("claude"), "#d97757"),
            ("ChatGPT (chatgpt.com)", lambda: self.pet.handoff("chatgpt"), "#10a37f"),
            ("-",),
            ("창 숨기기", self.hide),
        ]
        memory = getattr(self.pet, "open_memory", None)
        if memory is not None:                  # 기억했다는 안내를 보고 바로 고칠 수 있게
            items.insert(2, ("기억 보기·고치기...", memory))
        PopupMenu(self, items, b.winfo_rootx(), b.winfo_rooty() + b.winfo_height() + 2, self.S)
