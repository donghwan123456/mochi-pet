# -*- coding: utf-8 -*-
"""'남은 임시 폴더 치우기'(proc.sweep_stale_runtime)가 실행 중인 기억 도구의 폴더는 건드리지 않고, 죽은 것의 찌꺼기만 지우는지
실제로 만든 exe(MochiMemory.exe)로 확인.  사용: python sweep_live_test.py <MochiMemory.exe 경로> <프로젝트 폴더>"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HELPER, PROJ = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
sb = Path(tempfile.mkdtemp(prefix="mochi_sweep_"))
env = dict(os.environ)
for k, sub in (("APPDATA", "roaming"), ("LOCALAPPDATA", "local"), ("USERPROFILE", "home"), ("HOME", "home"), ("TEMP", "tmp"), ("TMP", "tmp")):
    (sb / sub).mkdir(exist_ok=True)
    env[k] = str(sb / sub)
TMP = sb / "tmp"


def rpc(p, method, rid):
    p.stdin.write((json.dumps({"jsonrpc": "2.0", "id": rid, "method": method,
                               "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                          "clientInfo": {"name": "t", "version": "1"}}}) + "\n").encode())
    p.stdin.flush()
    return json.loads(p.stdout.readline().decode("utf-8"))


def start():
    p = subprocess.Popen([HELPER], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert "result" in rpc(p, "initialize", 1)
    return p


def mei_dirs():
    return sorted(d for d in TMP.glob("_MEI*") if d.is_dir())


def count(d):
    return sum(1 for f in d.rglob("*") if f.is_file())


SWEEP = r'''
import os, sys, time
sys.path.insert(0, sys.argv[1])
sys.dont_write_bytecode = True
fake = os.path.join(os.environ["TEMP"], "_MEIfakepet")
os.makedirs(fake, exist_ok=True)
sys._MEIPASS = fake                      # '한 파일 exe 로 실행 중인 펫'인 척
import proc
print(proc.sweep_stale_runtime(min_age=0))
'''


def sweep():
    r = subprocess.run([sys.executable, "-B", "-c", SWEEP, PROJ], env=env, capture_output=True, text=True, timeout=120)
    return int((r.stdout.strip() or "0").splitlines()[-1]), r.stderr.strip()[-300:]


ok = True
# 1) 살아 있는 도구: 폴더가 그대로여야 하고, 계속 대답해야 하고, 끝날 때 스스로 폴더를 치워야 함 (경고 창 없이)
p = start()
live = mei_dirs()
assert len(live) == 1, live
before = count(live[0])
noted = (sb / "local" / "Mochi" / "runtime-dirs.txt").read_text(encoding="utf-8").strip().splitlines()
freed, err = sweep()
after = count(live[0]) if live[0].exists() else -1
answers = "result" in rpc(p, "tools/list", 2)
print(f"[live] noted by helper: {len(noted)} | files before/after sweep: {before}/{after} | freed: {freed} | still answers: {answers} {err}")
ok &= (after == before and freed == 0 and answers)
p.stdin.close()
p.wait(timeout=30)
time.sleep(1.0)
gone = not live[0].exists()
print(f"[live] helper exited by itself: rc={p.returncode} | its folder removed by itself: {gone}")
ok &= gone

# 2) 강제로 죽은 도구: 남은 폴더를 치워야 함
p = start()
dead = [d for d in mei_dirs() if d.name != "_MEIfakepet"]
assert len(dead) == 1, dead
subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
time.sleep(1.5)
left = count(dead[0]) if dead[0].exists() else 0
freed, err = sweep()
print(f"[dead] leftover files after hard kill: {left} | freed by sweep: {freed} bytes | folder gone: {not dead[0].exists()} {err}")
ok &= (left > 0 and freed > 0 and not dead[0].exists())

print("RESULT:", "OK" if ok else "PROBLEM")
sys.exit(0 if ok else 1)
