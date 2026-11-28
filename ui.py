# -*- coding: utf-8 -*-
"""공용 UI 조각: 색, 둥근 버튼, 예쁜 팝업 메뉴"""
import sys
import tkinter as tk

C = dict(
    bg="#fffaf3", card="#ffffff", line="#e8dccf", text="#4a3a30", sub="#9a8b80",
    accent="#ff8da1", accent_dark="#e9657e", soft="#fff0f3", hover="#fff4f6",
    ok="#4caf7d", bad="#e06c6c", warn="#f0a020", key="#010203",
)
FONT = "Malgun Gothic" if sys.platform == "win32" else "Apple SD Gothic Neo" if sys.platform == "darwin" else "sans-serif"


def transparent(win):
    """창 배경을 투명하게 만들고, 그 위 캔버스에 쓸 배경색을 돌려줌 (둥근 모서리 바깥이 비쳐 보이게)"""
    if sys.platform == "darwin":
        try:
            win.attributes("-transparent", True)
            win.config(bg="systemTransparent")
            return "systemTransparent"
        except Exception:
            return C["card"]
    try:
        win.attributes("-transparentcolor", C["key"])
    except Exception:
        pass
    win.config(bg=C["key"])
    return C["key"]


def scale(widget):
    """화면 배율 (100% = 1.0). 픽셀로 잡는 크기에 곱해서 글자 크기와 맞춤"""
    try:
        return max(1.0, widget.winfo_fpixels("1i") / 96.0)
    except Exception:
        return 1.0


# ---- Windows IME(한글 조합) 도우미. Tk 는 조합 중인 글자를 입력칸에 넣지 않고(확정된 뒤에야 넣음) 조합을 스스로 끝내지도 않음.
# imm32 는 여기서 한 번만 선언함: HIMC·HWND 는 포인터 크기라 타입을 꼭 지정 (기본 int 로 두면 64비트에서 잘림).
# 쓸 수 없는 환경(다른 OS 등)에서는 아래 함수들이 전부 '아무 일도 안 함'.
_imm = None
if sys.platform == "win32":
    try:
        import ctypes
        from ctypes import wintypes
        _imm = ctypes.WinDLL("imm32")
        _imm.ImmGetContext.argtypes = [wintypes.HWND]
        _imm.ImmGetContext.restype = wintypes.HANDLE
        _imm.ImmReleaseContext.argtypes = [wintypes.HWND, wintypes.HANDLE]
        _imm.ImmReleaseContext.restype = wintypes.BOOL
        _imm.ImmGetCompositionStringW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        _imm.ImmGetCompositionStringW.restype = wintypes.LONG      # 바이트 수, 실패하면 음수
        _imm.ImmNotifyIME.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
        _imm.ImmNotifyIME.restype = wintypes.BOOL
    except Exception:
        _imm = None


def ime_text(widget):
    """IME 가 지금 조합 중인(아직 확정 안 된) 글자. 없거나 알 수 없으면 ""  (입력 컨텍스트는 스레드에 하나라 어느 위젯으로 물어도 같음)"""
    if _imm is None:
        return ""
    try:
        hwnd = widget.winfo_id()
        himc = _imm.ImmGetContext(hwnd)
        if not himc:
            return ""
        try:
            n = _imm.ImmGetCompositionStringW(himc, 0x0008, None, 0)           # GCS_COMPSTR
            if n <= 0:
                return ""
            buf = ctypes.create_string_buffer(n + 2)
            n = _imm.ImmGetCompositionStringW(himc, 0x0008, buf, n)
            return buf.raw[:n].decode("utf-16-le", "ignore") if n > 0 else ""
        finally:
            _imm.ImmReleaseContext(hwnd, himc)
    except Exception:
        return ""


def ime_end(widget, cancel=False):
    """조합 중이면 끝내라고 IME 에 알림: 확정(기본. 확정된 글자는 '곧' 키 이벤트로 입력칸에 들어옴) 또는 버림(cancel).
    반환: 조합 중이었는지"""
    if not ime_text(widget):
        return False
    try:
        hwnd = widget.winfo_id()
        himc = _imm.ImmGetContext(hwnd)
        if himc:
            try:
                _imm.ImmNotifyIME(himc, 0x0015, 0x0004 if cancel else 0x0001, 0)   # NI_COMPOSITIONSTR, CPS_CANCEL/CPS_COMPLETE
            finally:
                _imm.ImmReleaseContext(hwnd, himc)
    except Exception:
        pass
    return True


def ime_guard(root):
    """입력칸(Entry/Text)이 포커스를 잃을 때 아직 조합 중이던 글자를 그 칸에 넣어 주고 IME 쪽 조합은 버림.
    (Tk 는 같은 창 안에서 포커스가 옮겨가도 조합을 끝내지 않아서, 이름 칸에 '모찌'를 치고 지역 칸을 누르면 '찌'가 지역 칸에 들어감)"""
    if _imm is None:
        return

    def flush(e):
        try:
            comp = ime_text(e.widget)
            if comp:
                e.widget.insert("insert", comp)
                ime_end(e.widget, cancel=True)
        except Exception:
            pass
    for cls in ("Entry", "Text"):
        root.bind_class(cls, "<FocusOut>", flush, add="+")


