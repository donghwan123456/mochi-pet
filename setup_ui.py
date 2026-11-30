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
import osapi
import providers
import settings
import sprite
import websync
from ui import C, FONT, Button, rounded, scale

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
        if sub:     # 긴 설명은 줄바꿈 (안 하면 카드 폭을 넘는 부분이 양쪽에서 잘림)
            tk.Label(self, text=sub, font=(FONT, 9), bg=C["card"], fg=C["sub"], justify="left", anchor="w",
                     wraplength=int(500 * scale(master))).pack(anchor="w", fill="x")
        self.body = tk.Frame(self, bg=C["card"])
        self.body.pack(fill="x", pady=(10, 0))


class OptionCard(tk.Canvas):
    """선택 카드. 크기·좌표는 화면 배율(125~200%)에 맞춰 키움 (글자는 원래 배율을 따라 커지므로)"""

    def __init__(self, master, title, sub, on_pick, width=236, height=58):
        k = self.k = scale(master)
        width, height = int(width * k), int(height * k)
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
        k = self.k
        rounded(self, 2, 2, self.w - 2, self.h - 2, 12 * k, fill=fill, outline=outline, width=w)
        cx = 22 * k
        self.create_oval(cx - 7 * k, self.h / 2 - 7 * k, cx + 7 * k, self.h / 2 + 7 * k,
                         outline=C["accent"] if self.selected else C["line"], width=2, fill="white")
        if self.selected:
            self.create_oval(cx - 3.5 * k, self.h / 2 - 3.5 * k, cx + 3.5 * k, self.h / 2 + 3.5 * k,
                             fill=C["accent"], outline="")
        self.create_text(40 * k, self.h / 2 - 9 * k, text=self.title, anchor="w",
                         font=(FONT, 10, "bold"), fill=C["text"])
        self.create_text(40 * k, self.h / 2 + 10 * k, text=self.sub, anchor="w",
                         font=(FONT, 8), fill=C["sub"])


class CharCard(tk.Canvas):
    """캐릭터 미리보기 카드 (크기는 화면 배율에 맞춤)"""

    def __init__(self, master, info, on_pick):
        k = self.k = scale(master)
        self.W, self.H = int(118 * k), int(150 * k)
        super().__init__(master, width=self.W, height=self.H, bg=master["bg"],
                         highlightthickness=0, cursor="hand2")
        self.info, self.on_pick = info, on_pick
        self.selected = False
        self.hover = False
        self.thumb = None
        if info.get("sprite_path"):
            try:
                self.thumb = sprite.thumbnail(info["sprite_path"], int(80 * k), info.get("pixel"))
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
        S = 0.6 * self.k
        for side in (-1, 1):
            ex = cx + side * 16 * S
            self.create_polygon(ex - 8 * S, cy - 18 * S, ex + side * 6 * S, cy - 40 * S,
                                ex + 8 * S, cy - 18 * S, fill="#fff4e6", outline="#5b463c",
                                width=1.5, smooth=True)
        self.create_oval(cx - 30 * S, cy - 24 * S, cx + 30 * S, cy + 24 * S,
                         fill="#fff4e6", outline="#5b463c", width=1.5)
        k = self.k
        for side in (-1, 1):
            self.create_oval(cx + side * 10 * S - 3 * k, cy - 4 * k, cx + side * 10 * S + 3 * k, cy + 4 * k,
                             fill="#2d2320", outline="")
            self.create_oval(cx + side * 18 * S - 4 * k, cy + 4 * k, cx + side * 18 * S + 4 * k, cy + 8 * k,
                             fill="#ffb3c1", outline="")
        self.create_line(cx - 4 * k, cy + 7 * k, cx, cy + 10 * k, cx + 4 * k, cy + 7 * k, fill="#5b463c", width=1.5,
                         smooth=True)

    def draw(self):
        self.delete("all")
        k = self.k
        if self.selected:
            fill, outline, w = C["soft"], C["accent"], 2
        else:
            fill, outline, w = (C["hover"] if self.hover else "white"), C["line"], 1
        rounded(self, 2, 2, self.W - 2, self.H - 2, 14 * k, fill=fill, outline=outline, width=w)
        cx, cy = self.W / 2, 50 * k
        if self.thumb is not None:
            self.create_image(cx, cy, image=self.thumb)
        elif self.info["id"] == "mochi":
            self.draw_mochi(cx, cy + 4 * k)
        self.create_text(cx, 104 * k, text=self.info["name"], font=(FONT, 10, "bold"), fill=C["text"])
        tag = self.info.get("tagline", "")
        if len(tag) > 11:
            tag = tag[:10] + "…"
        self.create_text(cx, 124 * k, text=tag, font=(FONT, 8), fill=C["sub"])
        if self.info.get("user"):
            self.create_text(self.W - 10 * k, 12 * k, text="내 것", font=(FONT, 7), fill=C["accent"], anchor="ne")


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
                               justify="left", anchor="w", wraplength=int(500 * scale(master)))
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
                                       filetypes=[("이미지", ("*.png", "*.jpg", "*.jpeg", "*.webp", "*.gif", "*.bmp")), ("모든 파일", "*")])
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
            # 지우기 전에 다른 캐릭터로 먼저 바꿈: 이름 칸이 '지운 캐릭터의 이름' 그대로 남지 않게 (지운 뒤엔 그 이름을 알 수 없음)
            other = next((k for k in self.cards if k != info["id"]), None)
            if other:
                self.pick(other)
            characters.remove_custom(info["id"])
            self.selected = other or "mochi"
            self.refresh()


