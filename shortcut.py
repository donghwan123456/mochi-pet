# -*- coding: utf-8 -*-
"""바탕화면 '모찌' 아이콘 (Windows 만)

- 첫 설정 창의 '바탕화면에 모찌 아이콘 만들기'(기본 켜짐)로 만듦. 아이콘에는 모찌 그림이 붙음.
- exe 를 다른 곳으로 옮기고 거기서 켜면, 아이콘이 가리키는 위치를 새 위치로 고침 (자동 실행 등록과 같은 방식).
- 설정에서 끄거나 '모찌 제거'를 하면 지움. 지우는 건 펫이 만든 아이콘만 (사용자가 직접 만든 같은 이름 파일은 끌 때 건드리지 않음).
- 사용자가 바탕화면에서 아이콘을 직접 지웠으면 다시 만들지 않음 → 펫이 설정을 '꺼짐'으로 바꿔 둠 (apply 가 'gone' 을 돌려줌).
- 아이콘 파일(.lnk)은 윈도우에 기본으로 있는 PowerShell 로 만듦 (창 없이, 작업 스레드에서 부를 것).
"""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import settings

WIN = sys.platform == "win32"
NAME = "모찌"
STATE = settings.DATA_DIR / "shortcut.json"        # 펫이 만든 아이콘: {"path": .lnk 위치, "spec": 만든 내용}
NO_WINDOW = 0x08000000
_lock = threading.Lock()


def _known_folder(csidl):
    import ctypes
    buf = ctypes.create_unicode_buffer(1024)
    if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0:
        return buf.value
    return ""


def desktop_dir():
    """바탕화면 폴더. 원드라이브로 옮겨진 바탕화면도 찾음.
    사용자 폴더(USERPROFILE)를 임시 폴더로 바꿔 둔 경우(시험·자가 점검)는 그 안의 Desktop → 진짜 바탕화면을 건드리지 않음"""
    home = os.environ.get("USERPROFILE") or str(Path.home())
    try:
        real_home = _known_folder(0x28)             # CSIDL_PROFILE
        real_desk = _known_folder(0x10)             # CSIDL_DESKTOPDIRECTORY
        if real_home and real_desk and os.path.normcase(os.path.abspath(real_home)) == os.path.normcase(os.path.abspath(home)):
            return Path(real_desk)
    except Exception:
        pass
    return Path(home) / "Desktop"


def path():
    return desktop_dir() / f"{NAME}.lnk"


def spec():
    """아이콘이 실행할 것: 프로그램, 인자, 작업 폴더, 그림"""
    import autostart
    args = [a for a in autostart.command_args() if a != "--autostart"]
    exe = args[0]
    if settings.FROZEN:
        icon = exe                                  # exe 안에 모찌 그림이 들어 있음
    else:
        icon = str(settings.resource(str(Path("assets") / "mochi.ico")))
    return {"exe": exe, "args": " ".join(f'"{a}"' for a in args[1:]), "cwd": str(Path(exe).parent), "icon": icon}


def _load():
    try:
        st = json.loads(STATE.read_text(encoding="utf-8"))
        return st if isinstance(st, dict) else {}
    except Exception:
        return {}


def _save(st):
    try:
        if st:
            tmp = STATE.with_name(STATE.name + ".tmp")
            tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, STATE)
        else:
            STATE.unlink()
    except Exception:
        pass


_PS = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:MOCHI_LNK); "
       "$s.TargetPath = $env:MOCHI_EXE; $s.Arguments = $env:MOCHI_ARGS; $s.WorkingDirectory = $env:MOCHI_CWD; "
       "$s.IconLocation = $env:MOCHI_ICON + ',0'; $s.Description = $env:MOCHI_DESC; $s.Save()")


def _write(lnk, sp):
    """PowerShell 로 .lnk 만들기. 경로(한글·공백)는 명령 글자에 넣지 않고 환경 변수로 넘김 → 따옴표 문제 없음.
    단, 이 윈도우 기능은 저장할 파일 이름을 시스템 언어 글자로 바꿔 써서, 한국어가 아닌 윈도우에서는 '모찌.lnk' 가 '??.lnk' 로 깨져
    저장에 실패함 → 영어 임시 이름으로 저장한 뒤 파이썬으로 이름을 바꿈"""
    lnk.parent.mkdir(parents=True, exist_ok=True)
    tmp = lnk.with_name(f"mochi-tmp-{os.getpid()}.lnk")
    ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    env = dict(os.environ, MOCHI_LNK=str(tmp), MOCHI_EXE=sp["exe"], MOCHI_ARGS=sp["args"], MOCHI_CWD=sp["cwd"],
               MOCHI_ICON=sp["icon"], MOCHI_DESC="Mochi")
    try:
        r = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command", _PS], env=env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
                           timeout=60)
        if r.returncode != 0 or not tmp.exists():
            why = " ".join(((r.stderr or "") + " " + (r.stdout or "")).split())[:400]
            raise RuntimeError(f"바탕화면 아이콘을 만들지 못했어요 (코드 {r.returncode}): {why}")
        os.replace(tmp, lnk)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def apply(enabled):
    """설정값에 맞춤. 반환 'created' | 'updated' | 'same' | 'removed' | 'gone'(사용자가 지움 → 설정을 끌 것) | 'none'"""
    if not WIN:
        return "none"
    with _lock:
        st = _load()
        lnk = path()
        if not enabled:
            mine = st.get("path")
            _save({})
            if mine and Path(mine).exists():
                try:
                    Path(mine).unlink()
                    return "removed"
                except OSError:
                    return "none"
            return "none"
        sp = spec()
        if lnk.exists():
            if st.get("path") == str(lnk) and st.get("spec") == sp:
                return "same"
            _write(lnk, sp)                         # exe 를 옮겼거나, 같은 이름 아이콘이 이미 있음 → 지금 위치로 고침
            _save({"path": str(lnk), "spec": sp})
            return "updated"
        if st.get("path") == str(lnk):              # 만들어 둔 아이콘을 사용자가 지움 → 다시 만들지 않음
            _save({})
            return "gone"
        _write(lnk, sp)
        _save({"path": str(lnk), "spec": sp})
        return "created"
