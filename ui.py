# -*- coding: utf-8 -*-
"""공용 UI 조각: 색, 둥근 버튼, 예쁜 팝업 메뉴"""
import tkinter as tk

C = dict(
    bg="#fffaf3", card="#ffffff", line="#e8dccf", text="#4a3a30", sub="#9a8b80",
    accent="#ff8da1", accent_dark="#e9657e", soft="#fff0f3", hover="#fff4f6",
    ok="#4caf7d", bad="#e06c6c", warn="#f0a020", key="#010203",
)
FONT = "Malgun Gothic"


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
        tmp = self.create_text(0, 0, text=text, font=self.font)
        tw = self.bbox(tmp)[2] - self.bbox(tmp)[0]
        self.delete(tmp)
        self.w = width or tw + pad * 2
        self.h = int(size * 2.9)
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
            self.command()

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
        rounded(self, 1, 1, self.w - 1, self.h - 1, 12, fill=fill, outline=outline, width=1)
        self.create_text(self.w / 2, self.h / 2, text=self.text, font=self.font, fill=fg)


class PopupMenu(tk.Toplevel):
    """둥근 모서리 + 호버 강조 팝업 메뉴
    items: [("label", command)] / ("-",) 구분선 / ("#제목",) 헤더 / ("label", None) 비활성
    """

    def __init__(self, master, items, x, y, scale=1.0):
        super().__init__(master)
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.attributes("-transparentcolor", C["key"])
        self.config(bg=C["key"])
        S = self.S = scale
        self.items = items
        self.font = (FONT, 10)
        self.hfont = (FONT, 8, "bold")
        self.W = int(200 * S)
        self.pad = int(8 * S)
        self.row_h = int(32 * S)
        self.sep_h = int(9 * S)
        self.head_h = int(22 * S)
        H = self.pad * 2
        for it in items:
            H += self.sep_h if it[0] == "-" else self.head_h if it[0].startswith("#") else self.row_h
        self.H = H
        self.cv = tk.Canvas(self, width=self.W, height=self.H, bg=C["key"], highlightthickness=0)
        self.cv.pack()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        x = min(x, sw - self.W - 4)
        y = min(y, sh - self.H - 4)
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