class MemoryImportDialog(tk.Toplevel):
    """다른 AI의 기억/대화 가져오기"""

    def __init__(self, master, brain_factory, on_done=None):
        super().__init__(master)
        self.brain_factory = brain_factory
        self.on_done = on_done
        self.title("기억 가져오기")
        self.config(bg=C["bg"], padx=20, pady=16)
        self.attributes("-topmost", True)
        self.resizable(False, False)
        tk.Label(self, text="다른 AI의 기억 가져오기", font=(FONT, 15, "bold"), bg=C["bg"], fg=C["text"]).pack(anchor="w")
        # 방법 1: 프롬프트 복사 링크 (굵은 '복사'를 누르면 긴 프롬프트가 클립보드에 들어감)
        r1 = tk.Frame(self, bg=C["bg"])
        r1.pack(anchor="w", pady=(6, 0))
        self.copy_lbl = tk.Label(r1, text="프롬프트 복사", font=(FONT, 10, "bold", "underline"), bg=C["bg"],
                                 fg=C["accent_dark"], cursor="hand2")
        self.copy_lbl.pack(side="left")
        self.copy_lbl.bind("<Button-1>", lambda e: self.copy_prompt())
        tk.Label(r1, text="  → ChatGPT나 Claude 대화창에 붙여넣기 → 받은 답을 아래에", font=(FONT, 9),
                 bg=C["bg"], fg=C["sub"]).pack(side="left")
        tk.Label(self, font=(FONT, 9), bg=C["bg"], fg=C["sub"], justify="left", wraplength=int(520 * scale(self)),
                 text="프롬프트가 그 AI의 기억과 과거 대화를 뒤져서 나에 대한 사실을 정리해줘요. 받은 목록을 아래 칸에 붙여넣거나, "
                      "같이 받은 conversations.json 파일을 아래 버튼으로 선택하세요. (답이 짧으면 \"더 찾아서 이어서 써줘\")\n"
                      "연결된 AI가 사용자에 대한 사실만 골라 기억에 저장해요.").pack(anchor="w", pady=(4, 10))
        box = tk.Frame(self, bg="white", highlightbackground=C["line"], highlightthickness=1)
        box.pack(fill="both")
        self.text = tk.Text(box, height=12, width=64, font=(FONT, 10), relief="flat", bg="white", fg=C["text"],
                            insertbackground=C["text"], wrap="word", padx=8, pady=6, highlightthickness=0)
        self.text.pack(fill="both")
        row = tk.Frame(self, bg=C["bg"])
        row.pack(fill="x", pady=(10, 0))
        Button(row, "받은 conversations.json 선택...", self.pick_file, kind="plain", size=10).pack(side="left")
        self.status = tk.Label(row, text="", font=(FONT, 9), bg=C["bg"], fg=C["sub"])
        self.status.pack(side="left", padx=10)
        Button(row, "가져오기", self.run, size=11, pad=22).pack(side="right")
        Button(row, "닫기", self.destroy, kind="plain", size=10).pack(side="right", padx=(0, 8))
        self.file_text = None

    def copy_prompt(self):
        try:
            text = settings.resource("prompts/export_memory.md").read_text(encoding="utf-8")
        except Exception:
            text = "지금까지 나에 대해 기억하는 걸 전부 '- ' 목록으로 빠짐없이 정리해줘. 다른 말 없이 목록만."
        self.clipboard_clear()
        self.clipboard_append(text)
        try:        # 언제 복사했는지 적어둠: 며칠 안에 다운로드 폴더에 생긴 '정리된 목록' 파일만 가져오라고 권함 (mochi.pyw watch_exports)
            (settings.DATA_DIR / "prompt_copied").write_text("1", encoding="utf-8")
        except OSError:
            pass
        self.copy_lbl.config(text="복사됨!", fg=C["ok"])
        self.after(2000, lambda: self.copy_lbl.config(text="프롬프트 복사", fg=C["accent_dark"]))
        self.status.config(text="프롬프트를 복사했어요. ChatGPT/Claude에 붙여넣고 답을 받아오세요.")

    def pick_file(self):
        import memory_import
        # (확장자 여러 개는 튜플로: "*.a;*.b" 꼴은 Windows 대화상자에서만 통하고 macOS 에서는 맞는 파일이 하나도 없게 됨)
        p = filedialog.askopenfilename(parent=self, title="conversations.json 선택",
                                       filetypes=[("conversations.json", ("*.json", "*.zip")), ("모든 파일", "*")])
        if not p or getattr(self, "_reading", None) is not None:
            return
        # 큰 내보내기 파일(수백 MB)은 읽는 데 몇 초 걸리므로 백그라운드에서 읽고, 화면은 멈추지 않게 함
        self.status.config(text="파일을 읽는 중이에요...")
        job = self._reading = {"done": None}

        def work():
            try:
                job["done"] = ("ok",) + tuple(memory_import.read_export(p))
            except MemoryError:
                job["done"] = ("error", "파일이 너무 커서 읽지 못했어요.")
            except Exception as e:
                job["done"] = ("error", str(e)[:300])
        threading.Thread(target=work, daemon=True).start()

        def watch():
            if not self.winfo_exists():
                return
            if job["done"] is None:
                self.after(300, watch)
                return
            self._reading = None
            if job["done"][0] == "ok":
                self.load_text(job["done"][1], job["done"][2])
            else:
                self.status.config(text="파일을 읽지 못했어요.")
                messagebox.showerror("읽기 실패", job["done"][1], parent=self)
        self.after(300, watch)

    def load_text(self, text, count):
        """파일에서 읽은 내용을 받음. '이미 정리된 목록'은 AI를 거치지 않고 그대로 저장되므로, 숨겨 두지 않고 보이는 칸에 넣어
        저장하기 전에 눈으로 확인하고 고칠 수 있게 함 (모르는 파일이 기억을 통째로 채워버리지 않게)"""
        import memory_import
        try:
            items = memory_import.curated(text)
        except Exception:
            items = None
        if items is not None:
            # 목록은 한 번에 CURATED_MAX 개까지만 저장되므로 그만큼만 보여줌 (아주 긴 목록도 숨기지 않고 '저장될 것'을 그대로 보여줌)
            cap = int(getattr(memory_import, "CURATED_MAX", 200))
            shown = items[:cap]
            if self.text.get("1.0", "end").strip():
                self.text.insert("end", "\n")
            self.text.insert("end", "\n".join("- " + s for s in shown) + "\n")
            self.text.see("1.0")
            self.status.config(text=f"파일의 목록 {len(shown)}개를 위 칸에 넣었어요. 훑어보고 '가져오기'를 누르세요."
                               + (f" (전체 {len(items)}개 중 앞의 {cap}개만)" if len(items) > cap else ""))
        else:
            self.file_text = text
            self.status.config(text=f"파일에서 대화 {count}개를 읽었어요. '가져오기'를 누르면 AI가 사실만 골라내요.")

    def run(self):
        import memory_import
        if getattr(self, "_job", None) is not None:
            return                          # 이미 가져오는 중 (두 번 누르면 같은 내용이 다른 말로 두 번 저장됨)
        pasted = self.text.get("1.0", "end").strip()
        # 붙여넣은 목록과 고른 파일은 따로 처리: 섞으면 '이미 정리된 목록'을 알아보지 못해 AI를 거치며 줄어듦
        parts = [p for p in (pasted, (self.file_text or "").strip()) if p]
        if not parts:
            messagebox.showinfo("비어 있음", "붙여넣은 글이나 파일이 없어요.", parent=self)
            return
        brain = self.brain_factory()
        if brain is None and any(memory_import.curated(p) is None for p in parts):
            # AI 없이 대화 원문을 넣으면 대화 줄이 그대로 '기억'으로 저장돼 버림
            messagebox.showinfo("AI 연결 필요", "대화에서 사실을 골라내려면 AI를 먼저 연결해 주세요.\n"
                                                "('- '로 정리된 목록은 AI 없이도 그대로 가져올 수 있어요)", parent=self)
            return
        self.status.config(text="AI가 사실을 골라내는 중... (30초 안팎)" if brain else "저장 중...")
        job = self._job = {"done": None, "progress": None}

        def work():
            try:
                import memory
                mem = memory.Memory(load_log=False)
                facts = []
                for part in parts:
                    facts += memory_import.extract_facts(part, brain, known=mem.facts + facts, max_chunks=12,
                                                         progress=lambda i, n: job.update(progress=(i, n)))
                # 한 번에 저장 (하나씩 저장하면 수백 개일 때 몇 초씩 걸림). 덧붙이기만 함: 자리가 모자라도
                # 내가 직접 알려준 예전 기억을 밀어내지 않음 (못 넣은 개수는 알려줌)
                added = mem.remember_many(facts, displace=False)
                job["done"] = ("ok", added, (len(facts), int(getattr(mem, "left_out", 0) or 0)))
            except Exception as e:
                msg = str(e)[:300]
                try:        # '실패: claude' 같은 맨 오류 대신 사람이 읽을 수 있는 말로 (로그인 필요, 설치 필요 등)
                    if brain is not None:
                        msg = brain.friendly(e) or msg
                except Exception:
                    pass
                job["done"] = ("error", msg, 0)
        threading.Thread(target=work, daemon=True).start()
        self.after(300, self._watch)

    def _watch(self):
        """작업 스레드의 진행 상황을 Tk 스레드에서 확인 (스레드에서 창을 직접 건드리지 않음)"""
        job = getattr(self, "_job", None)
        if job is None or not self.winfo_exists():
            return
        if job["done"] is None:
            if job["progress"] and job["progress"][1] > 1:
                self.status.config(text=f"AI가 사실을 골라내는 중... ({job['progress'][0]}/{job['progress'][1]})")
            self.after(300, self._watch)
            return
        self._job = None
        kind, a, b = job["done"]
        if kind == "ok":
            self.finish(a, b)
        else:
            self.status.config(text="가져오지 못했어요.")
            messagebox.showerror("실패", a, parent=self)

    def finish(self, added, counts):
        total, left = counts if isinstance(counts, tuple) else (counts, 0)
        dup = max(0, total - added - left)
        self.status.config(text=f"{total}개를 찾아 새로 {added}개를 기억했어요." + (f" (이미 알던 것 {dup}개)" if dup else "")
                           + (f" 자리가 없어 {left}개는 못 넣었어요." if left else ""))
        if self.on_done:
            self.on_done()
        messagebox.showinfo("완료", f"{added}개의 사실을 기억에 저장했어요.\n"
                            + (f"기억할 수 있는 자리가 다 차서 {left}개는 넣지 못했어요. '기억 보기·고치기'에서 정리한 뒤 다시 가져올 수 있어요.\n" if left else "")
                            + "대화창에서 \"나에 대해 뭐 알아?\"라고 물어보세요.", parent=self)


