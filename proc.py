# -*- coding: utf-8 -*-
"""도우미 프로세스·시스템 상태 도구 (Windows 중심, 다른 OS 에서는 안전한 기본값으로 동작)

- tie(popen): 펫이 띄운 도우미(claude/codex CLI, 동기화용 브라우저)를 펫의 수명에 묶음.
  펫이 어떤 이유로든(종료·강제 종료·충돌) 끝나면 윈도우가 그 프로세스들도 같이 끝냄 → 숨은 프로세스가 남지 않음
- idle_seconds(): 시스템 전체 기준으로 마지막 키보드/마우스 입력 뒤 지난 시간
- heavy_work_ok(): 지금 무거운 백그라운드 작업(브라우저 동기화 등)을 해도 되는지
- sweep_stale_runtime(): 한 파일 exe 가 강제 종료될 때 임시 폴더에 남긴 찌꺼기(_MEI*) 치우기
"""
import atexit
import ctypes
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

WIN = sys.platform == "win32"
MAC = sys.platform == "darwin"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BELOW_NORMAL = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)

_job = None
_children = []          # 윈도우가 아닌 OS: 정상 종료 때 직접 끝낼 도우미 목록

if WIN:
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class _EXT(ctypes.Structure):
        _fields_ = [("Basic", _BASIC), ("Io", ctypes.c_ulonglong * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    class _LII(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    class _SPS(ctypes.Structure):
        _fields_ = [("ac", ctypes.c_byte), ("flag", ctypes.c_byte), ("pct", ctypes.c_byte), ("saver", ctypes.c_byte),
                    ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]

    class _MSX(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + \
                   [(n, ctypes.c_ulonglong) for n in ("total", "avail", "pf_total", "pf_avail", "v_total", "v_avail", "ext")]


def _kill_children():
    for p in _children:
        try:
            if p.poll() is None:
                try:        # 도우미가 자기 묶음(세션)의 우두머리로 떠 있으면 그 아래 프로세스까지 한꺼번에 끝냄 (node → codex 등)
                    if os.getpgid(p.pid) == p.pid:
                        import signal
                        os.killpg(p.pid, signal.SIGTERM)
                        continue
                except (OSError, AttributeError):
                    pass
                p.kill()
        except Exception:
            pass


def tie(popen):
    """subprocess.Popen 으로 띄운 프로세스를 '펫이 끝나면 같이 끝나는' 묶음에 넣음. 실패해도 예외 없이 False.
    Windows: 작업 개체(Job Object, KILL_ON_JOB_CLOSE) — 강제 종료·충돌에도 동작하고 자식의 자식까지 포함.
    그 밖의 OS: 정상 종료(atexit) 때 직접 끝냄"""
    global _job
    if not WIN:
        if not _children:
            atexit.register(_kill_children)
        _children.append(popen)
        return True
    try:
        if _job is None:
            _k32.CreateJobObjectW.restype = wintypes.HANDLE
            _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
            _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
            _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            h = _k32.CreateJobObjectW(None, None)
            if not h:
                return False
            info = _EXT()
            info.Basic.LimitFlags = 0x2000                       # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not _k32.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info)):   # 9 = ExtendedLimitInformation
                return False
            _job = h                                             # 핸들을 닫지 않고 들고 있음 → 펫이 끝나면 윈도우가 닫음
        return bool(_k32.AssignProcessToJobObject(_job, int(popen._handle)))
    except Exception:
        return False


def idle_seconds():
    """마지막 키보드/마우스(휠·패드 포함) 입력 이후 초. 조회 실패 시 0 (= 방금 입력한 것으로 간주)"""
    try:
        if WIN:
            li = _LII()
            li.cbSize = ctypes.sizeof(li)
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
                return 0.0
            return ((ctypes.windll.kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000.0
        if MAC:
            cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            fn = cg.CGEventSourceSecondsSinceLastEventType
            fn.restype = ctypes.c_double
            fn.argtypes = [ctypes.c_int32, ctypes.c_uint32]
            return max(0.0, float(fn(0, 0xFFFFFFFF)))             # 세션 전체 상태, 모든 입력 종류
    except Exception:
        pass
    return 0.0


def system_state():
    """{"on_battery": bool, "free_ram_gb": float} — 조회 실패 항목은 '문제없음' 쪽 값"""
    out = {"on_battery": False, "free_ram_gb": 99.0}
    try:
        if WIN:
            ps = _SPS()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(ps)):
                out["on_battery"] = ps.ac == 0
            ms = _MSX()
            ms.length = ctypes.sizeof(ms)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                out["free_ram_gb"] = ms.avail / 2 ** 30
        elif MAC:
            r = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5)
            out["on_battery"] = "Battery Power" in (r.stdout or "")
    except Exception:
        pass
    return out


def heavy_work_ok(min_free_gb=3.0):
    """배터리로 쓰는 중이거나 남은 메모리가 적으면 무거운 백그라운드 작업을 미룸. 반환 (가능 여부, 이유)"""
    st = system_state()
    if st["on_battery"]:
        return False, "배터리 사용 중"
    if st["free_ram_gb"] < min_free_gb:
        return False, "남은 메모리 부족"
    return True, ""


HELPER_EXE = "MochiMemory.exe"      # 다른 AI 앱이 띄우는 기억 도구 (이 프로그램만 쓰는 이름)


def _processes():
    """(Windows) 지금 실행 중인 프로세스 [(pid, 부모 pid, 실행 파일 이름)]. 조회 실패 시 빈 목록"""
    class _PE(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]

    _k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    for fn in (_k32.Process32FirstW, _k32.Process32NextW):
        fn.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    _k32.CloseHandle.argtypes = [ctypes.c_void_p]
    snap = _k32.CreateToolhelp32Snapshot(0x2, 0)             # TH32CS_SNAPPROCESS
    if not snap or snap == ctypes.c_void_p(-1).value:
        return []
    out = []
    try:
        e = _PE()
        e.dwSize = ctypes.sizeof(_PE)
        more = _k32.Process32FirstW(snap, ctypes.byref(e))
        while more:
            out.append((int(e.th32ProcessID), int(e.th32ParentProcessID), e.szExeFile))
            more = _k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        _k32.CloseHandle(snap)
    return out


def _terminate(pid):
    _k32.OpenProcess.restype = ctypes.c_void_p
    _k32.OpenProcess.argtypes = [wintypes.DWORD, ctypes.c_int, wintypes.DWORD]
    _k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    _k32.CloseHandle.argtypes = [ctypes.c_void_p]
    h = _k32.OpenProcess(0x1, False, pid)                    # PROCESS_TERMINATE
    if h:
        try:
            _k32.TerminateProcess(h, 1)
        finally:
            _k32.CloseHandle(h)


def kill_helpers(wait=5.0):
    """다른 AI 앱이 띄워 둔 기억 도구를 끝냄 → 끝낸 개수. '모찌 제거'용: 등록을 지워도 이미 떠 있는 것은 계속 돌면서
    (실행 중이라) 파일이 지워지지 않고, 데이터를 지운 뒤에도 폴더를 다시 만들어 새 기억을 적기 때문.
    그 도구는 들고 있는 상태가 없어 끝내도 잃는 것이 없음. 이름이 같은 프로세스만 건드림"""
    try:
        if WIN:
            name = HELPER_EXE.lower()

            def alive():
                return [(pid, parent) for pid, parent, exe in _processes() if exe.lower() == name]
            found = alive()
            pids = {pid for pid, _ in found}
            # 한 파일 exe 는 프로세스가 둘(압축을 푸는 부모 + 실제 프로그램). 실제 프로그램만 끝내면 부모가 임시 폴더를 치우고
            # 스스로 끝남 → 임시 폴더에 찌꺼기가 남지 않음
            for pid in [pid for pid, parent in found if parent in pids] or pids:
                _terminate(pid)
            end = time.time() + wait
            while found and time.time() < end and alive():
                time.sleep(0.2)
            for pid, _ in alive():                               # 그래도 남은 것(부모가 안 끝남 등)은 그냥 끝냄
                _terminate(pid)
            return len(pids)
        if getattr(sys, "frozen", False):                        # 그 밖의 OS: 기억 도구 = 본체를 --mcp 로 띄운 것
            exe = "".join("\\" + c if c in r".[]{}()*+?^$|\\" else c for c in sys.executable)
            r = subprocess.run(["pkill", "-f", "^" + exe + " --mcp"], capture_output=True, timeout=15)
            return 1 if r.returncode == 0 else 0
    except Exception:
        pass
    return 0


def wipe_targets(paths):
    """지워 달라는 폴더들을 (지울 것, 건너뛸 것)으로 나눔.
    안전장치: 이름이 정확히 'Mochi' 인 폴더만, 그리고 사용자 폴더 아래에 있거나 이 프로그램의 데이터 폴더 그 자체일 때만.
    (회사 PC 는 AppData 가 사용자 폴더 밖(H:\\ 나 서버)에 있기도 해서 '사용자 폴더 아래'만으로 판단하면 조용히 빠짐)"""
    home = Path.home().resolve()
    own = set()
    try:
        import settings
        own = {Path(settings.DATA_DIR).resolve(), Path(settings.LOCAL_DIR).resolve()}
    except Exception:
        pass
    ok, skipped = [], []
    for p in paths:
        try:
            p = Path(p).resolve()
            if not p.is_dir() or p in ok:
                continue
            if p.name == "Mochi" and len(p.parts) >= 3 and (home in p.parents or p in own):
                ok.append(p)
            else:
                skipped.append(p)
        except OSError:
            pass
    return ok, skipped


def wipe_after_exit(paths, delay=4):
    """이 프로그램이 꺼진 뒤 폴더들을 지우는 작은 정리 작업을 따로 띄움 (실행 중에는 자기 파일을 못 지우므로). '모찌 제거'용.
    어떤 폴더를 지우는지는 wipe_targets 참고. 반환: 정리 작업을 띄웠는지"""
    ok, _ = wipe_targets(paths)
    if not ok:
        return False
    if WIN:
        import tempfile
        # 한 파일 exe 는 프로세스가 둘(풀어주는 부모 + 실제 프로그램)이라 둘 다 끝나기를 기다림
        pids = [os.getpid()] + ([os.getppid()] if getattr(sys, "frozen", False) else [])
        script = Path(tempfile.gettempdir()) / f"mochi_cleanup_{pids[0]}.cmd"
        # 정해진 시간만 기다리지 않고, 이 프로그램이 실제로 끝날 때까지(최대 60초) 기다린 뒤 지움.
        # 도우미 프로세스가 조금 늦게 끝나 파일이 잡혀 있을 수 있으니 폴더마다 몇 번 다시 시도.
        # 윈도우 기본 명령은 전체 경로로 부름: PATH 앞쪽에 같은 이름의 다른 프로그램(Git 의 find 등)이 있어도 안전하게
        s32 = r"%SystemRoot%\System32"
        wait1 = rf'"{s32}\ping.exe" -n 2 127.0.0.1 >nul'
        lines = ["@echo off", "chcp 65001 >nul"]
        for i, pid in enumerate(pids):
            lines += ["set n=0", f":wait{i}", "set /a n+=1",
                      rf'"{s32}\tasklist.exe" /fi "PID eq {pid}" 2>nul | "{s32}\find.exe" "{pid}" >nul && '
                      rf'if %n% lss 60 ({wait1} & goto wait{i})']
        lines.append(rf'"{s32}\ping.exe" -n {max(1, int(delay))} 127.0.0.1 >nul')
        # 다른 AI 앱이 띄워 둔 기억 도구가 남아 있으면 끝냄: 실행 중인 exe 는 지울 수 없고, 살아 있으면 데이터 폴더를 다시 만들어 버림
        lines.append(rf'"{s32}\taskkill.exe" /F /IM {HELPER_EXE} >nul 2>nul')
        lines.append(wait1)
        for p in ok:
            q = str(p).replace("%", "%%")                   # 배치 파일 안에서 % 는 두 번 써야 글자 그대로
            lines.append(f'for /l %%i in (1,1,6) do if exist "{q}" (rmdir /s /q "{q}" 2>nul & if exist "{q}" {wait1})')
        lines.append('del "%~f0"')
        script.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8", newline="")
        # cmd 도 전체 경로로 (실행 파일 옆에 같은 이름의 다른 파일이 있어도 안전하게), 작업 폴더는 지울 폴더 밖으로
        cmd_exe = Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32" / "cmd.exe"
        subprocess.Popen(f'"{cmd_exe}" /d /c ""{script}""', creationflags=NO_WINDOW, close_fds=True,
                         cwd=tempfile.gettempdir(),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        import shlex
        cmd = f"sleep {int(delay)}; " + "; ".join(f"rm -rf {shlex.quote(str(p))}" for p in ok)
        subprocess.Popen(["/bin/sh", "-c", cmd], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


_dll_dir = None


def isolate_bundle():
    """(Windows 의 한 파일 exe 로 실행 중일 때만) 이 프로그램이 띄우는 다른 프로그램이 펫의 임시 폴더(_MEI…)를 물려받지 않게 함.
    빌드 도구(PyInstaller)는 그 폴더를 'DLL 을 찾는 곳'으로 걸어 두는데, 이 설정은 자식 프로세스에도 그대로 물려진다.
    그러면 도우미(codex, 브라우저 등)가 펫 폴더에 든 같은 이름의 DLL 을 가져다 쓰게 되어 ① 엉뚱한 버전으로 돌고
    ② 펫이 꺼질 때 그 폴더를 지우지 못해 '임시 폴더를 지우지 못했다'는 경고 창이 뜬다.
    → 물려지는 설정은 지우고, 펫 자신은 물려지지 않는 방법(add_dll_directory)으로 계속 찾게 해 둔다.
    또 펫이 띄운 프로그램(브라우저 등)에서 새 Mochi.exe 를 실행해도 '지금 펫의 일부'가 아니라 새 프로그램으로 뜨게 표시해 둔다.
    반환: 적용했는지"""
    global _dll_dir
    home = getattr(sys, "_MEIPASS", None)
    if not (WIN and home and getattr(sys, "frozen", False)):
        return False
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    try:
        if _dll_dir is None:
            _dll_dir = os.add_dll_directory(home)        # 돌려받은 것을 들고 있어야 유지됨
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.SetDllDirectoryW.argtypes = [ctypes.c_wchar_p]
        k32.SetDllDirectoryW.restype = ctypes.c_int
        return bool(k32.SetDllDirectoryW(None))
    except Exception:
        return False


def inherited_dll_dir():
    """자식 프로세스에 물려질 'DLL 찾는 곳' (없으면 빈 문자열). 자가 점검용"""
    if not WIN:
        return ""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetDllDirectoryW.argtypes = [ctypes.c_ulong, ctypes.c_wchar_p]
        k32.GetDllDirectoryW.restype = ctypes.c_ulong
        buf = ctypes.create_unicode_buffer(1024)
        n = k32.GetDllDirectoryW(1024, buf)
        return buf.value if n else ""
    except Exception:
        return ""


def _runtime_list():
    import settings
    return settings.LOCAL_DIR / "runtime-dirs.txt"


def note_runtime():
    """한 파일 exe 가 임시 폴더에 풀어놓은 자기 폴더(_MEI…)를 적어둠 → 강제 종료로 남으면 다음에 치울 수 있게.
    (폴더 안의 표시 파일로 알아보는 방식은, 지워지다 만 폴더에서는 그 파일부터 없어져서 통하지 않음)"""
    cur = getattr(sys, "_MEIPASS", None)
    if not cur:
        return
    try:
        f = _runtime_list()
        f.parent.mkdir(parents=True, exist_ok=True)
        with f.open("a", encoding="utf-8") as fh:
            fh.write(str(cur) + "\n")
    except OSError:
        pass


def _locked(path):
    """다른 프로세스가 이 파일을 실행 중(메모리에 올려 둠)인지: 그런 파일은 쓰기용으로 열 수 없음. 파일은 건드리지 않음"""
    try:
        with open(path, "r+b"):
            return False
    except OSError:
        return True


def sweep_stale_runtime(marker=("characters", "mochi", "info.json"), min_age=120):
    """한 파일 exe 로 실행 중일 때만: 예전에 강제 종료되며 임시 폴더에 남은 이 프로그램의 _MEI* 폴더를 지움. 반환: 비운 바이트 수.
    아직 실행 중인 프로그램(다른 AI 앱이 띄워 둔 기억 도구 등)의 폴더는 절대 건드리지 않음: 실행 중이면 그 폴더의
    파이썬 본체(python3*.dll)가 메모리에 올라가 있어 지울 수 없으므로, 그 파일부터 확인하고 지워 본 뒤에만 나머지를 지움.
    (폴더 이름 바꾸기는 실행 중이어도 성공해 버려서 '살아 있는지' 확인하는 데 쓸 수 없음. 그렇게 지워진 프로그램은
    동작이 깨지고, 끝날 때 '임시 폴더를 지우지 못했다'는 경고 창을 띄움)"""
    cur = getattr(sys, "_MEIPASS", None)
    if not cur or not WIN:
        return 0
    freed = 0
    try:
        cur = Path(cur)
        try:
            noted = {ln.strip().lower() for ln in _runtime_list().read_text(encoding="utf-8").splitlines() if ln.strip()}
        except OSError:
            noted = set()
        for d in cur.parent.glob("_MEI*"):
            try:
                if d == cur or not d.is_dir():
                    continue
                key = str(d).lower()
                base = key[:-4] if key.endswith(".del") else key              # (.del = 예전 버전이 지우려고 이름을 바꿔 둔 것)
                if base not in noted and not d.joinpath(*marker).exists():      # 다른 프로그램의 _MEI 폴더
                    continue
                if time.time() - d.stat().st_mtime < min_age:                  # 지금 풀리는 중일 수 있음
                    continue
                core = sorted(d.glob("python3*.dll"), key=lambda f: -len(f.name))
                if any(_locked(f) for f in core):                               # 실행 중 → 손대지 않음
                    continue
                size = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
                for f in core:                                                  # 그 사이 실행됐다면 여기서 막히고, 아무것도 안 바뀜
                    os.remove(f)
                shutil.rmtree(d, ignore_errors=True)
                freed += size
            except OSError:
                continue
        try:        # 적어둔 목록은 아직 남아 있는 폴더만 다시 적음 (끝없이 길어지지 않게)
            alive = [p for p in noted if Path(p).exists() or Path(p + ".del").exists()] + [str(cur).lower()]
            _runtime_list().write_text("\n".join(sorted(set(alive))) + "\n", encoding="utf-8")
        except OSError:
            pass
    except Exception:
        pass
    return freed