def rounded(cv, x0, y0, x1, y1, r, **kw):
    r = min(r, (x1 - x0) / 2, (y1 - y0) / 2)
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
           x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


class Button(tk.Canvas):
    """둥근 버튼"""

    def __init__(self, master, text, command=None, kind="primary", width=None, pad=16, size=11):
        self.kind, self.command, self.text = kind, command, text
        super().__init__(master, highlightthickness=0, bd=0, bg=master["bg"], cursor="hand2")
        self.font = (FONT, size, "bold" if kind == "primary" else "normal")
        # 글자는 화면 배율(125~200%)을 따라 커지므로 버튼 크기도 같은 배율로 (안 그러면 글자가 버튼 밖으로 나감)
        S = self.S = scale(self)
        tmp = self.create_text(0, 0, text=text, font=self.font)
        tw = self.bbox(tmp)[2] - self.bbox(tmp)[0]
        self.delete(tmp)
        self.w = int(width * S) if width else int(tw + pad * 2 * S)
        self.h = int(size * 2.9 * S)
        self.config(width=self.w, height=self.h)
        self.hover = False
        self.enabled = True
        self.bind("<Enter>", lambda e: self._set(True))
        self.bind("<Leave>", lambda e: self._set(False))
        self.bind("<Button-1>", self._click)
        self.draw()

    def _set(self, h):
        self.hover = h
        self.draw()

    def _click(self, e):
        if self.enabled and self.command:
            if ime_end(self):
                # 한글 조합 중에 마우스로 누름: IME 는 클릭을 모르므로 마지막 글자가 아직 입력칸에 없음
                # ('안녕하세요'를 치고 보내기를 누르면 '안녕하세'만 가던 문제). 방금 확정시켰으니, 그 글자가 입력칸에 들어온 뒤에 실행
                self.after(40, self._run)
            else:
                self.command()

    def _run(self):
        try:
            if self.winfo_exists() and self.enabled and self.command:
                self.command()
        except tk.TclError:
            pass

    def set_enabled(self, on):
        self.enabled = on
        self.config(cursor="hand2" if on else "arrow")
        self.draw()

    def set_text(self, text):
        self.text = text
        self.draw()

    def draw(self):
        self.delete("all")
        if self.kind == "primary":
            fill = C["accent_dark"] if self.hover else C["accent"]
            fg, outline = "white", ""
        elif self.kind == "danger":
            fill = "#fbe3e3" if self.hover else "#fdf0f0"
            fg, outline = C["bad"], "#f3c9c9"
        else:
            fill = C["hover"] if self.hover else "white"
            fg, outline = C["text"], C["line"]
        if not self.enabled:
            fill, fg = "#eeeae5", "#b5aca4"
            outline = ""
        rounded(self, 1, 1, self.w - 1, self.h - 1, 12 * self.S, fill=fill, outline=outline, width=1)
        self.create_text(self.w / 2, self.h / 2, text=self.text, font=self.font, fill=fg)


def PopupMenu(master, items, x, y, scale=1.0):
    """팝업 메뉴 띄우기.  items: [("label", command)] / ("-",) 구분선 / ("#제목",) 헤더 / ("label", None) 비활성
    Windows 는 둥근 모서리 메뉴, macOS 는 시스템 메뉴 (테두리 없는 창은 macOS 에서 포커스를 받지 못해 바깥을 눌러도 안 닫힐 수 있음)"""
    if sys.platform == "darwin":
        return _native_menu(master, items, x, y)
    return CanvasMenu(master, items, x, y, scale)


def _native_menu(master, items, x, y):
    # 메뉴 하나를 만들어 두고 내용만 갈아 끼움 (누를 때마다 새로 만들면 쌓임). 고른 뒤에야 tk_popup 이 돌아오므로
    # '떠 있는 메뉴'로 돌려줄 것이 없음 → None (돌려주면 펫이 메뉴가 계속 떠 있는 줄 알고 창을 앞으로 올리지 않게 됨)
    m = getattr(master, "_popup_menu", None)
    if m is None:
        m = master._popup_menu = tk.Menu(master, tearoff=0)
    m.delete(0, "end")
    for it in items:
        if it[0] == "-":
            m.add_separator()
        elif it[0].startswith("#"):
            m.add_command(label=it[0][1:], state="disabled")
        elif len(it) > 1 and it[1]:
            m.add_command(label=it[0], command=it[1])
        else:
            m.add_command(label=it[0], state="disabled")
    try:
        m.tk_popup(int(x), int(y))
    finally:
        m.grab_release()
    return None