class MemoryWindow(tk.Toplevel):
    """펫이 나에 대해 기억하는 것을 보고, 고치고, 지우는 창"""

    def __init__(self, master, on_change=None):
        super().__init__(master)
        self.on_change = on_change
        self.title("펫이 기억하는 것")
        self.config(bg=C["bg"], padx=20, pady=16)
        self.attributes("-topmost", True)
        k = scale(self)
        self.minsize(int(460 * k), int(420 * k))
        tk.Label(self, text="펫이 기억하는 것", font=(FONT, 15, "bold"), bg=C["bg"], fg=C["text"]).pack(anchor="w")
        self.count = label(self, "")
        self.count.pack(anchor="w", pady=(2, 8))
        row = tk.Frame(self, bg=C["bg"])
        row.pack(fill="x")
        label(row, "찾기").pack(side="left")
        self.find_var = tk.StringVar()
        entry(row, self.find_var, width=30).pack(side="left", padx=(6, 0))
        self.find_var.trace_add("write", lambda *a: self.fill())
        box = tk.Frame(self, bg="white", highlightbackground=C["line"], highlightthickness=1)
        box.pack(fill="both", expand=True, pady=(8, 0))
        sb = tk.Scrollbar(box, orient="vertical")
        self.lb = tk.Listbox(box, font=(FONT, 10), relief="flat", bg="white", fg=C["text"], height=16, width=62,
                             selectmode="extended", activestyle="none", highlightthickness=0,
                             selectbackground=C["soft"], selectforeground=C["text"], yscrollcommand=sb.set)
        sb.config(command=self.lb.yview)
        sb.pack(side="right", fill="y")
        self.lb.pack(side="left", fill="both", expand=True)
        self.lb.bind("<<ListboxSelect>>", self.on_select)
        row = tk.Frame(self, bg=C["bg"])
        row.pack(fill="x", pady=(10, 0))
        self.edit_var = tk.StringVar()
        entry(row, self.edit_var, width=44).pack(side="left")
        Button(row, "추가", self.add, kind="plain", size=10).pack(side="left", padx=(8, 0))
        Button(row, "고치기", self.replace, kind="plain", size=10).pack(side="left", padx=(6, 0))
        row = tk.Frame(self, bg=C["bg"])
        row.pack(fill="x", pady=(8, 0))
        Button(row, "고른 것 지우기", self.delete, kind="danger", size=10).pack(side="left")
        Button(row, "닫기", self.destroy, kind="plain", size=10).pack(side="right")
        label(self, "회색 글씨는 다른 곳의 대화에서 자동으로 모은 것이에요(덜 확실함). 고치면 직접 알려준 기억이 돼요. "
                    "대화 중에 \"그건 틀렸어, 지워줘\"라고 말해도 지워져요.", wraplength=440).pack(anchor="w", pady=(8, 0))
        self.items = []             # 목록에 보이는 순서대로 (문장, 자동 여부)
        self.fill()

    def mem(self):
        import memory
        return memory.Memory(load_log=False)

    def fill(self):
        m = self.mem()
        q = self.find_var.get().strip().lower()
        rows = [(f, False) for f in reversed(m.facts)] + [(f, True) for f in reversed(m.auto_facts)]
        self.items = [r for r in rows if q in r[0].lower()] if q else rows
        self.lb.delete(0, "end")
        for i, (f, auto) in enumerate(self.items):
            self.lb.insert("end", f)
            if auto:
                self.lb.itemconfig(i, fg=C["sub"])
        self.count.config(text=f"직접 알려주거나 가져온 것 {len(m.facts)}개 · 자동으로 모은 것 {len(m.auto_facts)}개"
                               + (f" · 찾은 것 {len(self.items)}개" if q else ""))

    def chosen(self):
        return [self.items[i] for i in self.lb.curselection() if i < len(self.items)]

    def on_select(self, e=None):
        sel = self.chosen()
        if len(sel) == 1:
            self.edit_var.set(sel[0][0])

    def changed(self):
        self.fill()
        if self.on_change:
            self.on_change()

    def add(self):
        text = self.edit_var.get().strip()
        if not text:
            return
        try:
            self.mem().remember(text)
        except Exception as e:
            messagebox.showerror("실패", f"저장하지 못했어요.\n{str(e)[:200]}", parent=self)
            return
        self.edit_var.set("")
        self.changed()

    def replace(self):
        sel, text = self.chosen(), self.edit_var.get().strip()
        if len(sel) != 1 or not text:
            messagebox.showinfo("고치기", "목록에서 하나를 고른 뒤, 아래 칸의 글을 고치고 눌러주세요.", parent=self)
            return
        old = sel[0][0]
        if text == old:
            return
        import memory
        if not memory.clean_fact(text):         # 저장할 수 없는 글이면 예전 문장을 지우기 전에 알려줌
            messagebox.showinfo("고치기", "두 글자 이상의 문장으로 적어 주세요.", parent=self)
            return
        try:
            m = self.mem()
            m.forget(old)
            try:
                m.remember(text)
            except Exception:
                m.remember(old)                 # 새 문장을 못 넣었으면 예전 문장을 되살림 (조용히 사라지지 않게)
                raise
        except Exception as e:
            messagebox.showerror("실패", f"고치지 못했어요.\n{str(e)[:200]}", parent=self)
            self.changed()
            return
        self.edit_var.set("")
        self.changed()

    def delete(self):
        sel = self.chosen()
        if not sel:
            return
        if len(sel) > 1 and not messagebox.askyesno("지우기", f"고른 {len(sel)}개를 지울까요?", parent=self):
            return
        try:
            m = self.mem()
            for f, _ in sel:
                m.forget(f)
        except Exception as e:
            messagebox.showerror("실패", f"지우지 못했어요.\n{str(e)[:200]}", parent=self)
        self.edit_var.set("")
        self.changed()


def entry(master, var, show=None, width=40):
    f = tk.Frame(master, bg=C["line"], padx=1, pady=1)
    e = tk.Entry(f, textvariable=var, font=(FONT, 10), relief="flat", bg="white",
                 fg=C["text"], insertbackground=C["text"], show=show, width=width)
    e.pack(ipady=5, ipadx=6)
    return f


def label(master, text, **kw):
    kw.setdefault("font", (FONT, 9))
    kw.setdefault("fg", C["sub"])
    if kw.get("wraplength"):            # 줄바꿈 폭(픽셀)은 화면 배율에 맞춰 키움
        kw["wraplength"] = int(kw["wraplength"] * scale(master))
    return tk.Label(master, text=text, bg=master["bg"], justify="left", anchor="w", **kw)


class StatusRow(tk.Frame):
    def __init__(self, master):
        super().__init__(master, bg=master["bg"])
        self.dot = tk.Canvas(self, width=12, height=12, bg=master["bg"], highlightthickness=0)
        self.dot.pack(side="left", padx=(0, 6))
        self.lbl = tk.Label(self, text="", font=(FONT, 9), bg=master["bg"], fg=C["text"], anchor="w",
                            justify="left", wraplength=int(480 * scale(master)))
        self.lbl.pack(side="left", fill="x", expand=True)
        self.set(None, "확인 중...")

    def set(self, ok, text):
        color = C["sub"] if ok is None else C["ok"] if ok else C["warn"]
        self.dot.delete("all")
        self.dot.create_oval(1, 1, 11, 11, fill=color, outline="")
        self.lbl.config(text=text)


