# -*- coding: utf-8 -*-
"""운영체제마다 다른 부분을 한곳에 모음 (Windows / macOS)

  창: 투명 배경, 화면 캡처에서 제외 · 화면: 작업 영역 · 입력: 마우스 버튼, 타이핑 여부, 입력 커서 위치
  기타: 알림 소리, 하나만 실행 + '이미 켜져 있으면 나오라고 신호', 폴더 열기, 글꼴, 오른쪽 클릭 이벤트 이름

추가 패키지 없이 ctypes 와 Tk 기능만 씀. 지원하지 않는 OS 에서는 전부 '아무 일도 안 하는 안전한 값'을 돌려줌.
"""
import ctypes
import os
import subprocess
import sys

WIN = sys.platform == "win32"
MAC = sys.platform == "darwin"
FONT = "Malgun Gothic" if WIN else "Apple SD Gothic Neo" if MAC else "sans-serif"
KEY = "#010203"                 # Windows: 이 색으로 칠한 곳이 투명해지고 클릭이 통과함
# 오른쪽 클릭. macOS 는 Tk 버전에 따라 오른쪽 버튼 번호가 다름 (8.6 은 2번, 9.0 부터는 다른 OS 처럼 3번) → 둘 다 받음
MENU_EVENTS = ("<Button-2>", "<Button-3>", "<Control-Button-1>") if MAC else ("<Button-3>",)


def wheel_units(event):
    """마우스 휠 이벤트 → 스크롤할 칸 수 (아래로 굴리면 양수).
    Windows 와 Tk 9 는 한 칸에 ±120, macOS 의 Tk 8.6 은 ±1 단위로 옴 → 값의 크기를 보고 판단"""
    try:
        d = int(event.delta)
    except (TypeError, ValueError):
        return 0
    if abs(d) >= 120:
        return -int(d / 120)
    return -d


def touchpad_dy(event):
    """Tk 9 의 <TouchpadScroll> 이벤트(트랙패드 두 손가락 쓸기)에서 세로 이동량(픽셀, 아래로 쓸면 음수)을 꺼냄.
    두 방향의 값이 한 숫자에 16비트씩 묶여 옴"""
    try:
        d = int(event.delta) & 0xFFFF
    except (TypeError, ValueError):
        return 0
    return d - 0x10000 if d >= 0x8000 else d


# ====================================================================== 하나만 실행 + 소환 신호
def _ver(s):
    out = []
    for part in str(s or "").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out)