class CanvasMenu(tk.Toplevel):
    """둥근 모서리 + 호버 강조 팝업 메뉴"""

    def __init__(self, master, items, x, y, scale=1.0):
        super().__init__(master)
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        bg = transparent(self)
        S = self.S = scale
        self.items = items
        self.font = (FONT, 10)
        self.hfont = (FONT, 8, "bold")
        # 폭은 가장 긴 항목에 맞춤 (글자가 잘리지 않게), 200~420 사이
        need = 0
        try:
            import tkinter.font as tkfont
            f, hf = tkfont.Font(font=self.font), tkfont.Font(font=self.hfont)
            for it in items:
                if it[0] == "-":
                    continue
                need = max(need, hf.measure(it[0][1:]) + 34 * S if it[0].startswith("#") else f.measure(it[0]) + 48 * S)
        except Exception:
            pass
        self.W = int(min(max(200 * S, need), 420 * S))
        self.pad = int(8 * S)
        self.row_h = int(32 * S)
        self.sep_h = int(9 * S)
        self.head_h = int(22 * S)
        H = self.pad * 2
        for it in items:
            H += self.sep_h if it[0] == "-" else self.head_h if it[0].startswith("#") else self.row_h
        self.H = H
        self.cv = tk.Canvas(self, width=self.W, height=self.H, bg=bg, highlightthickness=0)
        self.cv.pack()
        # 화면 밖으로 나가지 않게: 주 모니터가 아니라 모니터 전체(가상 화면) 기준 (다른 모니터의 창에서 연 메뉴가 주 모니터로 튀지 않게)
        left, top, right, bottom = 0, 0, self.winfo_screenwidth(), self.winfo_screenheight()
        if sys.platform == "win32":
            try:
                import ctypes
                g = ctypes.windll.user32.GetSystemMetrics
                left, top = g(76), g(77)                        # SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN
                right, bottom = left + g(78), top + g(79)       # SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN
            except Exception:
                pass
        x = max(left, min(x, right - self.W - 4))
        y = max(top, min(y, bottom - self.H - 4))
        self.geometry(f"{self.W}x{self.H}+{x}+{y}")
        self.hot = None
        self.draw()
        self.cv.bind("<Motion>", self.on_move)
        self.cv.bind("<Leave>", lambda e: self.set_hot(None))
        self.cv.bind("<Button-1>", self.on_click)
        self.bind("<Escape>", lambda e: self.close())
        self.bind("<FocusOut>", lambda e: self.after(80, self._focus_check))
        self.after(10, self.focus_force)
        self.grab_set()
        self.bind("<Button-1>", self._outside, add="+")

    def _focus_check(self):
        try:
            if self.focus_get() is None:
                self.close()
        except Exception:
            self.close()

    def _outside(self, e):
        if not (0 <= e.x < self.W and 0 <= e.y < self.H):
            self.close()

    def rows(self):
        y = self.pad
        for i, it in enumerate(self.items):
            kind = "sep" if it[0] == "-" else "head" if it[0].startswith("#") else "item"
            h = {"sep": self.sep_h, "head": self.head_h, "item": self.row_h}[kind]
            yield i, it, kind, y, y + h
            y += h

    def draw(self):
        cv, S = self.cv, self.S
        cv.delete("all")
        rounded(cv, 2, 2, self.W - 2, self.H - 2, 14 * S, fill="white", outline=C["line"], width=1)
        for i, it, kind, y0, y1 in self.rows():
            if kind == "sep":
                cv.create_line(14 * S, (y0 + y1) / 2, self.W - 14 * S, (y0 + y1) / 2,
                               fill=C["line"])
            elif kind == "head":
                cv.create_text(16 * S, (y0 + y1) / 2 + 2, text=it[0][1:], anchor="w",
                               font=self.hfont, fill=C["sub"])
            else:
                enabled = len(it) > 1 and it[1] is not None
                if i == self.hot and enabled:
                    rounded(cv, 8 * S, y0 + 1, self.W - 8 * S, y1 - 1, 9 * S,
                            fill=C["soft"], outline="")
                color = C["text"] if enabled else "#c4bbb3"
                dot = it[2] if len(it) > 2 else C["accent"]
                if enabled:
                    cv.create_oval(16 * S, (y0 + y1) / 2 - 3 * S, 22 * S, (y0 + y1) / 2 + 3 * S,
                                   fill=dot, outline="")
                cv.create_text(30 * S, (y0 + y1) / 2, text=it[0], anchor="w",
                               font=self.font, fill=color)

    def hit(self, x, y):
        for i, it, kind, y0, y1 in self.rows():
            if kind == "item" and y0 <= y < y1:
                return i
        return None

    def set_hot(self, i):
        if i != self.hot:
            self.hot = i
            self.draw()

    def on_move(self, e):
        self.set_hot(self.hit(e.x, e.y))

    def on_click(self, e):
        i = self.hit(e.x, e.y)
        if i is None:
            return
        it = self.items[i]
        if len(it) > 1 and it[1]:
            self.close()
            it[1]()

    def close(self):
        try:
            self.grab_release()
            self.destroy()
        except Exception:
            pass
