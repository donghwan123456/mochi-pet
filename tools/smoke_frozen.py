# -*- coding: utf-8 -*-
"""배포용 exe 를 임시 폴더(가짜 사용자 폴더)에서 실제로 띄워 보는 점검 (Windows).
실행 중인 진짜 펫과 부딪히지 않게 MOCHI_INSTANCE 로 다른 이름을 씀. 화면은 찍지 않음(사용자 화면이 찍히므로).
확인하는 것:
  1) 설정을 마친 상태로 시작 → 안 죽고 창이 뜸, 오류 기록 없음 → '끝내 달라'는 신호에 스스로 끝나고 임시 폴더(_MEI)도 치워짐
  2) 처음 실행(설정 창) / 3) 그림 캐릭터 → 안 죽고 창이 뜸
  4) 연달아 두 번 실행 → 펫은 하나만 남음
  5) 켜져 있는데 다른 위치의 exe 를 연달아 두 번 실행(업데이트 상황) → 예전 것은 꺼지고 새것 하나만 남음
사용: python smoke_frozen.py <Mochi.exe 경로>"""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

EXE = os.path.abspath(sys.argv[1])
NAME = "MochiSmokeTest"
u32 = ctypes.windll.user32
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
SET = {"setup_done": True, "pet": {"name": "모찌", "character": "mochi", "city": "서울"},
       "app": {"check_updates": False, "hotkey": ""}, "share_memory": False}