class Instance:
    """프로그램이 하나만 실행되게 함.
    - 같은 프로그램을 한 번 더 실행하면: 먼저 켜진 쪽에 '나와 봐' 신호(signal)만 보내고 끝남
    - 새 버전(또는 다른 위치의 파일)을 실행하면: 먼저 켜진 쪽을 끄고 이어받음(replace_old) → 새 exe 를 받아 실행하는 것만으로 업데이트됨
    먼저 켜진 쪽은 주기적으로 summoned() / quit_requested() 를 확인.

    '내가 펫이다'는 운영체제가 한 번에 하나에게만 주는 것으로 정함 (Windows: 이름 있는 뮤텍스의 소유권 / 그 밖: 파일 잠금).
    실행 파일을 연달아 두 번 눌러도, 예전 펫을 이어받으려는 것이 둘이어도, 끝에 남는 펫은 하나뿐.

    Windows 의 예전 버전(1.0.0 이전에 만든 exe)은 그 소유권을 모르고 이름 있는 뮤텍스(name) 하나만 들고 있음.
    그런 펫이 켜져 있으면 비켜 달라고 하고 기다렸다가 이어받고, 끝내 안 비키면(아주 초기 버전은 요청을 못 알아들음)
    둘이 같이 뜨지 않게 이쪽이 물러남 → stuck = True (부른 쪽이 '예전 펫을 끄고 다시 실행해 달라'고 안내)"""

    def __init__(self, name, legacy_wait=6):
        self.already = self.stuck = False
        self._evt = self._quit = self._lock = self._owner = self._mutex = None
        self._seen = {}
        self._name, self._legacy_wait = name, legacy_wait
        try:
            import settings
            self._dir = settings.DATA_DIR
            if WIN:
                k32 = self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                for fn in (k32.CreateMutexW, k32.CreateEventW, k32.OpenMutexW):
                    fn.restype = ctypes.c_void_p
                k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
                k32.OpenMutexW.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_wchar_p]
                k32.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p]
                for fn in (k32.SetEvent, k32.ResetEvent, k32.CloseHandle, k32.ReleaseMutex):
                    fn.argtypes = [ctypes.c_void_p]
                k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
                k32.WaitForSingleObject.restype = ctypes.c_ulong
                self._evt = k32.CreateEventW(None, False, False, name + "Summon")
                self._quit = k32.CreateEventW(None, False, False, name + "Quit")
                self._owner = k32.CreateMutexW(None, False, name + "Owner")
                self.already = not self._take(0)
                if not self.already:
                    self._settle()
            else:
                import fcntl
                self._lock = open(self._dir / "instance.lock", "w")
                try:
                    fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    self.already = True
                for flag in ("summon", "quit"):
                    self._seen[flag] = self._mtime(flag)
        except Exception:
            pass                        # 확인을 못 하면 그냥 실행 (두 개가 뜨는 편이 아예 안 뜨는 것보다 나음)

    def _take(self, ms):
        """'내가 펫이다' 표시를 잡아 봄 (ms 동안 기다림). 잡은 프로세스가 끝나면 운영체제가 저절로 풀어줌"""
        if WIN:
            if not self._owner:
                return True
            return self._k32.WaitForSingleObject(self._owner, int(ms)) in (0, 0x80)     # 잡음 / 주인이 풀지 않고 끝나서 넘겨받음
        import fcntl
        import time
        end = time.time() + ms / 1000.0
        while True:
            try:
                fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except OSError:
                if time.time() >= end:
                    return False
                time.sleep(0.2)

    def _legacy_alive(self):
        """(Windows) 예전 방식의 표시(name 뮤텍스)를 누가 들고 있는지. 새 방식에서는 '펫이 된 쪽'만 그 표시를 만들므로,
        내가 펫 자리를 잡았는데도 이 표시가 있으면 = 그 자리를 모르는 예전 버전의 펫이 켜져 있다는 뜻. (열어만 보고 바로 닫음)"""
        h = self._k32.OpenMutexW(0x00100000, False, self._name)                 # SYNCHRONIZE
        if h:
            self._k32.CloseHandle(h)
        return bool(h)

    def _settle(self):
        """(Windows, 방금 펫 자리를 잡은 쪽) 예전 버전의 펫이 켜져 있으면 비켜 달라고 하고 기다림. 비켰거나 원래 없으면 내 표시를 세움.
        끝내 안 비키면 자리를 내려놓고 물러남 (already = stuck = True)"""
        import time
        if self._legacy_alive():
            self._k32.SetEvent(self._quit)
            end = time.time() + self._legacy_wait
            while time.time() < end and self._legacy_alive():
                time.sleep(0.25)
            self._k32.ResetEvent(self._quit)            # 못 알아듣는 버전이었으면 요청이 남아 있음 → 지움 (나중에 다른 펫이 보고 꺼지지 않게)
            if self._legacy_alive():
                self.release()
                self.already = self.stuck = True
                return
        self._mutex = self._k32.CreateMutexW(None, False, self._name)           # 예전 버전의 exe 가 '이미 켜져 있음'을 알아보는 표시

    def release(self):
        """'내가 펫이다' 표시를 내려놓음. 프로세스가 끝나면 저절로 풀리므로 평소엔 부를 일이 없음 (물러날 때와 시험용. 잡은 스레드에서 불러야 함)"""
        try:
            if WIN:
                if self._mutex:
                    self._k32.CloseHandle(self._mutex)
                    self._mutex = None
                if self._owner:
                    self._k32.ReleaseMutex(self._owner)
            elif self._lock is not None:
                import fcntl
                fcntl.flock(self._lock, fcntl.LOCK_UN)
        except Exception:
            pass

    # ---- 신호 (Windows: 이름 있는 이벤트 / 그 밖: 파일의 수정 시각)
    def _mtime(self, flag):
        try:
            return (self._dir / f"{flag}.flag").stat().st_mtime
        except OSError:
            return 0.0

    def _send(self, flag):
        try:
            if WIN:
                h = self._evt if flag == "summon" else self._quit
                if h:
                    self._k32.SetEvent(h)
            else:       # 누가 보냈는지(pid)를 적어 둠: 보낸 쪽이 포기하고 끝났으면 받는 쪽이 그 요청을 무시할 수 있게
                (self._dir / f"{flag}.flag").write_text(str(os.getpid()), encoding="utf-8")
        except Exception:
            pass

    def _got(self, flag):
        try:
            if WIN:
                h = self._evt if flag == "summon" else self._quit
                return bool(h) and self._k32.WaitForSingleObject(h, 0) == 0
            m = self._mtime(flag)
            if m != self._seen.get(flag):
                self._seen[flag] = m
                if flag == "quit":      # '비켜 달라'는 요청은 보낸 프로세스가 아직 기다리고 있을 때만 따름
                    try:
                        os.kill(int((self._dir / "quit.flag").read_text(encoding="utf-8").strip() or 0), 0)
                    except (OSError, ValueError):
                        return False
                return True
        except Exception:
            pass
        return False

    def signal(self):
        """먼저 켜진 쪽에게 '나와 봐'"""
        self._send("summon")

    def summoned(self):
        return self._got("summon")

    def quit_requested(self):
        """새 버전이 '자리를 비켜 달라'고 했으면 True"""
        return self._got("quit")

    # ---- 누가 켜져 있는지
    def _running(self):
        try:
            import json
            info = json.loads((self._dir / "running.json").read_text(encoding="utf-8"))
            return info if isinstance(info, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _same_file(info):
        return os.path.normcase(os.path.abspath(str(info.get("exe") or ""))) == os.path.normcase(os.path.abspath(sys.executable))

    def announce(self, version):
        """(펫이 된 쪽) 내가 어떤 파일·버전인지 적어둠. 펫이 되자마자 부를 것: 뒤따라 실행된 것이 '누가 켜져 있는지' 바로 알 수 있게"""
        try:
            import json
            tmp = self._dir / "running.json.tmp"
            tmp.write_text(json.dumps({"exe": sys.executable, "version": str(version), "pid": os.getpid()}), encoding="utf-8")
            os.replace(tmp, self._dir / "running.json")
        except Exception:
            pass

    def replace_old(self, version, timeout=15):
        """(나중에 켜진 쪽) 켜져 있는 것이 다른 파일이거나 더 낮은 버전이면 끄고 이어받음. 반환: 이어받았는지(= 이제 내가 펫인지).
        같은 파일·같은 버전이거나, 켜져 있는 쪽이 더 높은 버전이거나, 누군지 알 수 없으면 False (→ 신호만 보내고 끝내면 됨)"""
        try:
            import time
            if self.stuck:
                return False
            info = self._running()
            if not info or _ver(info.get("version")) > _ver(version) \
                    or (self._same_file(info) and str(info.get("version")) == str(version)):
                return False
            self._send("quit")
            end = time.time() + timeout
            won = False
            while time.time() < end and not won:
                won = self._take(500)
                if not won:
                    now = self._running()       # 그 사이 나와 같은 것(연달아 두 번 실행한 다른 쪽)이 먼저 이어받았으면 물러남
                    if now and self._same_file(now) and str(now.get("version")) == str(version):
                        break
            # 예전 펫이 '비켜 달라'를 읽기 전에 꺼졌거나, 끝내 못 이어받았으면 요청이 남아 있음 → 지움
            # (남겨 두면 이어받은 나, 또는 계속 켜져 있어야 할 예전 펫이 나중에 그걸 보고 꺼져 버림)
            if WIN:
                if self._quit:
                    self._k32.ResetEvent(self._quit)
            elif won:
                self._seen["quit"] = self._mtime("quit")
            if won:
                self.already = False
                if WIN:
                    self._settle()              # 내 표시를 세움 (드물게 예전 버전의 펫도 같이 켜져 있었으면 그것도 정리)
            return won and not self.already
        except Exception:
            return False


# ====================================================================== 창
def set_dpi_aware():
    """Windows: 배율 125~200% 화면에서 흐릿하게 늘어나지 않도록 실제 픽셀로 그리겠다고 알림 (Tk 를 만들기 전에)"""
    if WIN:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


def set_app_icon(root):
    """대화창·설정창의 제목 표시줄과 작업 표시줄에 모찌 아이콘을 씀 (파일이 없으면 Tk 기본 아이콘 그대로).
    macOS 는 앱 묶음(.app)의 아이콘이 Dock 에 쓰이므로 따로 하지 않음"""
    if not WIN:
        return
    try:
        import settings
        ico = settings.resource("assets/mochi.ico")
        if ico.exists():
            root.iconbitmap(default=str(ico))
    except Exception:
        pass


def setup_pet_window(root):
    """테두리 없는 항상-위 투명 창으로 만들고, 캔버스 배경에 쓸 '투명' 색 이름을 돌려줌"""
    if MAC:
        # 자동 빌드 화면 사진에서 확인: Tk 9(맥)에서는 overrideredirect 만으로는 제목 표시줄(신호등 버튼)이 남아 있었음
        # → 창 종류 자체를 '테두리 없음(plain)'으로 바꿈. 이미 떠 있는 창이면 내렸다 다시 올려야 바뀐 모양이 적용됨
        try:
            root.tk.call("::tk::unsupported::MacWindowStyle", "style", root._w, "plain", "none")
        except Exception:
            pass
        mapped = bool(root.winfo_viewable())
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    if MAC:
        try:
            root.attributes("-transparent", True)
            root.config(bg="systemTransparent")
            if mapped:
                root.withdraw()
                root.deiconify()
            return "systemTransparent"
        except Exception:
            return root.cget("bg")
    try:
        root.attributes("-transparentcolor", KEY)
    except Exception:
        pass
    root.config(bg=KEY)
    return KEY


def exclude_from_capture(widget, on):
    """화면 공유·녹화·캡처에서 이 창을 빼거나(on) 다시 보이게 함. Windows 10 2004 이상. 그 밖에는 False"""
    if not WIN:
        return False
    try:
        u32 = ctypes.windll.user32
        u32.GetAncestor.restype = ctypes.c_void_p
        u32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        u32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        hwnd = u32.GetAncestor(widget.winfo_id(), 2)                # 2 = GA_ROOT (최상위 창)
        return bool(u32.SetWindowDisplayAffinity(hwnd, 0x11 if on else 0))      # 0x11 = WDA_EXCLUDEFROMCAPTURE
    except Exception:
        return False


# ====================================================================== 화면
if WIN:
    class _RECT(ctypes.Structure):
        _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long), ("r", ctypes.c_long), ("b", ctypes.c_long)]

    class _POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class _GUITHREADINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_ulong), ("flags", ctypes.c_ulong),
                    ("hwndActive", ctypes.c_void_p), ("hwndFocus", ctypes.c_void_p),
                    ("hwndCapture", ctypes.c_void_p), ("hwndMenuOwner", ctypes.c_void_p),
                    ("hwndMoveSize", ctypes.c_void_p), ("hwndCaret", ctypes.c_void_p),
                    ("rcCaret", _RECT)]

    class _LASTINPUT(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_ulong)]

    _u32 = ctypes.windll.user32
    _last_tick = [None]             # 마지막으로 본 '시스템의 마지막 입력 시각' (타이핑 감지용)
    _clicked = [False]              # 마지막 타이핑 확인 이후 마우스 버튼이 눌린 적이 있는지

