# -*- coding: utf-8 -*-
"""전역 단축키 (Windows): 어느 프로그램을 쓰고 있든 정해둔 조합을 누르면 콜백을 부름

- RegisterHotKey 를 전용 스레드에서 등록하고 그 스레드가 메시지를 기다림 (기다리는 동안 CPU 0)
- 키 입력을 엿보는 저수준 훅은 쓰지 않음: 등록한 조합 하나만 윈도우가 알려줌
- 다른 프로그램이 이미 쓰는 조합이면 등록에 실패하고 조용히 넘어감 (start 가 False 반환)
- Windows 가 아니면 아무 일도 하지 않음
"""
import ctypes
import sys
import threading

WIN = sys.platform == "win32"
MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8}
NOREPEAT = 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
KEYS = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B}
KEYS.update({f"f{n}": 0x6F + n for n in range(1, 13)})


def parse(combo):
    """'ctrl+alt+m' → (수식키 비트, 가상 키 코드). 못 읽으면 (0, 0). 수식키 없이 글자만 있는 조합은 받지 않음"""
    mods, vk = 0, 0
    for part in str(combo or "").lower().replace(" ", "").split("+"):
        if part in MODS:
            mods |= MODS[part]
        elif part in KEYS:
            vk = KEYS[part]
        elif len(part) == 1 and part.isascii() and part.isalnum():      # 영문·숫자만 (한글 자판 상태로 친 'ㅡ' 같은 글자는 받지 않음)
            vk = ord(part.upper())
        elif part:
            return 0, 0
    return (mods, vk) if mods and vk else (0, 0)


def label(combo):
    """화면에 보여줄 표기: 'ctrl+alt+m' → 'Ctrl+Alt+M'"""
    return "+".join(p.capitalize() if len(p) > 1 else p.upper() for p in str(combo or "").lower().replace(" ", "").split("+") if p)


class Hotkey:
    def __init__(self):
        self.tid = None
        self.combo = ""

    def start(self, combo, callback):
        """조합을 등록하고 눌릴 때마다 callback() 을 (단축키 스레드에서) 부름. 이전 등록은 해제. 반환: 등록 성공 여부"""
        self.stop()
        mods, vk = parse(combo)
        if not WIN or not vk:
            return False
        ready = threading.Event()
        ok = []

        def run():
            from ctypes import wintypes
            u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
            if not u32.RegisterHotKey(None, 1, mods | NOREPEAT, vk):
                ready.set()
                return
            self.tid = k32.GetCurrentThreadId()
            ok.append(True)
            ready.set()
            msg = wintypes.MSG()
            try:
                while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    if msg.message == WM_HOTKEY:
                        try:
                            callback()
                        except Exception:
                            pass
            finally:
                u32.UnregisterHotKey(None, 1)
        threading.Thread(target=run, daemon=True).start()
        ready.wait(2)
        self.combo = combo if ok else ""
        return bool(ok)

    def stop(self):
        tid, self.tid, self.combo = self.tid, None, ""
        if WIN and tid:
            try:
                ctypes.windll.user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            except Exception:
                pass
