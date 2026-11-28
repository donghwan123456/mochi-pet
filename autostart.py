# -*- coding: utf-8 -*-
"""컴퓨터를 켜면(로그인하면) 자동 실행

- Windows: HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run (관리자 권한 불필요).
  윈도우 설정 → 앱 → 시작 프로그램 목록에도 그대로 보여서 사용자가 거기서 끌 수도 있어요.
- macOS: ~/Library/LaunchAgents/<LABEL>.plist (로그인할 때 실행). 시스템 설정 → 일반 → 로그인 항목에도 보여요.
- 그 밖의 OS: 아무것도 하지 않음
"""
import os
import sys
from pathlib import Path

import settings

WIN = sys.platform == "win32"
MAC = sys.platform == "darwin"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "MochiPet"                       # Windows 시작 프로그램 항목 이름
LABEL = "io.github.mochi-pet.autostart"     # macOS LaunchAgent 이름


def command_args():
    """자동 실행에 등록할 명령 [프로그램, 인자...] (--autostart 는 '부팅 직후엔 조용히 시작' 신호)"""
    if settings.FROZEN:
        return [sys.executable, "--autostart"]
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    return [str(pyw if WIN and pyw.exists() else exe), str(settings.APP_DIR / "mochi.pyw"), "--autostart"]


def command():
    """Windows 레지스트리에 넣는 한 줄 명령"""
    args = command_args()
    return " ".join(f'"{a}"' for a in args[:-1]) + " " + args[-1]


def _plist_path(name=None):
    return Path.home() / "Library" / "LaunchAgents" / f"{name or LABEL}.plist"


def _plist_text(name=None):
    import plistlib
    return plistlib.dumps({"Label": name or LABEL, "ProgramArguments": command_args(), "RunAtLoad": True,
                           "ProcessType": "Interactive"}).decode("utf-8")


def current(name=None):
    """지금 등록돼 있는 내용 (없으면 None)"""
    try:
        if WIN:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                return winreg.QueryValueEx(k, name or NAME)[0]
        if MAC:
            return _plist_path(name).read_text(encoding="utf-8")
    except OSError:
        pass
    return None


def is_enabled():
    return current() is not None


def apply(enabled, name=None):
    """설정값에 맞춤. 실행 파일 위치가 바뀌었으면 경로도 갱신. 반환: 등록 내용을 바꿨는지"""
    cur = current(name)
    if WIN:
        import winreg
        name = name or NAME
        if enabled:
            cmd = command()
            if cur == cmd:
                return False
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, cmd)
            return True
        if cur is None:
            return False
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, name)
        except OSError:
            return False
        return True
    if MAC:
        path = _plist_path(name)
        if enabled:
            text = _plist_text(name)
            if cur == text:
                return False
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".plist.tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, path)           # 다음 로그인부터 적용 (지금 실행 중인 펫을 또 띄우지 않도록 바로 불러오지는 않음)
            return True
        if cur is None:
            return False
        try:
            path.unlink()
        except OSError:
            return False
        return True
    return False