_mac_dock = None
_cg = None


def _coregraphics():
    global _cg
    if _cg is None:
        _cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        _cg.CGEventSourceButtonState.restype = ctypes.c_bool
        _cg.CGEventSourceButtonState.argtypes = [ctypes.c_int32, ctypes.c_uint32]
        _cg.CGEventSourceSecondsSinceLastEventType.restype = ctypes.c_double
        _cg.CGEventSourceSecondsSinceLastEventType.argtypes = [ctypes.c_int32, ctypes.c_uint32]
    return _cg


def _mac_dock_margins():
    """Dock 이 차지하는 가장자리 (왼쪽, 아래, 오른쪽) 픽셀. 자동 숨김이면 0. 시스템 설정값에서 어림함"""
    global _mac_dock
    if _mac_dock is None:
        def read(key, default):
            try:
                r = subprocess.run(["defaults", "read", "com.apple.dock", key], capture_output=True, text=True, timeout=3)
                return r.stdout.strip() or default
            except Exception:
                return default
        size = 0
        if read("autohide", "0") not in ("1", "true", "YES"):
            try:
                size = int(float(read("tilesize", "48"))) + 22
            except ValueError:
                size = 70
        side = read("orientation", "bottom")
        _mac_dock = (size if side == "left" else 0, size if side == "bottom" else 0, size if side == "right" else 0)
    return _mac_dock


