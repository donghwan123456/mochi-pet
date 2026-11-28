# -*- coding: utf-8 -*-
"""설정 / 연결 화면 + 캐릭터 고르기"""
import copy
import queue
import shutil
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox

import characters
import gcal
import providers
import settings
import sprite
from ui import C, FONT, Button, rounded

AI_OPTIONS = [
    ("claude_cli", "Claude", "구독 로그인 · API 키 불필요"),
    ("codex_cli", "ChatGPT", "구독 로그인 · API 키 불필요"),
    ("claude_api", "Claude API", "console.anthropic.com 키"),
    ("openai_api", "OpenAI API", "platform.openai.com 키"),
]
CAL_OPTIONS = [
    ("none", "사용 안 함", "펫만"),
    ("oauth", "구글 로그인", "읽기 + 추가"),
    ("ical", "iCal 주소", "읽기만 · 쉬움"),
]


# ====================================================================== 공용 위젯
class Card(tk.Frame):
    def __init__(self, master, title, sub=""):
        super().__init__(master, bg=C["card"], highlightbackground=C["line"],
                         highlightthickness=1, padx=18, pady=14)
        tk.Label(self, text=title, font=(FONT, 12, "bold"), bg=C["card"], fg=C["text"]).pack(anchor="w")
        if sub:
            tk.Label(self, text=sub, font=(FONT, 9), bg=C["card"], fg=C["sub"]).pack(anchor="w")
        self.body = tk.Frame(self, bg=C["card"])
        self.body.pack(fill="x", pady=(10, 0))


class OptionCard(tk.Canvas):
    def __init__(self, master, title, sub, on_pick, width=236, height=58):
        super().__init__(master, width=width, height=height, bg=master["bg"],
                         highlightthickness=0, cursor="hand2")
        self.title, self.sub, self.on_pick = title, sub, on_pick
        self.w, self.h = width, height
        self.selected = False
        self.hover = False
        self.bind("<Button-1>", lambda e: self.on_pick())
        self.bind("<Enter>", lambda e: self._h(True))
        self.bind("<Leave>", lambda e: self._h(False))
        self.draw()

    def _h(self, v):
        self.hover = v
        self.draw()

    def set(self, sel):
        self.selected = sel
        self.draw()

    def draw(self):
        self.delete("all")
        if self.selected:
            fill, outline, w = C["soft"], C["accent"], 2
        else:
            fill, outline, w = (C["hover"] if self.hover else "white"), C["line"], 1
        rounded(self, 2, 2, self.w - 2, self.h - 2, 12, fill=fill, outline=outline, width=w)
        cx = 22
        self.create_oval(cx - 7, self.h / 2 - 7, cx + 7, self.h / 2 + 7,
                         outline=C["accent"] if self.selected else C["line"], width=2, fill="white")
        if self.selected:
            self.create_oval(cx - 3.5, self.h / 2 - 3.5, cx + 3.5, self.h / 2 + 3.5,
                             fill=C["accent"], outline="")
        self.create_text(40, self.h / 2 - 9, text=self.title, anchor="w",
                         font=(FONT, 10, "bold"), fill=C["text"])
        self.create_text(40, self.h / 2 + 10, text=self.sub, anchor="w",
                         font=(FONT, 8), fill=C["sub"])


class CharCard(tk.Canvas):
    """캐릭터 미리보기 카드"""
    W, H = 118, 150

    def __init__(self, master, info, on_pick):
        super().__init__(master, width=self.W, height=self.H, bg=master["bg"],
                         highlightthickness=0, cursor="hand2")
        self.info, self.on_pick = info, on_pick
        self.selected = False
        self.hover = False
        self.thumb = None
        if info.get("sprite_path"):
            try:
                self.thumb = sprite.thumbnail(info["sprite_path"], 80, info.get("pixel"))
            except Exception:
                self.thumb = None
        self.bind("<Button-1>", lambda e: self.on_pick(self.info["id"]))
        self.bind("<Enter>", lambda e: self._h(True))
        self.bind("<Leave>", lambda e: self._h(False))
        self.draw()

    def _h(self, v):
        self.hover = v
        self.draw()

    def set(self, sel):
        self.selected = sel
        self.draw()

    def draw_mochi(self, cx, cy):
        S = 0.6
        for side in (-1, 1):
            ex = cx + side * 16 * S
            self.create_polygon(ex - 8 * S, cy - 18 * S, ex + side * 6 * S, cy - 40 * S,
                                ex + 8 * S, cy - 18 * S, fill="#fff4e6", outline="#5b463c",
                                width=1.5, smooth=True)
        self.create_oval(cx - 30 * S, cy - 24 * S, cx + 30 * S, cy + 24 * S,
                         fill="#fff4e6", outline="#5b463c", width=1.5)
        for side in (-1, 1):
            self.create_oval(cx + side * 10 * S - 3, cy - 4, cx + side * 10 * S + 3, cy + 4, fill="#2d2320", outline="")
            self.create_oval(cx + side * 18 * S - 4, cy + 4, cx + side * 18 * S + 4, cy + 8, fill="#ffb3c1", outline="")
        self.create_line(cx - 4, cy + 7, cx, cy + 10, cx + 4, cy + 7, fill="#5b463c", width=1.5, smooth=True)

    def draw(self):
        self.delete("all")
        if self.selected:
            fill, outline, w = C["soft"], C["accent"], 2
        else:
            fill, outline, w = (C["hover"] if self.hover else "white"), C["line"], 1
        rounded(self, 2, 2, self.W - 2, self.H - 2, 14, fill=fill, outline=outline, width=w)
        cx, cy = self.W / 2, 50
        if self.thumb is not None:
            self.create_image(cx, cy, image=self.thumb)
        elif self.info["id"] == "mochi":
            self.draw_mochi(cx, cy + 4)
        self.create_text(cx, 104, text=self.info["name"], font=(FONT, 10, "bold"), fill=C["text"])
        tag = self.info.get("tagline", "")
        if len(tag) > 11:
            tag = tag[:10] + "…"
        self.create_text(cx, 124, text=tag, font=(FONT, 8), fill=C["sub"])
        if self.info.get("user"):
            self.create_text(self.W - 10, 12, text="내 것", font=(FONT, 7), fill=C["accent"], anchor="ne")


