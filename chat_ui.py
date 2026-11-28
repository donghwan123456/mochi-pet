# -*- coding: utf-8 -*-
"""카톡처럼 쌓이는 대화창 (복사 가능, 이전 대화 이어짐, 숨기기)"""
import datetime as dt
import tkinter as tk

from ui import C, FONT, Button, rounded

USER_BG = "#ffe56b"
PET_BG = "#ffffff"
CHAT_BG = "#f4ece2"


class ChatWindow(tk.Toplevel):
    def __init__(self, master, pet):
        super().__init__(master)
        self.pet = pet
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.config(bg=C["line"])
        S = self.S = pet.S
        self.W, self.H = int(400 * S), int(560 * S)
        self.visible = False
        self.thinking_mark = None
        self.drag_off = None
        self.count = 0

        frame = tk.Frame(self, bg=C["bg"])
        frame.pack(fill="both", expand=True, padx=1, pady=1)

        # ---- 헤더 (드래그로 이동)
        head = self.head = tk.Frame(frame, bg=C["accent"], padx=12, pady=8)
        head.pack(fill="x")
        self.title_lbl = tk.Label(head, text=pet.name, font=(FONT, 11, "bold"), bg=C["accent"], fg="white")
        self.title_lbl.pack(side="left")
        tk.Label(head, text="  대화 내용은 드래그해서 복사할 수 있어요", font=(FONT, 8), bg=C["accent"], fg="#fff3f5").pack(side="left")
        for w in (head, self.title_lbl):
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)
        tk.Button(head, text="✕", command=self.hide, font=(FONT, 10, "bold"), bg=C["accent"], fg="white",
                  activebackground=C["accent_dark"], activeforeground="white", relief="flat", bd=0,
                  cursor="hand2", padx=6).pack(side="right")
        tk.Button(head, text="새 대화", command=self.new_chat, font=(FONT, 8), bg=C["accent"], fg="white",
                  activebackground=C["accent_dark"], activeforeground="white", relief="flat", bd=0,
                  cursor="hand2", padx=6).pack(side="right")
        self.handoff_btn = tk.Button(head, text="웹에서 이어하기 ▾", command=self.handoff_menu, font=(FONT, 8),
                                     bg=C["accent"], fg="white", activebackground=C["accent_dark"],
                                     activeforeground="white", relief="flat", bd=0, cursor="hand2", padx=6)
        self.handoff_btn.pack(side="right")

        # ---- 입력 (아래쪽을 먼저 잡아둬야 메시지 영역이 커져도 안 잘림)
        tk.Label(frame, text="Enter 보내기 · Shift+Enter 줄바꿈 · Esc 숨기기", font=(FONT, 7), bg=C["bg"],
                 fg=C["sub"]).pack(side="bottom", anchor="e", padx=12, pady=(0, 6))
        foot = tk.Frame(frame, bg=C["bg"], padx=10, pady=8)
        foot.pack(side="bottom", fill="x")
        box = tk.Frame(foot, bg=C["line"], padx=1, pady=1)
        box.pack(side="left", fill="both", expand=True)
        self.entry = tk.Text(box, height=3, width=10, font=(FONT, 10), relief="flat", bg="white", fg=C["text"],
                             insertbackground=C["text"], wrap="word", padx=8, pady=6, highlightthickness=0)
        self.entry.pack(fill="both", expand=True)
        self.entry.bind("<Return>", self._enter)
        self.entry.bind("<Shift-Return>", lambda e: None)
        self.entry.bind("<Escape>", lambda e: self.hide())
        self.send_btn = Button(foot, "보내기", self.send, size=10, pad=14)
        self.send_btn.pack(side="left", padx=(8, 0), fill="y")

        # ---- 메시지 영역
        body = tk.Frame(frame, bg=CHAT_BG)
        body.pack(side="top", fill="both", expand=True)
        self.text = tk.Text(body, bg=CHAT_BG, fg=C["text"], font=(FONT, 10), relief="flat", wrap="word",
                            padx=10, pady=10, cursor="arrow", highlightthickness=0, spacing3=2, height=8)
        sb = tk.Scrollbar(body, command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        t = self.text
        t.tag_configure("user", justify="right", background=USER_BG, lmargin1=int(90 * S), lmargin2=int(90 * S),
                        rmargin=6, spacing1=6, spacing3=6, font=(FONT, 10))
        t.tag_configure("pet", justify="left", background=PET_BG, lmargin1=6, lmargin2=6, rmargin=int(90 * S),
                        spacing1=6, spacing3=6, font=(FONT, 10))
        t.tag_configure("time_r", justify="right", foreground=C["sub"], font=(FONT, 7), spacing3=8)
        t.tag_configure("time_l", justify="left", foreground=C["sub"], font=(FONT, 7), spacing3=8)
        t.tag_configure("sys", justify="center", foreground=C["sub"], font=(FONT, 8), spacing1=4, spacing3=4)
        t.tag_configure("think", justify="left", foreground=C["sub"], font=(FONT, 9, "italic"), lmargin1=6,
                        spacing1=4, spacing3=4)
        t.bind("<Key>", lambda e: "break" if not (e.state & 4) else None)   # 읽기 전용 (Ctrl+C 허용)
        t.bind("<Control-a>", self._select_all)

        self.load_history()
        self.withdraw()

    # ---------------------------------------------------------------- 창 제어
    def _drag_start(self, e):
        self.drag_off = (e.x_root - self.winfo_x(), e.y_root - self.winfo_y())

    def _drag_move(self, e):
        if self.drag_off:
            self.geometry(f"+{e.x_root - self.drag_off[0]}+{e.y_root - self.drag_off[1]}")

    def _select_all(self, e):
        self.text.tag_add("sel", "1.0", "end")
        return "break"

    def place_near_pet(self):
        p = self.pet
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        x = int(p.x + p.W / 2 - self.W / 2)
        y = int(p.y + p.H - 60 * self.S - self.H - 30 * self.S)
        x = max(p.L, min(x, p.R - self.W))
        y = max(p.T, min(y, p.B - self.H))
        self.geometry(f"{self.W}x{self.H}+{x}+{y}")

    def open(self):
        if not self.visible:
            if not self.winfo_viewable() and self.drag_off is None:
                self.place_near_pet()
            self.deiconify()
            self.attributes("-topmost", True)
            self.visible = True
        self.title_lbl.config(text=self.pet.name)
        self.lift()
        self.entry.focus_force()
        self.text.see("end")

    def hide(self):
        self.withdraw()
        self.visible = False

    def toggle(self):
        self.hide() if self.visible else self.open()

    # ---------------------------------------------------------------- 메시지
    def _ts(self, t=None):
        t = t or dt.datetime.now()
        if isinstance(t, str):
            try:
                t = dt.datetime.fromisoformat(t)
            except Exception:
                return ""
        ap = "오전" if t.hour < 12 else "오후"
        return f"{ap} {t.hour % 12 or 12}:{t.minute:02d}"

    def add(self, role, text, t=None, day=None):
        tw = self.text
        if day and day != getattr(self, "_last_day", None):
            self._last_day = day
            tw.insert("end", f"{day}\n", "sys")
        tag = "user" if role == "user" else "pet"
        tw.insert("end", text.strip() + "\n", tag)
        tw.insert("end", self._ts(t) + "\n", "time_r" if role == "user" else "time_l")
        self.count += 1
        tw.see("end")

    def set_thinking(self, on):
        tw = self.text
        if on and self.thinking_mark is None:
            self.thinking_mark = tw.index("end-1c")
            tw.insert("end", f"{self.pet.name}가 생각 중...\n", "think")
            tw.see("end")
        elif not on and self.thinking_mark is not None:
            tw.delete(self.thinking_mark, "end-1c")
            self.thinking_mark = None

    def system_line(self, text):
        self.text.insert("end", text + "\n", "sys")
        self.text.see("end")

    def load_history(self):
        self.text.delete("1.0", "end")
        self._last_day = None
        for item in self.pet.mem.history[-200:]:
            t = item.get("t", "")
            day = t[:10] if t else None
            self.add(item["role"], item["text"], t, day)
        if self.count == 0:
            self.system_line(f"{self.pet.name}에게 뭐든 물어보세요. 일정, 기억, 잡담 다 돼요.")

    # ---------------------------------------------------------------- 입력
    def _enter(self, e):
        if e.state & 1:      # Shift
            return None
        self.send()
        return "break"

    def send(self):
        text = self.entry.get("1.0", "end").strip()
        if not text:
            return
        if self.pet.brain is not None and self.pet.brain.busy:
            self.system_line("아직 생각 중이에요. 잠깐만요!")
            return
        self.entry.delete("1.0", "end")
        self.add("user", text, dt.datetime.now(), dt.date.today().isoformat())
        self.pet.send_chat(text)

    def new_chat(self):
        self.pet.new_chat()
        self.text.delete("1.0", "end")
        self.count = 0
        self._last_day = None
        self.system_line("새 대화를 시작했어요. (기억은 그대로예요)")

    # ---------------------------------------------------------------- 웹으로 이어가기
    def handoff_menu(self):
        from ui import PopupMenu
        b = self.handoff_btn
        items = [
            ("#지금까지 내용을 가지고 웹 채팅으로",),
            ("Claude (claude.ai)", lambda: self.pet.handoff("claude"), "#d97757"),
            ("ChatGPT (chatgpt.com)", lambda: self.pet.handoff("chatgpt"), "#10a37f"),
            ("-",),
            ("대화 전체 복사만", lambda: self.pet.handoff(None)),
        ]
        PopupMenu(self, items, b.winfo_rootx(), b.winfo_rooty() + b.winfo_height() + 2, self.S)