def work_area(root=None):
    """창을 놓을 수 있는 영역 (왼쪽, 위, 오른쪽, 아래): 작업 표시줄 / 메뉴 막대·Dock 을 뺀 곳"""
    if WIN:
        r = _RECT()
        _u32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)         # SPI_GETWORKAREA
        return r.l, r.t, r.r, r.b
    w = root.winfo_screenwidth() if root is not None else 1440
    h = root.winfo_screenheight() if root is not None else 900
    if MAC:
        left, bottom, right = _mac_dock_margins()
        return left, 25, w - right, h - bottom                          # 25 = 메뉴 막대
    return 0, 0, w, h


if WIN:
    class _MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint32), ("rcMonitor", _RECT), ("rcWork", _RECT), ("dwFlags", ctypes.c_uint32)]


def work_area_at(x, y, root=None):
    """(x, y) 가 있는 모니터에서 창을 놓을 수 있는 영역 (작업 표시줄 제외). 모니터가 여러 대여도 그 모니터 기준"""
    if WIN:
        try:
            _u32.MonitorFromPoint.restype = ctypes.c_void_p
            _u32.MonitorFromPoint.argtypes = (_POINT, ctypes.c_uint32)
            _u32.GetMonitorInfoW.argtypes = (ctypes.c_void_p, ctypes.POINTER(_MONITORINFO))
            mon = _u32.MonitorFromPoint(_POINT(int(x), int(y)), 2)          # MONITOR_DEFAULTTONEAREST
            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(mi)
            if mon and _u32.GetMonitorInfoW(mon, ctypes.byref(mi)):
                r = mi.rcWork
                return r.l, r.t, r.r, r.b
        except Exception:
            pass
    return work_area(root)


