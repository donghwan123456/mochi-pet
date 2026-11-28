# -*- coding: utf-8 -*-
"""방해 금지 감지: 전체화면 앱·게임·발표 중이면 펫이 화면에 나오지 않게, 자리를 비웠으면 그리기를 쉬게 하기 위한 상태 조회

Windows: SHQueryUserNotificationState — 윈도우가 알림(토스트)을 띄워도 되는지 판단할 때 쓰는 공식 API라서
"지금 사용자를 방해하면 안 되는가"에 대한 가장 믿을 만한 신호예요. 호출 비용은 무시할 수준.
macOS: 화면 잠금 여부만 확인 (전체화면 앱은 따로 감지하지 않음: 전체화면 공간에는 펫 창이 원래 따라가지 않음).
그 밖의 OS·조회 실패: 항상 평소 상태.
"""
import ctypes
import sys

QUNS_NOT_PRESENT = 1                 # 화면 잠금 / 화면 보호기 / 다른 사용자 세션
QUNS_BUSY = 2                        # 전체화면 앱 실행 중
QUNS_RUNNING_D3D_FULL_SCREEN = 3     # 전체화면 게임 (Direct3D 독점)
QUNS_PRESENTATION_MODE = 4           # 발표 모드
QUNS_ACCEPTS_NOTIFICATIONS = 5       # 평소 상태
QUNS_QUIET_TIME = 6
QUNS_APP = 7                         # 스토어 앱 전체화면

_fn = None
_mac = None


def _mac_locked():
    """macOS: 화면이 잠겨 있는지. 로그인 세션 정보의 'CGSSessionScreenIsLocked' 값을 읽음"""
    global _mac
    if _mac is None:
        cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        cg.CGSessionCopyCurrentDictionary.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFDictionaryGetValue.restype = ctypes.c_void_p
        cf.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        cf.CFBooleanGetValue.restype = ctypes.c_bool
        cf.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        key = cf.CFStringCreateWithCString(None, b"CGSSessionScreenIsLocked", 0x08000100)      # UTF-8
        _mac = (cg, cf, key)
    cg, cf, key = _mac
    d = cg.CGSessionCopyCurrentDictionary()
    if not d:
        return False
    try:
        v = cf.CFDictionaryGetValue(d, key)
        return bool(v) and bool(cf.CFBooleanGetValue(v))
    finally:
        cf.CFRelease(d)


def state():
    """현재 알림 상태 (1~7). 조회에 실패하면 평소 상태(5)로 간주"""
    global _fn
    try:
        if sys.platform == "darwin":
            return QUNS_NOT_PRESENT if _mac_locked() else QUNS_ACCEPTS_NOTIFICATIONS
        if sys.platform != "win32":
            return QUNS_ACCEPTS_NOTIFICATIONS
        if _fn is None:
            _fn = ctypes.windll.shell32.SHQueryUserNotificationState
            _fn.argtypes = [ctypes.POINTER(ctypes.c_int)]
            _fn.restype = ctypes.c_long
        v = ctypes.c_int(0)
        if _fn(ctypes.byref(v)) != 0:
            return QUNS_ACCEPTS_NOTIFICATIONS
        return v.value or QUNS_ACCEPTS_NOTIFICATIONS
    except Exception:
        return QUNS_ACCEPTS_NOTIFICATIONS


def busy(s=None):
    """True 면 펫이 화면에 보이면 안 되는 상황: 전체화면 앱·게임·발표"""
    s = state() if s is None else s
    return s in (QUNS_BUSY, QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE, QUNS_APP)


def away(s=None):
    """True 면 사용자가 자리에 없음 (잠금 화면 등): 그리기를 쉬어도 됨"""
    s = state() if s is None else s
    return s == QUNS_NOT_PRESENT