# ====================================================================== 설정 창
class SetupWindow(tk.Toplevel):
    def __init__(self, master, cfg, on_done, first_run=False, actions=None):
        super().__init__(master)
        self.cfg = copy.deepcopy(cfg)
        br0 = self.cfg.get("briefing", {})
        self._briefing0 = self._briefing(br0.get("enabled", True), br0.get("interests", ""))     # 창을 열 때의 브리핑 설정
        self.briefing_touched = False
        self.on_done = on_done
        self.first_run = first_run
        self.actions = actions or {}
        self.q = queue.Queue()
        self.login_proc = None
        self.install_proc = None
        self.last_status_check = 0.0
        self.ai_ok = False              # 마지막으로 확인한 로그인 상태 (다시 로그인할 때 구분용)
        self.relogin = False
        self.logout_proc = None
        self.title(f"펫 설정  ·  v{settings.VERSION}")
        self.config(bg=C["bg"])
        self.resizable(False, True)
        S = self.S = scale(self)
        # 창 높이·위치는 작업 영역(작업 표시줄 제외) 기준: 배율이 큰 노트북에서 아래쪽이 화면 밖으로 나가지 않게
        left, top, bottom = 0, 0, self.winfo_screenheight() - int(60 * S)
        try:
            left, top, _, bottom = osapi.work_area(self)
        except Exception:
            pass
        h = int(max(420, min(880 * S, (bottom - top) - 56 * S)))
        self.geometry(f"{int(600 * S)}x{h}+{left + int(60 * S)}+{top + 6}")
        self.protocol("WM_DELETE_WINDOW", self.cancel)

        # 저장 버튼은 스크롤되는 내용 밖(창 맨 아래)에 고정: 긴 설정을 끝까지 내리지 않아도 항상 보임
        foot = tk.Frame(self, bg=C["bg"], padx=22, pady=10, highlightbackground=C["line"], highlightthickness=1)
        foot.pack(side="bottom", fill="x")
        Button(foot, "저장하고 시작" if first_run else "저장", self.save, size=12, pad=26).pack(side="right")
        if not first_run:
            Button(foot, "취소", self.cancel, kind="plain", size=11).pack(side="right", padx=(0, 8))
        else:
            label(foot, "AI를 아직 연결하지 않아도 펫은 돌아다녀요.").pack(side="left", pady=8)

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
        self.bind("<MouseWheel>", self._wheel)       # 이 창 안에서 굴린 휠만 (bind_all 은 대화창 스크롤까지 가로챔)
        try:
            self.bind("<TouchpadScroll>", self._touchpad)       # Tk 9 에만 있는 이벤트 (없는 버전에서는 오류 → 무시)
        except tk.TclError:
            pass

        self.build()
        self.after(100, self.poll)
        self.after(200, self.refresh_ai_status)
        self.after(200, self.refresh_cal_status)

    def _wheel(self, e):
        try:
            self.cv.yview_scroll(osapi.wheel_units(e), "units")
        except Exception:
            pass

    def _touchpad(self, e):
        """Tk 9 (맥): 트랙패드 두 손가락 쓸기. 이동량(픽셀)을 모아 두었다가 30픽셀마다 한 칸씩 스크롤"""
        try:
            self._tp_acc = getattr(self, "_tp_acc", 0) - osapi.touchpad_dy(e)
            steps = int(self._tp_acc / 30)
            if steps:
                self._tp_acc -= steps * 30
                self.cv.yview_scroll(steps, "units")
        except Exception:
            pass

    # ---------------------------------------------------------------- build
    def build(self):
        p = self.page
        tk.Label(p, text="펫 설정", font=(FONT, 18, "bold"), bg=C["bg"], fg=C["text"]).pack(anchor="w")
        label(p, "캐릭터를 고르고 AI와 캘린더를 연결하면 펫이 비서가 돼요. 나중에 펫을 오른쪽 클릭 → '설정'에서 언제든 바꿀 수 있어요.",
              wraplength=540).pack(anchor="w", pady=(2, 14))
        if settings.TEMP_RUN:           # 압축 파일 안에서 바로 실행한 경우 (그 위치는 곧 사라짐)
            label(p, "지금은 압축 파일 안에서 바로 실행 중이에요. 창을 닫고 Mochi 파일을 바탕화면 같은 곳에 꺼낸 뒤 다시 실행해 주세요. "
                     "(이대로 쓰면 자동 실행이 등록되지 않고, 다음에 실행 파일을 찾을 수 없어요)",
                  fg=C["warn"], wraplength=540).pack(anchor="w", pady=(0, 12))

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
        label(row, "    내 지역").pack(side="left")
        self.city_var = tk.StringVar(value=self.cfg["pet"].get("city", "서울"))
        entry(row, self.city_var, width=10).pack(side="left", padx=(6, 0))
        label(row, " (날씨용)").pack(side="left")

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
        # 답변 속도: 모델과 생각 깊이의 조합을 세 단계로 (providers.SPEEDS)
        row = tk.Frame(card.body, bg=C["card"])
        row.pack(anchor="w", pady=(8, 0))
        tk.Label(row, text="답변 속도", font=(FONT, 10, "bold"), bg=C["card"], fg=C["text"]).pack(side="left", padx=(0, 10))
        speed = self.cfg["ai"].get("speed")
        self.speed_var = tk.StringVar(value=speed if speed in ("fast", "balanced", "smart") else "balanced")
        for key, t in (("fast", "빠르게"), ("balanced", "균형 (추천)"), ("smart", "똑똑하게")):
            tk.Radiobutton(row, text=t, value=key, variable=self.speed_var, font=(FONT, 10), bg=C["card"], fg=C["text"],
                           activebackground=C["card"], selectcolor="white").pack(side="left", padx=(0, 10))
        label(card.body, "빠르게: 가벼운 모델로 바로 답해요. 똑똑하게: 가장 좋은 모델로 깊이 생각하지만 첫 글자가 늦게 나오고 "
                         "구독 사용량이 빨리 닳아요.", wraplength=520).pack(anchor="w", pady=(2, 0))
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
        if self.actions.get("cal_refresh"):
            row = tk.Frame(card.body, bg=C["card"])
            row.pack(anchor="w", pady=(8, 0))
            Button(row, "일정 지금 새로고침", self.cal_refresh_now, kind="plain", size=9).pack(side="left")
            self.cal_refresh_lbl = label(row, "")
            self.cal_refresh_lbl.pack(side="left", padx=(8, 0))

        # ---- 아침 브리핑 / 관심 분야
        card = Card(p, "아침 브리핑", "PC를 켜면 하루 한 번, 오늘 일정과 날씨를 말풍선으로 알려줘요. (기다림 없이 바로 떠요)")
        card.pack(fill="x", pady=(0, 12))
        br = self.cfg.get("briefing", {})
        self.brief_enabled = tk.BooleanVar(value=bool(br.get("enabled", True)))
        tk.Checkbutton(card.body, text="아침 브리핑 받기", variable=self.brief_enabled, font=(FONT, 10), bg=C["card"],
                       fg=C["text"], activebackground=C["card"], selectcolor="white").pack(anchor="w")
        tk.Label(card.body, text="관심 분야 소식도 아침에 브리핑 받을래요?", font=(FONT, 10, "bold"), bg=C["card"],
                 fg=C["text"]).pack(anchor="w", pady=(10, 0))
        row = tk.Frame(card.body, bg=C["card"])
        row.pack(anchor="w", pady=(4, 0))
        label(row, "관심 분야").pack(side="left")
        self.interests_var = tk.StringVar(value=br.get("interests", ""))
        entry(row, self.interests_var, width=46).pack(side="left", padx=(6, 0))
        label(card.body, "쉼표로 구분해서 적어주세요 (예: AI, 항만 물류, 야구). 적어두면 PC를 켠 뒤 1시간 안에 그날의 최신 소식을 "
                         "웹에서 찾아 대화창에 브리핑해 줘요. 비워두면 일정·날씨만 알려줘요.\n"
                         "(AI 연결이 필요하고, 하루 한 번 AI 사용량이 들어요)", wraplength=520).pack(anchor="w", pady=(6, 0))

        # ---- 일정 알림
        card = Card(p, "일정 알림 시점", "캘린더 일정을 언제 미리 알려줄지 정해요. 채팅으로 맞춘 알림·타이머는 그 시각에 바로 울려요.")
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

        # ---- 기억 모으기 (전부 선택 사항: 켠 것만 동작)
        card = Card(p, "기억 모으기", "펫이 나를 더 잘 알게 하는 방법들이에요. 전부 선택 사항이고, 켠 것만 동작해요.")
        card.pack(fill="x", pady=(0, 12))

        def check(var, text):
            cb = tk.Checkbutton(card.body, text=text, variable=var, font=(FONT, 10), bg=C["card"], fg=C["text"],
                                activebackground=C["card"], selectcolor="white", wraplength=int(480 * self.S),
                                justify="left")
            cb.pack(anchor="w", pady=(10, 0))
            return cb

        def hint(text):
            label(card.body, text, wraplength=500).pack(anchor="w", padx=(22, 0))

        row = tk.Frame(card.body, bg=C["card"])
        row.pack(anchor="w")
        Button(row, "다른 AI 기억 가져오기...", self.import_memory, size=10).pack(side="left", padx=(0, 8))
        label(row, "추천 · 1분").pack(side="left")
        Button(row, "기억 보기·고치기...", self.open_memory, kind="plain", size=10).pack(side="left", padx=(14, 0))
        hint("ChatGPT나 Claude에 프롬프트를 한 번 붙여넣고, 받은 결과를 가져와요. 한 달에 한 번쯤 다시 하면 그동안 쌓인 것도 따라와요.")

        self.share_var = tk.BooleanVar(value=bool(self.cfg.get("share_memory")))
        check(self.share_var, "다른 AI 앱에서도 펫의 기억 쓰기 (Claude 앱 · Claude Code · Codex)")
        hint("이 PC에 깔린 그 앱들의 설정에 '기억 도구'를 등록해요. 그 앱에서 대화할 때 내 기억을 읽고, 새로 알게 된 것을 저장할 수 있어요. "
             "끄면 등록을 지워요. 그 앱을 회사 계정으로 쓴다면 내 개인 기억이 회사 계정의 대화에 들어갈 수 있어요.")

        self.local_var = tk.BooleanVar(value=bool(self.cfg.get("local_import", {}).get("enabled")))
        check(self.local_var, "이 PC의 Claude Code · Codex 기록에서 기억 뽑기")
        hint("내가 그 도구에 입력한 말만 읽어서(최근 90일 기록부터), 위에서 연결한 AI로 보내 오래 기억할 사실만 정리해요. PC를 안 쓸 때 조금씩 해요. "
             "업무 내용이 개인 AI 계정으로 넘어갈 수 있으니, 회사 일에 쓰는 PC라면 켜기 전에 확인하세요.")

        ws = self.cfg.get("websync", {})
        self.ws_enabled = tk.BooleanVar(value=bool(ws.get("enabled") and ws.get("consent")))
        self.ws_interval = tk.StringVar(value=str(ws.get("interval_min", 240)))
        self.ws_limit = tk.StringVar(value=str(ws.get("limit", 10)))
        if osapi.WIN:
            self.build_websync(card, check, hint)
        else:       # 읽는 동안 브라우저 창을 화면 밖에 숨겨 두는 방식이 Windows 에서만 통함
            label(card.body, "웹 대화 자동 가져오기(실험 기능)는 지금은 Windows 에서만 쓸 수 있어요. "
                             "위의 '다른 AI 기억 가져오기'를 쓰세요.", wraplength=520).pack(anchor="w", pady=(14, 0))
        self.build_misc(p)

    def build_websync(self, card, check, hint):
        tk.Label(card.body, text="웹 대화 자동 가져오기 (실험 기능 · 켜기 전에 읽어주세요)", font=(FONT, 10, "bold"),
                 bg=C["card"], fg=C["text"]).pack(anchor="w", pady=(14, 0))
        label(card.body,
              "· 펫 전용 브라우저가 내 계정으로 로그인된 채, 내가 자리를 비운 사이 ChatGPT·Claude 대화를 열어 화면의 글을 읽어요. "
              "휴대폰이나 앱에서 한 대화도 같은 계정이면 읽을 수 있어요.\n"
              "· OpenAI와 Anthropic의 이용약관은 자동화된 접속과 데이터 추출을 금지해요. 드물게 계정이 제한·정지될 수 있고, "
              "그 책임은 계정 주인에게 있어요. 회사(Team·Business·Enterprise) 계정에는 쓰지 마세요.\n"
              "· 읽어온 대화는 이 PC에 저장되고, 기억으로 정리하기 위해 위에서 연결한 AI로 전송돼요.\n"
              "· 약관 걱정 없는 방법은 위의 '다른 AI 기억 가져오기'예요.", wraplength=520).pack(anchor="w", pady=(2, 0))
        check(self.ws_enabled, "내용을 이해했고, 내 개인 계정에서만 사용할게요 (자동 가져오기 켜기)")
        row = tk.Frame(card.body, bg=C["card"])
        row.pack(anchor="w", pady=(6, 0), padx=(22, 0))
        label(row, "주기(분, 최소 60)").pack(side="left")
        entry(row, self.ws_interval, width=5).pack(side="left", padx=(6, 14))
        label(row, "한 번에 최대").pack(side="left")
        entry(row, self.ws_limit, width=4).pack(side="left", padx=(6, 4))
        label(row, "개 대화").pack(side="left")
        row = tk.Frame(card.body, bg=C["card"])
        row.pack(anchor="w", pady=(8, 0), padx=(22, 0))
        Button(row, "로그인 창 열기 (처음 한 번)", self.ws_login, kind="plain", size=10).pack(side="left", padx=(0, 6))
        Button(row, "지금 동기화", self.ws_now, kind="plain", size=10).pack(side="left", padx=(0, 6))
        self.ws_status = label(card.body, "", wraplength=500)
        self.ws_status.pack(anchor="w", pady=(6, 0), padx=(22, 0))
        hint("로그인 창은 펫 전용 브라우저 프로필이라 평소 쓰는 크롬과 섞이지 않아요. 로그인한 뒤 창을 닫으면 돼요. "
             "자동 가져오기는 PC를 3분 넘게 안 만질 때만, 전원이 연결돼 있을 때만 조용히 돌고, 돌아오면 멈춰요. "
             "사이트 목록의 첫 화면(최근 대화)만 읽으니, 오래된 대화까지 한꺼번에 가져오려면 위의 '다른 AI 기억 가져오기'를 쓰세요.")
        if not websync.find_browser():
            self.ws_status.config(text="크롬이나 엣지가 없어서 이 기능을 쓸 수 없어요.", fg=C["warn"])

    def build_misc(self, p):
        # ---- 동작 · 기타
        card = Card(p, "동작 · 기타")
        card.pack(fill="x", pady=(0, 12))
        app = self.cfg.get("app", {})
        self.autostart_var = tk.BooleanVar(value=bool(app.get("autostart")))
        tk.Checkbutton(card.body, text=("윈도우를 켜면" if osapi.WIN else "컴퓨터를 켜면")
                       + " 자동으로 실행 (펫이 꺼져 있으면 알림·브리핑이 안 와요)",
                       variable=self.autostart_var, font=(FONT, 10), bg=C["card"], fg=C["text"],
                       activebackground=C["card"], selectcolor="white").pack(anchor="w")
        self.icon_var = tk.BooleanVar(value=bool(app.get("desktop_icon", True)))
        if osapi.WIN:
            tk.Checkbutton(card.body, text="바탕화면에 모찌 아이콘 만들기 (더블클릭하면 펫이 켜지거나 화면에 다시 나와요)",
                           variable=self.icon_var, font=(FONT, 10), bg=C["card"], fg=C["text"],
                           activebackground=C["card"], selectcolor="white").pack(anchor="w", pady=(6, 0))
        self.dnd_var = tk.BooleanVar(value=bool(app.get("hide_on_fullscreen", True)))
        self.capture_var = tk.BooleanVar(value=bool(app.get("hide_from_capture")))
        self.hotkey_var = tk.StringVar(value=app.get("hotkey", "ctrl+alt+m") or "")
        if osapi.WIN:       # 아래 세 가지는 Windows 기능을 써서 만든 것이라 다른 OS 에서는 보이지 않게 함 (눌러도 아무 일 없는 설정을 두지 않음)
            tk.Checkbutton(card.body, text="방해 금지: 전체화면 앱·발표·게임 중에는 숨기기",
                           variable=self.dnd_var, font=(FONT, 10), bg=C["card"], fg=C["text"],
                           activebackground=C["card"], selectcolor="white").pack(anchor="w")
            label(card.body, "숨어 있는 동안 생긴 알림은 끝난 뒤에 보여줘요. 채팅으로 직접 맞춘 알림·타이머는 그 시각에 소리로만 알려줘요 "
                             "(발표 중에는 소리도 안 내요). 잠깐만 조용히 시키려면 펫 오른쪽 클릭 → '1시간 조용히'.",
                  wraplength=500).pack(anchor="w", padx=(22, 0))
            tk.Checkbutton(card.body, text="화면 공유·녹화·캡처에 펫과 대화창이 안 찍히게 하기",
                           variable=self.capture_var, font=(FONT, 10), bg=C["card"], fg=C["text"],
                           activebackground=C["card"], selectcolor="white").pack(anchor="w", pady=(6, 0))
            label(card.body, "창만 공유하는 화상회의에서도 일정 알림 말풍선이나 대화 내용이 상대에게 보이지 않아요. "
                             "켜두면 내 스크린샷에도 펫이 안 찍혀요.", wraplength=500).pack(anchor="w", padx=(22, 0))
            row = tk.Frame(card.body, bg=C["card"])
            row.pack(anchor="w", pady=(8, 0))
            label(row, "대화창 단축키", fg=C["text"], font=(FONT, 10)).pack(side="left")
            entry(row, self.hotkey_var, width=14).pack(side="left", padx=(8, 8))
            label(row, "어디서든 눌러서 대화창을 열고 닫아요. 비우면 꺼져요.").pack(side="left")
        else:
            label(card.body, "잠깐 조용히 시키려면 펫을 오른쪽 클릭(또는 Control+클릭) → '1시간 조용히'. "
                             "화면을 잠그면 펫도 쉬어요.", wraplength=500).pack(anchor="w", padx=(22, 0))
        self.update_var = tk.BooleanVar(value=bool(app.get("check_updates", True)))
        tk.Checkbutton(card.body, text="새 버전이 나오면 알려주기 (하루 한 번 버전 번호만 확인)",
                       variable=self.update_var, font=(FONT, 10), bg=C["card"], fg=C["text"],
                       activebackground=C["card"], selectcolor="white").pack(anchor="w", pady=(6, 0))
        row = tk.Frame(card.body, bg=C["card"])
        row.pack(anchor="w", pady=(10, 0))
        Button(row, "기억 모두 지우기", self.clear_memory, kind="danger", size=9).pack(side="left")
        self.clear_lbl = label(row, "  기억, 대화 기록, 가져온 웹 대화까지 이 PC에서 지워요.")
        self.clear_lbl.pack(side="left")
        row = tk.Frame(card.body, bg=C["card"])
        row.pack(anchor="w", pady=(8, 0))
        Button(row, "진단 정보 내보내기", self.export_diag, kind="plain", size=9).pack(side="left", padx=(0, 8))
        if not self.first_run:
            Button(row, "모찌 제거...", self.uninstall, kind="plain", size=9).pack(side="left")
        self.diag_lbl = label(card.body, "문제가 있을 때 '진단 정보 내보내기'로 만든 파일을 제작자에게 보내면 돼요. "
                                         "오류 기록과 환경 정보만 들어가고 대화·기억·일정 내용은 들어가지 않아요.", wraplength=500)
        self.diag_lbl.pack(anchor="w", pady=(4, 0))
        label(card.body, f"설정과 기억은 여기에 저장돼요: {settings.DATA_DIR}", font=(FONT, 8)).pack(anchor="w", pady=(8, 0))

    # ---------------------------------------------------------------- 캐릭터
    def char_picked(self, cid, info):
        # 이름 칸은 비어 있거나 '이전 캐릭터의 기본 이름' 그대로일 때만 새 캐릭터 이름으로 바꿈 (직접 지은 이름은 유지)
        old = characters.get(self.cfg["pet"].get("character", "mochi"))["name"]
        if self.name_var.get().strip() in ("", old):
            self.name_var.set(info["name"])
        self.cfg["pet"]["character"] = cid

    # ---------------------------------------------------------------- AI
    def pick_ai(self, key, initial=False):
        if not initial and key == self.cfg["ai"].get("provider") and self.login_proc and self.login_proc.alive():
            return          # 로그인하는 중에 같은 카드를 다시 눌러도 진행 중인 로그인을 끊지 않음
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
            self.btn_login.set_enabled(False)       # 상태 확인이 끝나면 켜짐 (확인 전에 누르면 '이미 로그인됨' 결과가 새 로그인을 끊어버림)
            self.btn_logout = Button(btns, "로그아웃", lambda: self.logout(key), kind="plain", size=10)
            self.btn_logout.pack(side="left", padx=(0, 6))
            self.btn_logout.set_enabled(False)
            Button(btns, "상태 새로고침", self.refresh_ai_status, kind="plain", size=10).pack(side="left", padx=(0, 6))
            Button(btns, "연결 테스트", self.test_ai, kind="plain", size=10).pack(side="left")
            # 로그인 진행 상자 (로그인 누르면 나타남)
            self.login_box = tk.Frame(d, bg=C["soft"], padx=12, pady=10)
            self.login_msg = tk.Label(self.login_box, text="", font=(FONT, 9), bg=C["soft"], fg=C["text"],
                                      justify="left", anchor="w", wraplength=int(480 * self.S))
            self.login_msg.pack(fill="x")
            r1 = tk.Frame(self.login_box, bg=C["soft"])
            r1.pack(anchor="w", pady=(6, 0))
            self.btn_url = Button(r1, "브라우저가 안 열리면 여기 클릭", self.open_login_url, kind="plain", size=9)
            self.btn_url.pack(side="left", padx=(0, 6))
            self.btn_url.set_enabled(False)
            Button(r1, "취소", lambda: (self.cancel_login(), self.refresh_ai_status()), kind="plain", size=9).pack(side="left")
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
            label(d, "키는 이 PC의 설정 파일에 저장돼요. 사용한 만큼 요금이 나가요. "
                     + ("모델 칸을 비워두면 아래 '답변 속도'에 맞춰 자동으로 골라요." if key == "claude_api" else
                        "모델 칸을 비워두면 기본 모델을 써요. (아래 '답변 속도'는 이 방식에서는 생각 깊이만 바꿔요)"),
                  wraplength=520).pack(anchor="w", pady=(6, 0))

    @staticmethod
    def _briefing(enabled, text):
        items = [x.strip() for x in str(text or "").replace("，", ",").replace("、", ",").split(",")]
        return {"enabled": bool(enabled), "interests": ", ".join(x for x in items if x)[:200]}

    def collect(self):
        ai = self.cfg["ai"]
        for k, v in self.ai_vars.items():
            ai[k] = v.get().strip()
        ai["speed"] = self.speed_var.get()
        cid = self.cfg["pet"].get("character", "mochi")
        self.cfg["pet"]["name"] = self.name_var.get().strip() or characters.get(cid)["name"]
        self.cfg["pet"]["city"] = self.city_var.get().strip() or "서울"
        ws = self.cfg.setdefault("websync", {})
        ws["enabled"] = ws["consent"] = bool(self.ws_enabled.get())      # 체크 = 안내를 읽고 켬
        def num(s):         # 숫자만 (전각 숫자·'²' 같은 글자는 int() 가 못 읽어 오류가 남). 못 읽으면 None → 예전 값 유지
            s = str(s).strip()
            return int(s) if s.isascii() and s.isdigit() else None
        n = num(self.ws_interval.get())
        if n is not None:
            ws["interval_min"] = max(60, n)
        n = num(self.ws_limit.get())
        if n is not None:
            ws["limit"] = min(30, max(1, n))
        self.cfg["share_memory"] = bool(self.share_var.get())
        self.cfg.setdefault("local_import", {})["enabled"] = bool(self.local_var.get())
        self.cfg["briefing"] = self._briefing(self.brief_enabled.get(), self.interests_var.get())
        # 이 창에서 브리핑 설정을 건드렸는지 (펫이 저장할 때 참고: 안 건드렸으면 창이 열려 있는 동안 채팅으로 바꾼 값을 지킴)
        self.briefing_touched = self.cfg["briefing"] != self._briefing0
        app = self.cfg.setdefault("app", {})
        app["autostart"] = bool(self.autostart_var.get())
        app["desktop_icon"] = bool(self.icon_var.get())
        app["hide_on_fullscreen"] = bool(self.dnd_var.get())
        app["hide_from_capture"] = bool(self.capture_var.get())
        app["check_updates"] = bool(self.update_var.get())
        combo = self.hotkey_var.get().strip().lower().replace(" ", "")
        import hotkey
        if not combo or hotkey.parse(combo)[1]:      # 못 읽는 조합이면 예전 값을 그대로 둠
            app["hotkey"] = combo
        self.cfg["calendar"]["ical_url"] = self.ical_var.get().strip()
        self.cfg["reminders"]["days_before"] = [d for d, v in self.day_vars.items() if v.get()]
        t = self.time_var.get().strip()
        try:        # "9:30", "９：３０", "0930", "9시 30분" 모두 받음. 못 읽으면 예전 값을 그대로 둠 (조용히 09:00 으로 바꾸지 않음)
            import re
            import unicodedata
            low = unicodedata.normalize("NFKC", t).lower()
            nums = re.findall(r"\d+", low)
            if len(nums) == 1 and len(nums[0]) in (3, 4):
                nums = [nums[0][:-2], nums[0][-2:]]
            hh, mm = int(nums[0]), int(nums[1]) if len(nums) > 1 else 0
            if any(k in low for k in ("오후", "저녁", "밤", "pm", "p.m")) and hh < 12:      # "오후 3시" → 15:00
                hh += 12
            elif any(k in low for k in ("오전", "아침", "새벽", "am", "a.m")) and hh == 12:
                hh = 0
            assert 0 <= hh < 24 and 0 <= mm < 60
            self.cfg["reminders"]["day_notice_time"] = f"{hh:02d}:{mm:02d}"
        except Exception:
            pass
        raw = self.mins_var.get().replace(" ", "")
        mins = [n for n in (num(x) for x in raw.replace("，", ",").split(",")) if n]
        if mins or not raw:         # 칸을 비우면 '몇 분 전' 알림 끔. 숫자를 하나도 못 읽었으면 예전 값 유지
            self.cfg["reminders"]["minutes_before"] = sorted(set(mins), reverse=True)
        return self.cfg

    def refresh_ai_status(self):
        key = self.cfg["ai"]["provider"]
        if key not in ("claude_cli", "codex_cli") or not hasattr(self, "ai_status"):
            return
        if getattr(self, "_status_busy", None) == key:
            return                      # 앞선 확인이 아직 안 끝남 (느린 PC에서 확인 프로세스가 겹쳐 쌓이지 않게)
        self._status_busy = key
        self.ai_status.set(None, "확인 중...")
        cls = providers.CLASSES[key]
        cfg = self.collect()

        def run():
            try:
                ok, msg = cls.status(cfg)
                installed = bool(cls.cmd(cfg))
            except Exception as e:
                ok, msg, installed = False, f"확인 실패: {str(e)[:80]}", False
            self._status_busy = None
            if self.cfg["ai"]["provider"] == key:        # 그 사이 다른 방식을 골랐으면 버림
                self.q.put(("ai_status", (ok, msg, installed)))
        threading.Thread(target=run, daemon=True).start()

    def install(self, key):
        name = "claude" if key == "claude_cli" else "codex"
        if not providers.has_node():
            tool = "Claude Code" if name == "claude" else "Codex CLI"
            if not messagebox.askyesno("자동 설치",
                                       f"Node.js가 없어서 이 프로그램 전용 폴더에 Node.js를 내려받은 뒤 {tool}를 설치할게요.\n"
                                       f"디스크를 0.5~0.7GB쯤 쓰고 몇 분 걸려요. 시스템에는 아무것도 깔리지 않고 입력할 것도 없어요.\n계속할까요?",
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
        # 이미 로그인된 상태에서 다시 누른 것(계정 바꾸기)이면, 상태 확인이 '로그인됨'이라고 해도 이 로그인을 끊지 않음
        self.relogin = self.ai_ok
        self.login_proc = cls.login(self.cfg)
        self.login_box.pack(fill="x", pady=(8, 0))
        self.login_msg.config(text="브라우저를 여는 중... 로그인하고 '허용'을 누르면 자동으로 확인돼요.")
        self.btn_url.set_enabled(False)
        self.ai_status.set(None, "로그인 진행 중...")
        self.last_status_check = 0.0

    def logout(self, key):
        """지금 계정에서 로그아웃 (다른 계정으로 바꾸고 싶을 때). 창 없이 CLI 의 로그아웃 명령을 실행"""
        cls = providers.CLASSES[key]
        cmd = cls.cmd(self.cfg)
        if not cmd:
            return
        self.cancel_login()
        try:
            args = [cmd, "auth", "logout"] if key == "claude_cli" else [cmd, "logout"]
            self.logout_proc = providers.BackgroundProc(args, env=cls.env(), cwd=str(settings.WORK_DIR))
            self.ai_status.set(None, "로그아웃하는 중...")
        except Exception as e:
            self.ai_test_lbl.config(text=f"로그아웃 실패: {str(e)[:120]}", fg=C["bad"])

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
        key = cfg["ai"].get("provider")
        missing = brain is None
        try:        # 구독 로그인 방식인데 도구가 아직 안 깔렸으면 '연결 실패: claude' 같은 알 수 없는 말 대신 할 일을 알려줌
            missing = missing or (key in ("claude_cli", "codex_cli") and not providers.CLASSES[key].cmd(cfg))
        except Exception:
            pass
        if missing:
            self.ai_test_lbl.config(text="먼저 위에서 '설치'와 '로그인'(또는 키 입력)을 해주세요.", fg=C["warn"])
            return
        self.ai_test_lbl.config(text="연결 테스트 중... (보통 몇 초, 길면 1~2분)", fg=C["sub"])

        def run():
            try:
                ok, msg = brain.test()
                if not ok and msg.strip().lower() in ("claude", "codex", ""):       # 실행 파일을 못 찾았을 때의 맨 이름
                    msg = "AI 연결 도구를 찾지 못했어요. '설치'를 먼저 해주세요."
            except Exception as e:
                ok, msg = False, str(e)[:200]
            self.q.put(("ai_test", (key, ok, msg)))     # 어느 방식의 결과인지 같이 (그 사이 다른 카드를 골랐으면 버림)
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
            tk.Label(self.dev_box, font=(FONT, 8), bg=C["soft"], fg=C["text"], justify="left", wraplength=int(480 * self.S),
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
        # 버튼은 막지 않음: 브라우저 탭을 그냥 닫아버렸을 때 5분을 기다리지 않고 다시 누를 수 있게
        self.cal_status.set(None, "브라우저에서 로그인 중... (탭을 닫았으면 버튼을 다시 누르세요)")

        def run():
            try:
                gcal.load_creds(interactive=True)
                self.q.put(("cal", ("oauth", True, "연결됨")))
            except Exception as e:
                msg = str(e)
                if "Timed out" in msg or "timed out" in msg:
                    if gcal.TOKEN.exists():
                        return                          # 그 사이 다른 시도로 이미 연결됨
                    msg = "시간이 지나서 취소됐어요. 다시 눌러주세요"
                self.q.put(("cal", ("oauth", False, f"실패: {msg[:120]}")))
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
                self.q.put(("cal", ("ical", True, f"연결됨 · 2주 안의 일정 {len(evs)}개")))
            except Exception as e:
                self.q.put(("cal", ("ical", False, f"실패: {str(e)[:120]}")))
        threading.Thread(target=run, daemon=True).start()

    # ---------------------------------------------------------------- 웹 동기화
    def ws_login(self):
        if not self.ws_enabled.get():
            self.ws_status.config(text="먼저 위 안내를 읽고 체크해 주세요.", fg=C["warn"])
            return
        try:
            if websync.busy():
                self.ws_status.config(text="지금 동기화하는 중이에요. 끝난 뒤 다시 눌러주세요.", fg=C["warn"])
                return
            websync.login_window()
            self.ws_status.config(text="브라우저 창이 열렸어요. ChatGPT와 Claude에 로그인하고 창을 닫으세요.", fg=C["text"])
        except Exception as e:
            self.ws_status.config(text=str(e)[:200], fg=C["bad"])

    def ws_now(self):
        if not self.ws_enabled.get():
            self.ws_status.config(text="먼저 위 안내를 읽고 체크해 주세요.", fg=C["warn"])
            return
        fn = self.actions.get("websync")
        if fn is None:
            self.ws_status.config(text="'저장하고 시작'으로 펫을 먼저 시작한 뒤, 설정을 다시 열어서 눌러주세요.", fg=C["sub"])
            return
        if websync.login_open():
            self.ws_status.config(text="로그인 창이 아직 열려 있어요. 그 창을 닫은 뒤 다시 눌러주세요.", fg=C["warn"])
            return
        if not websync.PROFILE.exists():
            self.ws_status.config(text="먼저 '로그인 창 열기'로 로그인해 주세요.", fg=C["warn"])
            return
        self.ws_status.config(text="동기화 중... 결과는 대화창과 펫 말풍선에 표시돼요.", fg=C["text"])
        fn()

    def cal_refresh_now(self):
        fn = self.actions.get("cal_refresh")
        if fn:
            fn()
            self.cal_refresh_lbl.config(text="새로고침했어요. 몇 초 뒤 반영돼요.", fg=C["ok"])

    # ---------------------------------------------------------------- misc
    def import_memory(self):
        cfg = self.collect()
        self.import_dlg = MemoryImportDialog(self, lambda: providers.make(cfg), on_done=self.actions.get("memory_changed"))

    def _import_running(self):
        """기억 가져오기가 돌고 있는지. 그동안 설정 창을 닫으면 가져오기 창도 같이 사라져 결과(성공·실패)를 못 보게 됨"""
        d = getattr(self, "import_dlg", None)
        try:
            if d is not None and d.winfo_exists() and getattr(d, "_job", None) is not None:
                d.lift()
                d.status.config(text="가져오는 중이에요. 끝난 뒤에 설정 창을 닫아 주세요.")
                return True
        except tk.TclError:
            pass
        return False

    def open_memory(self):
        MemoryWindow(self, on_change=self.actions.get("memory_changed"))

    def export_diag(self):
        import diag
        if getattr(self, "_diag_busy", False):
            return
        try:
            fn = self.actions.get("diag_extra")
            cfg, extra = self.collect(), (fn() if fn else None)
        except Exception as e:
            messagebox.showerror("실패", f"진단 파일을 만들지 못했어요.\n{str(e)[:200]}", parent=self)
            return
        self._diag_busy = True
        self.diag_lbl.config(text="만드는 중이에요...", fg=C["sub"])

        def work():         # 데이터 폴더 크기를 재느라 (설치한 AI 도구·브라우저 프로필) 몇 초 걸릴 수 있어 화면 밖에서
            try:
                self.q.put(("diag", (True, diag.export(cfg, extra=extra))))
            except Exception as e:
                self.q.put(("diag", (False, str(e)[:200])))
        threading.Thread(target=work, daemon=True).start()

    def diag_done(self, ok, out):
        self._diag_busy = False
        if not ok:
            self.diag_lbl.config(text=f"진단 파일을 만들지 못했어요: {out}", fg=C["bad"])
            return
        self.diag_lbl.config(text=f"만들었어요: {out}", fg=C["ok"])
        try:
            import osapi
            osapi.open_folder(out.parent)       # 파일이 있는 폴더를 열어줌
        except Exception:
            pass

    def uninstall(self):
        fn = self.actions.get("uninstall")
        if fn is None:
            return
        if not messagebox.askyesno("모찌 제거", "다른 AI 앱에 등록한 '기억 도구'와 자동 실행 등록을 지우고 펫을 끌까요?", parent=self):
            return
        wipe = messagebox.askyesno("데이터도 지울까요?",
                                   "이 PC에 저장된 펫 데이터도 모두 지울까요?\n(기억, 대화 기록, 설정, AI·구글 로그인, 설치한 AI 연결 도구)\n\n"
                                   "'아니오'를 누르면 데이터는 그대로 두고 등록만 지워요. 지우면 되돌릴 수 없어요.", parent=self)
        self.cancel_login()
        self.destroy()
        fn(wipe)

    def clear_memory(self):
        """기억·대화 기록뿐 아니라 가져온 웹 대화 원문과 '어디까지 읽었는지' 기록까지 이 PC에서 지움"""
        if not messagebox.askyesno("확인", "펫이 기억하는 내용, 대화 기록, 가져온 웹 대화를 이 PC에서 모두 지울까요?\n되돌릴 수 없어요.",
                                   parent=self):
            return
        if getattr(self, "_clearing", False):
            return
        import bridge
        import local_import
        import memory
        wipe_login = websync.PROFILE.exists() and messagebox.askyesno(
            "웹 로그인", "펫 전용 브라우저에 저장된 ChatGPT·Claude 웹 로그인도 지울까요?\n(지우면 웹 대화 가져오기를 쓰려면 다시 로그인해야 해요)",
            parent=self)
        self._clearing = True
        self.clear_lbl.config(text="  지우는 중이에요...", fg=C["sub"])
        fn = self.actions.get("memory_clearing")
        if fn:
            fn()            # 펫에게 먼저 알림: 지금 돌고 있는 백그라운드 기억 뽑기의 결과가 지운 뒤에 다시 저장되지 않게

        def work():         # 동기화 중이던 브라우저를 멈추고 프로필을 지우는 데 몇 초 걸릴 수 있어 화면이 멈추지 않게 따로
            failed = []
            # 순서: 돌고 있는 웹 동기화를 먼저 멈춘 뒤에 받아둔 대화를 지움 (반대로 하면 그 사이에 들어온 대화가 남음)
            jobs = [("웹 동기화 기록", websync.reset_state), ("가져온 웹 대화", bridge.reset_store),
                    ("기억·대화 기록", lambda: memory.Memory().clear()), ("로컬 기록 읽은 위치", local_import.reset_state)]
            if wipe_login:
                jobs.append(("웹 로그인", lambda: websync.reset_state(profile=True)))
            # AI 연결 도구가 이 PC에 남긴 대화 기록 파일 (펫이 AI 세션을 먼저 닫아 파일을 놓은 뒤라 마지막에)
            jobs.append(("AI 도구의 대화 기록", lambda: getattr(providers, "clear_sessions", lambda: 0)() and None))
            for name, job in jobs:
                try:
                    if job() is False:          # reset_state 는 지우지 못하면(브라우저 창이 잡고 있음) False 를 돌려줌
                        failed.append(name)
                except Exception:
                    failed.append(name)
            self.q.put(("cleared", failed))
        threading.Thread(target=work, daemon=True).start()

    def cleared(self, failed):
        self._clearing = False
        self.clear_lbl.config(text="  기억, 대화 기록, 가져온 웹 대화까지 이 PC에서 지워요.", fg=C["sub"])
        fn = self.actions.get("memory_cleared")
        if fn:
            fn()                        # 실행 중인 펫이 들고 있는 기억·대화창·AI 세션도 비움
        if failed:
            messagebox.showwarning("일부 실패", "다음 항목은 지우지 못했어요 (사용 중일 수 있어요): " + ", ".join(failed), parent=self)
        else:
            messagebox.showinfo("완료", "지웠어요.", parent=self)

    def poll(self):
        try:
            self._poll_once()
        except tk.TclError:
            pass
        except Exception:
            import diag
            diag.log_error("setup poll")
        try:
            if self.winfo_exists():
                self.after(500, self.poll)
        except tk.TclError:
            pass

    def _poll_once(self):
        import time
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "ai_status" and hasattr(self, "ai_status") and self.ai_status.winfo_exists():
                    ok, msg, installed = val
                    if self.login_proc and not ok:
                        msg = "로그인 진행 중... " + msg
                    self.ai_status.set(ok, msg)
                    self.ai_ok = bool(ok)
                    self.btn_install.set_enabled(not installed and self.install_proc is None)
                    self.btn_login.set_enabled(installed)
                    if hasattr(self, "btn_logout") and self.btn_logout.winfo_exists():
                        self.btn_logout.set_enabled(bool(ok) and self.logout_proc is None)
                    # 계정을 바꾸려고 다시 로그인하는 중이면, 예전 계정이 '로그인됨'으로 보여도 진행 중인 로그인을 끊지 않음
                    if ok and self.login_proc and not (self.relogin and self.login_proc.alive()):
                        # 로그인 도우미가 스스로 끝나기를 잠깐(최대 8초) 기다림: 곧바로 끊으면 도우미가 띄운 브라우저 창까지 같이 닫힐 수 있음
                        self._login_ok_at = getattr(self, "_login_ok_at", None) or time.time()
                        if not self.login_proc.alive() or time.time() - self._login_ok_at > 8:
                            self._login_ok_at = None
                            self.cancel_login()
                            self.ai_test_lbl.config(text="로그인 완료! '연결 테스트'로 확인해보세요.", fg=C["ok"])
                elif kind == "ai_test":
                    key, ok, msg = val
                    if key != self.cfg["ai"].get("provider"):
                        continue        # 다른 방식으로 바꾼 뒤에 도착한 예전 결과: 엉뚱한 카드 아래에 '성공'을 띄우지 않음
                    self.ai_test_lbl.config(text=("연결 성공! 펫의 대답: " + msg) if ok else ("연결 실패: " + msg),
                                            fg=C["ok"] if ok else C["bad"])
                elif kind == "cal" and hasattr(self, "cal_status") and self.cal_status.winfo_exists():
                    mode, ok, msg = val
                    if mode != self.cfg["calendar"].get("mode"):
                        continue        # 그 사이 다른 캘린더 방식을 골랐음: 엉뚱한 칸에 '연결됨'을 띄우지 않음
                    self.cal_status.set(ok, msg)
                    if mode == "oauth" and hasattr(self, "btn_gconnect") and self.btn_gconnect.winfo_exists():
                        self.btn_gconnect.set_enabled(bool(gcal.client_file()))
                elif kind == "cleared":
                    self.cleared(val)
                elif kind == "diag":
                    self.diag_done(*val)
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
                if lp.returncode not in (0, None):      # 로그인 프로그램이 실패로 끝남: 이유를 숨기지 않음
                    self.ai_test_lbl.config(text="로그인이 끝나지 않았어요: " + (lp.tail(2) or "다시 시도해 주세요")[:200],
                                            fg=C["bad"])
                elif self.relogin or getattr(self, "_login_ok_at", None):
                    self.ai_test_lbl.config(text="로그인 완료! '연결 테스트'로 확인해보세요.", fg=C["ok"])
                self.relogin = False
                self._login_ok_at = None
                self.refresh_ai_status()
            elif now - self.last_status_check > 5:
                self.last_status_check = now
                self.refresh_ai_status()
        op = self.logout_proc
        if op is not None and not op.alive():
            self.logout_proc = None
            self.ai_ok = False
            self.ai_test_lbl.config(text="로그아웃했어요. 다른 계정을 쓰려면 '로그인'을 누르세요.", fg=C["text"])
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

    def save(self):
        if getattr(self, "_clearing", False) or self._import_running():
            return          # '기억 모두 지우기'·'가져오기'가 끝난 뒤의 마무리(결과 안내 등)를 이 창이 해야 하므로 잠깐 기다림
        if self.login_proc and self.login_proc.alive() and not messagebox.askyesno(
                "로그인 진행 중", "브라우저 로그인이 아직 끝나지 않았어요.\n지금 저장하면 그 로그인은 취소돼요. 저장할까요?", parent=self):
            return
        cfg = self.collect()
        cfg["setup_done"] = True
        try:
            settings.save(cfg)
        except Exception as e:
            messagebox.showerror("저장 실패", f"설정을 저장하지 못했어요.\n{str(e)[:200]}", parent=self)
            return
        self.cancel_login()
        self.destroy()
        self.on_done(cfg)

    def cancel(self):
        if getattr(self, "_clearing", False) or self._import_running():
            return
        self.cancel_login()
        if self.first_run:              # 첫 설정을 그냥 닫아도 펫은 시작 (창이 없어지기 전에 값을 읽어 둠)
            cfg = self.collect()
            cfg["setup_done"] = True
            try:
                settings.save(cfg)
            except Exception:
                pass
            self.destroy()
            self.on_done(cfg)
        else:
            self.destroy()