# ====================================================================== 입력
def caret_pos():
    """포커스된 앱의 입력 커서(캐럿) 화면 좌표. 못 얻으면 None (브라우저·전자앱·macOS 는 보통 None)"""
    if not WIN:
        return None
    try:
        hwnd = _u32.GetForegroundWindow()
        if not hwnd:
            return None
        tid = _u32.GetWindowThreadProcessId(hwnd, None)
        gti = _GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(gti)
        if not _u32.GetGUIThreadInfo(tid, ctypes.byref(gti)) or not gti.hwndCaret:
            return None
        pt = _POINT(gti.rcCaret.l, gti.rcCaret.t)
        _u32.ClientToScreen(gti.hwndCaret, ctypes.byref(pt))
        return pt.x, pt.y
    except Exception:
        return None


def typing_now(pointer_moved=False):
    """방금(마지막 확인 이후) 키보드 입력이 있었는지.
    Windows: 키 상태는 전혀 읽지 않음. '시스템의 마지막 입력 시각이 바뀌었는데, 마우스는 움직이지도 눌리지도 않았다'로 판단
    (키를 하나하나 살피는 방식은 다른 프로그램의 키 감지를 방해하고, 백신이 키 입력을 엿보는 프로그램으로 오해하기 쉬움)"""
    try:
        if WIN:
            li = _LASTINPUT()
            li.cbSize = ctypes.sizeof(li)
            if not _u32.GetLastInputInfo(ctypes.byref(li)):
                return False
            changed, first = li.dwTime != _last_tick[0], _last_tick[0] is None
            _last_tick[0] = li.dwTime
            # 마우스 버튼이 지금 눌려 있거나 그 사이 눌렸으면 타이핑이 아님 (mouse_down() 이 먼저 읽어간 눌림도 _clicked 에 남아 있음)
            bits = any(_u32.GetAsyncKeyState(b) & 0x8001 for b in (0x01, 0x02, 0x04))
            clicked, _clicked[0] = bits or _clicked[0], False
            return changed and not first and not pointer_moved and not clicked
        if MAC:
            return _coregraphics().CGEventSourceSecondsSinceLastEventType(0, 10) < 0.5     # 10 = 키 누름
    except Exception:
        pass
    return False


def mouse_down():
    """마우스 버튼(왼쪽이나 오른쪽)이 지금 눌려 있는지"""
    try:
        if WIN:
            bits = _u32.GetAsyncKeyState(0x01) | _u32.GetAsyncKeyState(0x02)
            if bits & 0x8001:
                _clicked[0] = True      # '그 사이 눌렸음' 표시는 한 번 읽으면 지워지므로, 타이핑 판단(typing_now)을 위해 적어둠
            return bool(bits & 0x8000)
        if MAC:
            cg = _coregraphics()
            return bool(cg.CGEventSourceButtonState(0, 0)) or bool(cg.CGEventSourceButtonState(0, 1))
    except Exception:
        pass
    return False


# ====================================================================== 기타
def beep(root=None):
    """알림 소리 한 번"""
    try:
        if WIN:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        elif root is not None:
            root.bell()
    except Exception:
        pass


def open_folder(path):
    """탐색기 / Finder 로 폴더 열기"""
    try:
        if WIN:
            os.startfile(str(path))
        else:
            subprocess.Popen(["open" if MAC else "xdg-open", str(path)])
    except Exception:
        pass