class CharacterGallery(tk.Frame):
    """캐릭터 선택 갤러리 (설정 화면과 '캐릭터 바꾸기' 창에서 같이 씀)"""

    def __init__(self, master, selected, on_pick, cols=4):
        super().__init__(master, bg=master["bg"])
        self.selected = selected
        self.on_pick = on_pick
        self.cols = cols
        self.grid_f = tk.Frame(self, bg=self["bg"])
        self.grid_f.pack(anchor="w")
        self.detail = tk.Label(self, text="", font=(FONT, 9), bg=self["bg"], fg=C["text"],
                               justify="left", anchor="w", wraplength=500)
        self.detail.pack(fill="x", pady=(8, 0))
        row = tk.Frame(self, bg=self["bg"])
        row.pack(anchor="w", pady=(8, 0))
        Button(row, "내 이미지로 캐릭터 추가...", self.add_custom, kind="plain", size=9).pack(side="left", padx=(0, 6))
        self.btn_del = Button(row, "이 캐릭터 삭제", self.delete_custom, kind="danger", size=9)
        self.btn_del.pack(side="left")
        self.cards = {}
        self.infos = {}
        self.refresh()

    def refresh(self):
        for w in self.grid_f.winfo_children():
            w.destroy()
        self.cards, self.infos = {}, {}
        for i, info in enumerate(characters.load_all()):
            card = CharCard(self.grid_f, info, self.pick)
            card.grid(row=i // self.cols, column=i % self.cols, padx=(0, 8), pady=4)
            self.cards[info["id"]] = card
            self.infos[info["id"]] = info
        if self.selected not in self.cards:
            self.selected = next(iter(self.cards))
        self.pick(self.selected, notify=False)

    def pick(self, cid, notify=True):
        self.selected = cid
        for k, c in self.cards.items():
            c.set(k == cid)
        info = self.infos[cid]
        self.detail.config(text=f"{info['story']}\n특징: {info.get('traits') or '-'}\n말투: {info.get('voice', '')}")
        self.btn_del.set_enabled(bool(info.get("user")))
        if notify:
            self.on_pick(cid, info)

    def add_custom(self):
        p = filedialog.askopenfilename(parent=self, title="캐릭터 이미지 선택",
                                       filetypes=[("이미지", "*.png;*.jpg;*.jpeg;*.webp;*.gif;*.bmp")])
        if not p:
            return
        try:
            cid = characters.add_custom(p)
        except Exception as e:
            messagebox.showerror("실패", f"이미지를 읽지 못했어요.\n{e}", parent=self)
            return
        self.selected = cid
        self.refresh()
        self.on_pick(cid, self.infos[cid])

    def delete_custom(self):
        info = self.infos.get(self.selected)
        if not info or not info.get("user"):
            return
        if messagebox.askyesno("삭제", f"'{info['name']}' 캐릭터를 지울까요?", parent=self):
            characters.remove_custom(info["id"])
            self.selected = "mochi"
            self.refresh()
            self.on_pick(self.selected, self.infos[self.selected])


class CharacterPicker(tk.Toplevel):
    """사용 중 캐릭터 바꾸기 (오른쪽 클릭 메뉴)"""

    def __init__(self, master, cfg, on_done):
        super().__init__(master)
        self.cfg = copy.deepcopy(cfg)
        self.on_done = on_done
        self.title("캐릭터 바꾸기")
        self.config(bg=C["bg"], padx=20, pady=16)
        self.resizable(False, False)
        self.attributes("-topmost", True)
        tk.Label(self, text="캐릭터 바꾸기", font=(FONT, 15, "bold"), bg=C["bg"], fg=C["text"]).pack(anchor="w")
        tk.Label(self, text="고르면 바로 바뀌고, 말투도 캐릭터에 맞게 달라져요.", font=(FONT, 9),
                 bg=C["bg"], fg=C["sub"]).pack(anchor="w", pady=(0, 10))
        self.gal = CharacterGallery(self, self.cfg["pet"].get("character", "mochi"), self.picked)
        self.gal.pack(fill="x")
        foot = tk.Frame(self, bg=C["bg"])
        foot.pack(fill="x", pady=(12, 0))
        Button(foot, "적용", self.apply, size=11, pad=24).pack(side="right")
        Button(foot, "닫기", self.destroy, kind="plain", size=10).pack(side="right", padx=(0, 8))

    def picked(self, cid, info):
        self.cfg["pet"]["character"] = cid
        self.cfg["pet"]["name"] = info["name"]

    def apply(self):
        self.cfg["setup_done"] = True
        settings.save(self.cfg)
        self.destroy()
        self.on_done(self.cfg)


def entry(master, var, show=None, width=40):
    f = tk.Frame(master, bg=C["line"], padx=1, pady=1)
    e = tk.Entry(f, textvariable=var, font=(FONT, 10), relief="flat", bg="white",
                 fg=C["text"], insertbackground=C["text"], show=show, width=width)
    e.pack(ipady=5, ipadx=6)
    return f


def label(master, text, **kw):
    kw.setdefault("font", (FONT, 9))
    kw.setdefault("fg", C["sub"])
    return tk.Label(master, text=text, bg=master["bg"], justify="left", anchor="w", **kw)


class StatusRow(tk.Frame):
    def __init__(self, master):
        super().__init__(master, bg=master["bg"])
        self.dot = tk.Canvas(self, width=12, height=12, bg=master["bg"], highlightthickness=0)
        self.dot.pack(side="left", padx=(0, 6))
        self.lbl = tk.Label(self, text="", font=(FONT, 9), bg=master["bg"], fg=C["text"], anchor="w",
                            justify="left", wraplength=480)
        self.lbl.pack(side="left", fill="x", expand=True)
        self.set(None, "확인 중...")

    def set(self, ok, text):
        color = C["sub"] if ok is None else C["ok"] if ok else C["warn"]
        self.dot.delete("all")
        self.dot.create_oval(1, 1, 11, 11, fill=color, outline="")
        self.lbl.config(text=text)


# ====================================================================== 설정 창
class SetupWindow(tk.Toplevel):
    def __init__(self, master, cfg, on_done, first_run=False):
        super().__init__(master)
        self.cfg = copy.deepcopy(cfg)
        self.on_done = on_done
        self.first_run = first_run
        self.q = queue.Queue()
        self.login_proc = None
        self.install_proc = None
        self.last_status_check = 0.0
        self.title("펫 설정")
        self.config(bg=C["bg"])
        self.resizable(False, True)
        S = max(1.0, self.winfo_fpixels("1i") / 96.0)
        self.geometry(f"{int(600 * S)}x{int(min(880 * S, self.winfo_screenheight() - 80))}")
        self.protocol("WM_DELETE_WINDOW", self.cancel)

        outer = tk.Frame(self, bg=C["bg"])
        outer.pack(fill="both", expand=True)
        self.cv = tk.Canvas(outer, bg=C["bg"], highlightthickness=0)
        sb = tk.Scrollbar(outer, orient="vertical", command=self.cv.yview)
        self.cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.cv.pack(side="left", fill="both", expand=True)
        self.page = tk.Frame(self.cv, bg=C["bg"], padx=22, pady=18)
        self.win = self.cv.create_window((0, 0), window=self.page, anchor="nw")
        self.page.bind("<Configure>", lambda e: self.cv.configure(scrollregion=self.cv.bbox("all")))
        self.cv.bind("<Configure>", lambda e: self.cv.itemconfigure(self.win, width=e.width))
        self.bind_all("<MouseWheel>", self._wheel)

        self.build()
        self.after(100, self.poll)
        self.after(200, self.refresh_ai_status)
        self.after(200, self.refresh_cal_status)

    def _wheel(self, e):
        try:
            self.cv.yview_scroll(-int(e.delta / 120), "units")
        except Exception:
            pass

    # ---------------------------------------------------------------- build
    def build(self):
        p = self.page
        tk.Label(p, text="펫 설정", font=(FONT, 18, "bold"), bg=C["bg"], fg=C["text"]).pack(anchor="w")
        tk.Label(p, text="캐릭터를 고르고 AI와 캘린더를 연결하면 펫이 비서가 돼요. 나중에 오른쪽 클릭 메뉴에서 바꿀 수 있어요.",
                 font=(FONT, 9), bg=C["bg"], fg=C["sub"], wraplength=540, justify="left").pack(anchor="w", pady=(2, 14))

        # ---- 캐릭터
        card = Card(p, "캐릭터", "마음에 드는 친구를 고르세요. 말투도 캐릭터마다 달라요. 없으면 내 이미지로 만들 수 있어요.")
        card.pack(fill="x", pady=(0, 12))
        self.gal = CharacterGallery(card.body, self.cfg["pet"].get("character", "mochi"), self.char_picked)
        self.gal.pack(fill="x")
        row = tk.Frame(card.body, bg=C["card"])
        row.pack(anchor="w", pady=(10, 0))
        label(row, "이름").pack(side="left")
        self.name_var = tk.StringVar(value=self.cfg["pet"]["name"])
        entry(row, self.name_var, width=14).pack(side="left", padx=(6, 0))
        label(row, "  (비우면 캐릭터 이름)").pack(side="left")

        # ---- AI
        card = Card(p, "AI 두뇌", "대화와 일정 관리에 쓸 AI. 구독 로그인은 API 키 없이 내 계정을 그대로 써요.")
        card.pack(fill="x", pady=(0, 12))
        grid = tk.Frame(card.body, bg=C["card"])
        grid.pack(anchor="w")
        self.ai_cards = {}
        for i, (key, t, s) in enumerate(AI_OPTIONS):
            oc = OptionCard(grid, t, s, lambda k=key: self.pick_ai(k), width=240)
            oc.grid(row=i // 2, column=i % 2, padx=(0, 8), pady=4)
            self.ai_cards[key] = oc
        self.ai_detail = tk.Frame(card.body, bg=C["card"])
        self.ai_detail.pack(fill="x", pady=(10, 0))
        self.ai_test_lbl = label(card.body, "", fg=C["text"], wraplength=500)
        self.ai_test_lbl.pack(fill="x", pady=(6, 0))
        self.ai_vars = {
            "claude_api_key": tk.StringVar(value=self.cfg["ai"]["claude_api_key"]),
            "claude_model": tk.StringVar(value=self.cfg["ai"]["claude_model"]),
            "openai_api_key": tk.StringVar(value=self.cfg["ai"]["openai_api_key"]),
            "openai_model": tk.StringVar(value=self.cfg["ai"]["openai_model"]),
        }
        self.pick_ai(self.cfg["ai"]["provider"] or "claude_cli", initial=True)

        # ---- 캘린더
        card = Card(p, "캘린더", "다가오는 일정을 이틀 전, 하루 전, 당일, 그리고 시작 직전에 알려줘요.")
        card.pack(fill="x", pady=(0, 12))
        row = tk.Frame(card.body, bg=C["card"])
        row.pack(anchor="w")
        self.cal_cards = {}
        for i, (key, t, s) in enumerate(CAL_OPTIONS):
            oc = OptionCard(row, t, s, lambda k=key: self.pick_cal(k), width=158)
            oc.grid(row=0, column=i, padx=(0, 8), pady=4)
            self.cal_cards[key] = oc
        self.cal_detail = tk.Frame(card.body, bg=C["card"])
        self.cal_detail.pack(fill="x", pady=(10, 0))
        self.ical_var = tk.StringVar(value=self.cfg["calendar"]["ical_url"])
        self.pick_cal(self.cfg["calendar"]["mode"], initial=True)

        # ---- 알림
        card = Card(p, "알림 시점")
        card.pack(fill="x", pady=(0, 12))
        r = self.cfg["reminders"]
        row = tk.Frame(card.body, bg=C["card"])
        row.pack(anchor="w")
        self.day_vars = {}
        for d, t in ((2, "이틀 전"), (1, "하루 전"), (0, "당일 아침")):
            v = tk.BooleanVar(value=d in r["days_before"])
            self.day_vars[d] = v
            tk.Checkbutton(row, text=t, variable=v, font=(FONT, 10), bg=C["card"], fg=C["text"],
                           activebackground=C["card"], selectcolor="white").pack(side="left", padx=(0, 10))
        row2 = tk.Frame(card.body, bg=C["card"])
        row2.pack(anchor="w", pady=(8, 0))
        label(row2, "알림 시각").pack(side="left")
        self.time_var = tk.StringVar(value=r["day_notice_time"])
        entry(row2, self.time_var, width=7).pack(side="left", padx=(6, 18))
        label(row2, "시작 몇 분 전 (쉼표로 구분)").pack(side="left")
        self.mins_var = tk.StringVar(value=", ".join(str(m) for m in r["minutes_before"]))
        entry(row2, self.mins_var, width=10).pack(side="left", padx=(6, 0))

        # ---- 기타
        card = Card(p, "기타")
        card.pack(fill="x", pady=(0, 12))
        row = tk.Frame(card.body, bg=C["card"])
        row.pack(anchor="w")
        Button(row, "기억 모두 지우기", self.clear_memory, kind="danger", size=9).pack(side="left")
        label(card.body, f"설정과 기억은 여기에 저장돼요: {settings.DATA_DIR}", font=(FONT, 8)).pack(anchor="w", pady=(8, 0))

        # ---- footer
        foot = tk.Frame(p, bg=C["bg"])
        foot.pack(fill="x", pady=(4, 0))
        Button(foot, "저장하고 시작" if self.first_run else "저장", self.save, size=12, pad=26).pack(side="right")
        if not self.first_run:
            Button(foot, "취소", self.cancel, kind="plain", size=11).pack(side="right", padx=(0, 8))
        else:
            label(foot, "AI를 아직 연결하지 않아도 펫은 돌아다녀요.").pack(side="left", pady=8)

    # ---------------------------------------------------------------- 캐릭터
    def char_picked(self, cid, info):
        self.cfg["pet"]["character"] = cid
        self.name_var.set(info["name"])

    # ---------------------------------------------------------------- AI
    def pick_ai(self, key, initial=False):
        self.cfg["ai"]["provider"] = key
        for k, c in self.ai_cards.items():
            c.set(k == key)
        for w in self.ai_detail.winfo_children():
            w.destroy()
        self.ai_test_lbl.config(text="")
        self.cancel_login()
        d = self.ai_detail
        if key in ("claude_cli", "codex_cli"):
            self.ai_status = StatusRow(d)
            self.ai_status.pack(fill="x")
            btns = tk.Frame(d, bg=C["card"])
            btns.pack(anchor="w", pady=(8, 0))
            self.btn_install = Button(btns, "설치", lambda: self.install(key), kind="plain", size=10)
            self.btn_install.pack(side="left", padx=(0, 6))
            self.btn_login = Button(btns, "로그인", lambda: self.login(key), size=10)
            self.btn_login.pack(side="left", padx=(0, 6))
            Button(btns, "상태 새로고침", self.refresh_ai_status, kind="plain", size=10).pack(side="left", padx=(0, 6))
            Button(btns, "연결 테스트", self.test_ai, kind="plain", size=10).pack(side="left")
            # 로그인 진행 상자 (로그인 누르면 나타남)
            self.login_box = tk.Frame(d, bg=C["soft"], padx=12, pady=10)
            self.login_msg = tk.Label(self.login_box, text="", font=(FONT, 9), bg=C["soft"], fg=C["text"],
                                      justify="left", anchor="w", wraplength=480)
            self.login_msg.pack(fill="x")
            r1 = tk.Frame(self.login_box, bg=C["soft"])
            r1.pack(anchor="w", pady=(6, 0))
            self.btn_url = Button(r1, "브라우저가 안 열리면 여기 클릭", self.open_login_url, kind="plain", size=9)
            self.btn_url.pack(side="left", padx=(0, 6))
            self.btn_url.set_enabled(False)
            Button(r1, "취소", self.cancel_login, kind="plain", size=9).pack(side="left")
            r2 = tk.Frame(self.login_box, bg=C["soft"])
            r2.pack(anchor="w", pady=(6, 0))
            tk.Label(r2, text="코드를 붙여넣으라고 하면 여기에:", font=(FONT, 8), bg=C["soft"], fg=C["sub"]).pack(side="left")
            self.code_var = tk.StringVar()
            entry(r2, self.code_var, width=26).pack(side="left", padx=(6, 6))
            Button(r2, "보내기", self.send_code, kind="plain", size=9).pack(side="left")
            who = "Claude" if key == "claude_cli" else "ChatGPT"
            tool = "Claude Code" if key == "claude_cli" else "Codex CLI"
            label(d, f"'로그인'을 누르면 브라우저가 열려요. {who} 계정으로 로그인하면 끝. "
                     f"({tool}가 없으면 '설치' 먼저 — Node.js 없어도 자동으로 준비돼요)\n"
                     f"로그인 정보는 이 프로그램 전용 폴더에만 저장돼서 다른 계정과 섞이지 않아요.",
                  wraplength=520).pack(anchor="w", pady=(6, 0))
            if not initial:
                self.refresh_ai_status()
        else:
            pre = "claude" if key == "claude_api" else "openai"
            row = tk.Frame(d, bg=C["card"])
            row.pack(anchor="w")
            label(row, "API 키").pack(side="left")
            entry(row, self.ai_vars[pre + "_api_key"], show="•", width=44).pack(side="left", padx=(6, 0))
            row = tk.Frame(d, bg=C["card"])
            row.pack(anchor="w", pady=(8, 0))
            label(row, "모델").pack(side="left")
            entry(row, self.ai_vars[pre + "_model"], width=24).pack(side="left", padx=(6, 10))
            Button(row, "연결 테스트", self.test_ai, kind="plain", size=10).pack(side="left")
            label(d, "키는 이 PC의 설정 파일에 저장돼요. 사용한 만큼 요금이 나가요.", wraplength=520).pack(anchor="w", pady=(6, 0))

    def collect(self):
        ai = self.cfg["ai"]
        for k, v in self.ai_vars.items():
            ai[k] = v.get().strip()
        cid = self.cfg["pet"].get("character", "mochi")
        self.cfg["pet"]["name"] = self.name_var.get().strip() or characters.get(cid)["name"]
        self.cfg["calendar"]["ical_url"] = self.ical_var.get().strip()
        self.cfg["reminders"]["days_before"] = [d for d, v in self.day_vars.items() if v.get()]
        t = self.time_var.get().strip()
        try:
            hh, mm = map(int, t.split(":"))
            assert 0 <= hh < 24 and 0 <= mm < 60
            self.cfg["reminders"]["day_notice_time"] = f"{hh:02d}:{mm:02d}"
        except Exception:
            self.cfg["reminders"]["day_notice_time"] = "09:00"
        mins = []
        for x in self.mins_var.get().replace(" ", "").split(","):
            if x.isdigit() and int(x) > 0:
                mins.append(int(x))
        self.cfg["reminders"]["minutes_before"] = sorted(set(mins), reverse=True) or [60, 10]
        return self.cfg

    def refresh_ai_status(self):
        key = self.cfg["ai"]["provider"]
        if key not in ("claude_cli", "codex_cli") or not hasattr(self, "ai_status"):
            return
        self.ai_status.set(None, "확인 중...")
        cls = providers.CLASSES[key]
        cfg = self.collect()

        def run():
            ok, msg = cls.status(cfg)
            installed = bool(cls.cmd(cfg))
            self.q.put(("ai_status", (ok, msg, installed)))
        threading.Thread(target=run, daemon=True).start()

    def install(self, key):
        name = "claude" if key == "claude_cli" else "codex"
        if not providers.has_node():
            tool = "Claude Code" if name == "claude" else "Codex CLI"
            if not messagebox.askyesno("자동 설치",
                                       f"Node.js가 없어서 이 프로그램 전용 폴더에 Node.js(약 30MB)를 내려받은 뒤\n"
                                       f"{tool}를 설치할게요. 시스템에는 아무것도 깔리지 않고 입력할 것도 없어요.\n계속할까요?",
                                       parent=self):
                return
        self.install_proc = providers.install_cli(name)
        self.ai_status.set(None, "설치 시작... 창은 안 떠요")
        self.btn_install.set_enabled(False)

    def login(self, key):
        cls = providers.CLASSES[key]
        if not cls.cmd(self.cfg):
            messagebox.showinfo("설치 필요", "먼저 '설치' 버튼으로 설치해주세요.", parent=self)
            return
        self.cancel_login()
        self.login_proc = cls.login(self.cfg)
        self.login_box.pack(fill="x", pady=(8, 0))
        self.login_msg.config(text="브라우저를 여는 중... 로그인하고 '허용'을 누르면 자동으로 확인돼요.")
        self.btn_url.set_enabled(False)
        self.ai_status.set(None, "로그인 진행 중...")
        self.last_status_check = 0.0

    def open_login_url(self):
        if self.login_proc and self.login_proc.url:
            webbrowser.open(self.login_proc.url)

    def send_code(self):
        code = self.code_var.get().strip()
        if self.login_proc and code:
            self.login_proc.send(code)
            self.code_var.set("")
            self.login_msg.config(text="코드를 보냈어요. 확인 중...")

    def cancel_login(self):
        if self.login_proc:
            self.login_proc.stop()
            self.login_proc = None
        if hasattr(self, "login_box") and self.login_box.winfo_exists():
            self.login_box.pack_forget()

    def test_ai(self):
        cfg = self.collect()
        brain = providers.make(cfg)
        if brain is None:
            return
        self.ai_test_lbl.config(text="연결 테스트 중... (최대 1분)", fg=C["sub"])

        def run():
            ok, msg = brain.test()
            self.q.put(("ai_test", (ok, msg)))
        threading.Thread(target=run, daemon=True).start()

    # ---------------------------------------------------------------- 캘린더
    def pick_cal(self, key, initial=False):
        self.cfg["calendar"]["mode"] = key
        for k, c in self.cal_cards.items():
            c.set(k == key)
        for w in self.cal_detail.winfo_children():
            w.destroy()
        d = self.cal_detail
        if key == "oauth":
            self.cal_status = StatusRow(d)
            self.cal_status.pack(fill="x")
            btns = tk.Frame(d, bg=C["card"])
            btns.pack(anchor="w", pady=(8, 0))
            self.btn_gconnect = Button(btns, "구글 계정으로 연결", self.connect_google, size=10)
            self.btn_gconnect.pack(side="left", padx=(0, 6))
            Button(btns, "연결 해제", self.disconnect_google, kind="plain", size=10).pack(side="left")
            self.cal_help = label(d, "", wraplength=520)
            self.cal_help.pack(anchor="w", pady=(6, 0))
            # 제작자용: 클라이언트 파일 준비 도우미 (파일 없을 때만 보임)
            self.dev_box = tk.Frame(d, bg=C["soft"], padx=12, pady=10)
            tk.Label(self.dev_box, text="제작자용 · 구글 앱 등록 (한 번만, 5분)", font=(FONT, 9, "bold"),
                     bg=C["soft"], fg=C["text"]).pack(anchor="w")
            tk.Label(self.dev_box, font=(FONT, 8), bg=C["soft"], fg=C["text"], justify="left", wraplength=480,
                     text="구글은 캘린더 API를 쓰려면 앱 등록을 요구해요. 등록은 제작자가 한 번만 하고, 만든 파일을 "
                          "exe에 넣어 배포하면 받는 사람은 '구글 계정으로 연결'만 누르면 돼요.\n"
                          "1) 아래 '콘솔 열기' → 새 프로젝트 → Calendar API '사용'\n"
                          "2) OAuth 동의 화면: Google Workspace면 '내부'(검증 불필요), 아니면 '외부' + 테스트 사용자 추가 후 '프로덕션 게시'\n"
                          "3) 사용자 인증 정보 → OAuth 클라이언트 ID → 유형 '데스크톱 앱' → JSON 다운로드\n"
                          "4) 아래 '다운로드 폴더에서 자동 찾기' (또는 파일 선택). 빌드하면 exe에 자동 포함").pack(anchor="w", pady=(2, 6))
            r = tk.Frame(self.dev_box, bg=C["soft"])
            r.pack(anchor="w")
            Button(r, "콘솔 열기", lambda: webbrowser.open(
                "https://console.cloud.google.com/apis/library/calendar-json.googleapis.com"),
                kind="plain", size=9).pack(side="left", padx=(0, 6))
            Button(r, "다운로드 폴더에서 자동 찾기", self.auto_credentials, size=9).pack(side="left", padx=(0, 6))
            Button(r, "파일 선택...", self.pick_credentials, kind="plain", size=9).pack(side="left")
            if not initial:
                self.refresh_cal_status()
        elif key == "ical":
            row = tk.Frame(d, bg=C["card"])
            row.pack(anchor="w", fill="x")
            label(row, "iCal 주소").pack(side="left")
            entry(row, self.ical_var, width=48).pack(side="left", padx=(6, 8))
            Button(row, "테스트", self.test_ical, kind="plain", size=10).pack(side="left")
            self.cal_status = StatusRow(d)
            self.cal_status.pack(fill="x", pady=(8, 0))
            self.cal_status.set(None, "주소를 넣고 테스트를 눌러보세요")
            label(d, "구글 캘린더 → 설정 → 내 캘린더 → 'iCal 형식의 비공개 주소'를 복사해서 붙여넣으세요.\n"
                     "이 주소를 아는 사람은 일정을 볼 수 있으니 공유하지 마세요. 일정 추가는 구글 로그인 방식에서만 돼요.",
                  wraplength=520).pack(anchor="w", pady=(6, 0))
        else:
            label(d, "일정 알림과 일정 질문 기능이 꺼져요.").pack(anchor="w")

    def refresh_cal_status(self):
        if self.cfg["calendar"]["mode"] != "oauth" or not hasattr(self, "cal_status"):
            return
        cf = gcal.client_file()
        if not cf:
            self.cal_status.set(False, "이 프로그램에 구글 앱 등록 파일이 없어요")
            self.cal_help.config(text="등록 파일 없이도 쓸 수 있어요: 읽기는 'iCal 주소' 방식, 일정 추가는 브라우저 창으로 "
                                      "진행돼요(내용이 채워진 채 열리고 저장만 누르면 됨)."
                                      + ("" if settings.FROZEN else " 바로 추가되게 하려면 아래 제작자용 등록이 필요해요."))
            self.btn_gconnect.set_enabled(False)
            if not settings.FROZEN:      # 개발 폴더에서 실행할 때만 제작자용 도우미 표시
                self.dev_box.pack(fill="x", pady=(8, 0))
            return
        self.dev_box.pack_forget()
        self.btn_gconnect.set_enabled(True)
        self.cal_help.config(text="'구글 계정으로 연결'을 누르면 브라우저가 열려요. 캘린더를 쓸 계정으로 로그인하고 허용을 누르세요. "
                                  "'확인되지 않은 앱' 경고가 뜨면 '고급 → 이동'으로 계속하면 돼요.")
        self.cal_status.set(True, "연결됨") if gcal.TOKEN.exists() else self.cal_status.set(False, "아직 연결 안 됨")

    def _install_client(self, p):
        try:
            gcal.install_client(p)
        except Exception as e:
            messagebox.showerror("파일 확인 실패", str(e), parent=self)
            return False
        try:  # 개발 폴더에서 실행 중이면 빌드에 포함되도록 복사
            if not settings.FROZEN:
                shutil.copy(settings.DATA_DIR / "credentials.json", settings.APP_DIR / "credentials.json")
        except Exception:
            pass
        self.refresh_cal_status()
        messagebox.showinfo("완료", "등록 파일을 넣었어요. 이제 '구글 계정으로 연결'을 누르세요.\n"
                                    "build.cmd 로 빌드하면 exe에 자동으로 포함돼요.", parent=self)
        return True

    def auto_credentials(self):
        p = gcal.find_downloaded_client()
        if not p:
            messagebox.showinfo("못 찾음", "다운로드 폴더에서 client_secret*.json 을 찾지 못했어요.\n"
                                          "콘솔에서 JSON을 다운로드한 뒤 다시 눌러주세요.", parent=self)
            return
        if messagebox.askyesno("찾았어요", f"이 파일을 쓸까요?\n{p}", parent=self):
            self._install_client(str(p))

    def pick_credentials(self):
        p = filedialog.askopenfilename(parent=self, title="OAuth 클라이언트 JSON 선택",
                                       filetypes=[("JSON", "*.json")])
        if p:
            self._install_client(p)

    def connect_google(self):
        self.cal_status.set(None, "브라우저에서 로그인 중... (최대 5분)")
        self.btn_gconnect.set_enabled(False)

        def run():
            try:
                gcal.load_creds(interactive=True)
                self.q.put(("cal", (True, "연결됨")))
            except Exception as e:
                self.q.put(("cal", (False, f"실패: {str(e)[:120]}")))
        threading.Thread(target=run, daemon=True).start()

    def disconnect_google(self):
        gcal.disconnect()
        self.refresh_cal_status()

    def test_ical(self):
        url = self.ical_var.get().strip()
        if not url:
            return
        self.cal_status.set(None, "불러오는 중...")

        def run():
            try:
                import datetime as dt
                now = dt.datetime.now().astimezone()
                evs = gcal.fetch_ical(url, now - dt.timedelta(days=1), now + dt.timedelta(days=14))
                self.q.put(("cal", (True, f"연결됨 · 2주 안의 일정 {len(evs)}개")))
            except Exception as e:
                self.q.put(("cal", (False, f"실패: {str(e)[:120]}")))
        threading.Thread(target=run, daemon=True).start()

    # ---------------------------------------------------------------- misc
    def clear_memory(self):
        if messagebox.askyesno("확인", "펫이 기억하는 내용과 대화 기록을 모두 지울까요?", parent=self):
            import memory
            memory.Memory().clear()
            messagebox.showinfo("완료", "지웠어요.", parent=self)

    def poll(self):
        import time
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "ai_status" and hasattr(self, "ai_status") and self.ai_status.winfo_exists():
                    ok, msg, installed = val
                    if self.login_proc and not ok:
                        msg = "로그인 진행 중... " + msg
                    self.ai_status.set(ok, msg)
                    self.btn_install.set_enabled(not installed and self.install_proc is None)
                    self.btn_login.set_enabled(installed)
                    if ok and self.login_proc:
                        self.cancel_login()
                        self.ai_test_lbl.config(text="로그인 완료! '연결 테스트'로 확인해보세요.", fg=C["ok"])
                elif kind == "ai_test":
                    ok, msg = val
                    self.ai_test_lbl.config(text=("연결 성공! 펫의 대답: " + msg) if ok else ("연결 실패: " + msg),
                                            fg=C["ok"] if ok else C["bad"])
                elif kind == "cal" and hasattr(self, "cal_status") and self.cal_status.winfo_exists():
                    ok, msg = val
                    self.cal_status.set(ok, msg)
                    if hasattr(self, "btn_gconnect") and self.btn_gconnect.winfo_exists():
                        self.btn_gconnect.set_enabled(True)
        except queue.Empty:
            pass
        # 로그인 진행 감시
        lp = self.login_proc
        if lp is not None and hasattr(self, "login_box") and self.login_box.winfo_exists():
            if lp.url and not self.btn_url.enabled:
                self.btn_url.set_enabled(True)
                self.login_msg.config(text="브라우저에서 로그인하고 '허용'을 누르세요. 끝나면 자동으로 확인돼요.")
            now = time.time()
            if not lp.alive():
                self.login_proc = None
                self.login_box.pack_forget()
                self.refresh_ai_status()
            elif now - self.last_status_check > 5:
                self.last_status_check = now
                self.refresh_ai_status()
        ip = self.install_proc
        if ip is not None:
            if ip.alive():
                if hasattr(self, "ai_status") and self.ai_status.winfo_exists():
                    self.ai_status.set(None, "설치 중 · " + ip.status[:90])
            else:
                self.install_proc = None
                if ip.returncode != 0:
                    messagebox.showerror("설치 실패", ip.tail(8) or "설치에 실패했어요.", parent=self)
                self.refresh_ai_status()
        if self.winfo_exists():
            self.after(500, self.poll)

    def save(self):
        cfg = self.collect()
        cfg["setup_done"] = True
        settings.save(cfg)
        self.cancel_login()
        self.unbind_all("<MouseWheel>")
        self.destroy()
        self.on_done(cfg)

    def cancel(self):
        self.cancel_login()
        self.unbind_all("<MouseWheel>")
        self.destroy()
        if self.first_run:
            cfg = self.collect()
            cfg["setup_done"] = True
            settings.save(cfg)
            self.on_done(cfg)