class _PE(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
k32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
k32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
k32.CloseHandle.argtypes = [ctypes.c_void_p]
k32.OpenEventW.restype = ctypes.c_void_p
k32.OpenEventW.argtypes = [wintypes.DWORD, ctypes.c_int, ctypes.c_wchar_p]
k32.SetEvent.argtypes = [ctypes.c_void_p]


def tree(pid):
    """pid 와 그 자식 프로세스들 (한 파일 exe 는 압축을 푸는 부모 + 실제 프로그램 둘)"""
    kids, pids = {}, {pid}
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    if snap and snap != ctypes.c_void_p(-1).value:
        try:
            e = _PE()
            e.dwSize = ctypes.sizeof(_PE)
            more = k32.Process32FirstW(snap, ctypes.byref(e))
            while more:
                kids.setdefault(int(e.th32ParentProcessID), []).append(int(e.th32ProcessID))
                more = k32.Process32NextW(snap, ctypes.byref(e))
        finally:
            k32.CloseHandle(snap)
    stack = [pid]
    while stack:
        for k in kids.get(stack.pop(), []):
            if k not in pids:
                pids.add(k)
                stack.append(k)
    return pids


def windows_of(pids):
    """그 프로세스들이 가진 최상위 창 [(제목, 보임, (x, y, w, h))]"""
    out = []

    def cb(hwnd, _):
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids:
            buf = ctypes.create_unicode_buffer(200)
            u32.GetWindowTextW(hwnd, buf, 200)
            r = wintypes.RECT()
            u32.GetWindowRect(hwnd, ctypes.byref(r))
            out.append((buf.value, bool(u32.IsWindowVisible(hwnd)), (r.left, r.top, r.right - r.left, r.bottom - r.top)))
        return True
    u32.EnumWindows(EnumProc(cb), 0)
    return out


def ask_quit():
    """펫에게 '자리를 비켜 달라'는 신호 (새 버전이 예전 펫을 끌 때 쓰는 것과 같은 신호) → 보냈는지"""
    h = k32.OpenEventW(0x0002, False, NAME + "Quit")          # EVENT_MODIFY_STATE
    if not h:
        return False
    try:
        return bool(k32.SetEvent(h))
    finally:
        k32.CloseHandle(h)


def kill(pids):
    for q in sorted(pids, reverse=True):
        subprocess.run(["taskkill", "/PID", str(q), "/F"], capture_output=True)


class Box:
    """가짜 사용자 폴더 하나 (끝나면 통째로 지움: 풀린 임시 폴더가 수백 MB 라 남기지 않음)"""

    def __init__(self, settings_json):
        self.dir = Path(tempfile.mkdtemp(prefix="mochi_smoke_"))
        self.env = dict(os.environ)
        for k, sub in (("APPDATA", "roaming"), ("LOCALAPPDATA", "local"), ("USERPROFILE", "home"), ("HOME", "home"),
                       ("TEMP", "tmp"), ("TMP", "tmp")):
            (self.dir / sub).mkdir(exist_ok=True)
            self.env[k] = str(self.dir / sub)
        self.env["MOCHI_INSTANCE"] = NAME
        self.data = self.dir / "roaming" / "Mochi"
        self.data.mkdir(parents=True, exist_ok=True)
        if settings_json is not None:
            (self.data / "settings.json").write_text(json.dumps(settings_json, ensure_ascii=False), encoding="utf-8")
        self.started = []

    def start(self, exe=EXE):
        p = subprocess.Popen([exe], env=self.env, cwd=str(self.dir))
        self.started.append(p)
        return p

    def errors(self):
        log = self.data / "error.log"
        txt = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        return "\n".join(ln for ln in txt.splitlines() if " turn " not in ln).strip()

    def unpacked(self):
        return [d.name for d in (self.dir / "tmp").glob("_MEI*")]

    def close(self):
        for p in self.started:
            kill(tree(p.pid))
        time.sleep(1.5)
        shutil.rmtree(self.dir, ignore_errors=True)


def run(label, settings_json, seconds=12, graceful=False):
    box = Box(settings_json)
    try:
        t0 = time.time()
        p = box.start()
        first_window = None
        while time.time() - t0 < seconds:
            time.sleep(0.5)
            if first_window is None:
                wins = [w for w in windows_of(tree(p.pid)) if w[1] and w[2][2] > 50]
                if wins:
                    first_window = time.time() - t0
        pids = tree(p.pid)
        alive = p.poll() is None
        wins = [w for w in windows_of(pids) if w[2][2] > 50]
        errors = box.errors()
        print(f"[{label}] alive after {seconds}s: {alive} | first visible window after: "
              f"{'%.1fs' % first_window if first_window else 'none'} | processes: {len(pids)}")
        for title, vis, rect in wins:
            print(f"    window: {title!r} visible={vis} rect={rect}")
        print(f"    error.log: {'(empty)' if not errors else errors[:1500]}")
        print(f"    data files: {sorted(x.name for x in box.data.iterdir())}")
        print(f"    unpack folders while running: {box.unpacked()}")
        ok = alive and bool(wins) and not errors
        if graceful and alive:
            # 스스로 끝나는지 + 임시 폴더를 치우는지. 못 치우면 'Failed to remove temporary directory' 경고 창이 뜨고 프로세스가 남음
            sent = ask_quit()
            t1 = time.time()
            while time.time() - t1 < 25 and p.poll() is None:
                time.sleep(0.5)
            gone = p.poll() is not None
            time.sleep(1.0)
            left = box.unpacked()
            stuck = [w for w in windows_of(tree(p.pid)) if w[1]] if not gone else []
            print(f"    quit signal sent: {sent} | exited by itself: {gone} ({time.time() - t1:.1f}s) | unpack folders left: {left}")
            for title, vis, rect in stuck:
                print(f"    still showing: {title!r} rect={rect}")
            ok = ok and sent and gone and not left
        return ok
    finally:
        box.close()


def alive_count(procs):
    return sum(1 for p in procs if p.poll() is None)


def run_double(label="double launch"):
    """연달아 두 번 실행 → 하나만 남아야 함"""
    box = Box(SET)
    try:
        a = box.start()
        time.sleep(0.3)
        b = box.start()
        time.sleep(16)
        n = alive_count([a, b])
        errors = box.errors()
        print(f"[{label}] started 2 | still running after 16s: {n} (expected 1)")
        print(f"    error.log: {'(empty)' if not errors else errors[:1500]}")
        return n == 1 and not errors
    finally:
        box.close()


def run_takeover(label="takeover"):
    """켜져 있는 펫(예전 위치의 exe)이 있을 때 다른 위치의 exe 를 연달아 두 번 실행 → 예전 것은 꺼지고 새것 하나만 남아야 함"""
    box = Box(SET)
    try:
        old = box.start()
        time.sleep(11)
        if old.poll() is not None:
            print(f"[{label}] the first pet did not stay up")
            return False
        new_exe = box.dir / "new" / "Mochi.exe"
        new_exe.parent.mkdir()
        shutil.copyfile(EXE, new_exe)
        t0 = time.time()
        b = box.start(str(new_exe))
        time.sleep(0.3)
        c = box.start(str(new_exe))
        while time.time() - t0 < 40 and (old.poll() is None or alive_count([b, c]) != 1):
            time.sleep(0.5)
        took = time.time() - t0
        time.sleep(4)                                   # 남은 하나가 계속 떠 있는지
        n_new, old_gone = alive_count([b, c]), old.poll() is not None
        wins = [w for p in (b, c) if p.poll() is None for w in windows_of(tree(p.pid)) if w[1] and w[2][2] > 50]
        try:
            info = json.loads((box.data / "running.json").read_text(encoding="utf-8"))
            now = os.path.normcase(str(info.get("exe"))) == os.path.normcase(str(new_exe))
        except Exception:
            now = False
        errors = box.errors()
        print(f"[{label}] old pet exited: {old_gone} | new pets running: {n_new} (expected 1) | settled after {took:.1f}s"
              f" | visible window: {bool(wins)} | running.json names the new file: {now}")
        print(f"    error.log: {'(empty)' if not errors else errors[:1500]}")
        return old_gone and n_new == 1 and bool(wins) and now and not errors
    finally:
        box.close()


if __name__ == "__main__":
    results = [
        run("already set up", SET, graceful=True),
        run("first run", None),
        run("sprite character", dict(SET, pet={"name": "커니", "character": "keoni", "city": "서울"}), seconds=9),
        run_double(),
        run_takeover(),
    ]
    print("RESULT:", "OK" if all(results) else "PROBLEM", results)
    sys.exit(0 if all(results) else 1)
