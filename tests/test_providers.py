# -*- coding: utf-8 -*-
"""providers.py 단위 테스트 — 진짜 AI 는 부르지 않음.
CLI 방식은 같은 줄 형식(stream-json / JSON-RPC)으로 말하는 가짜 CLI(작은 파이썬 스크립트)로,
API 방식은 sys.modules 에 끼워 넣은 가짜 SDK 로 확인. 사용자 데이터 폴더를 건드리지 않게 환경 변수를 임시 폴더로 바꾼 뒤 import

실행: .venv\\Scripts\\python.exe -B tests\\test_providers.py
"""
import os
import sys
import tempfile

sys.dont_write_bytecode = True
SANDBOX = tempfile.mkdtemp(prefix="mochi_test_")
for _k in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME"):
    os.environ[_k] = SANDBOX
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import copy                 # noqa: E402
import json                 # noqa: E402
import shutil               # noqa: E402
import threading            # noqa: E402
import time                 # noqa: E402
import types                # noqa: E402
import unittest             # noqa: E402
from pathlib import Path    # noqa: E402

import providers            # noqa: E402
import settings             # noqa: E402

LOG = os.path.join(SANDBOX, "fake_cli.log")
PY = [sys.executable, "-B", "-X", "utf8"]

FAKE_CLAUDE = r'''
import json, os, sys, time
args = sys.argv[1:]
OLD = "Usage: claude\n  --output-format <format>\n  --model <model>\n  --allowedTools <tools...>\n"
NEW = OLD + ("  --effort <level>\n  --tools <tools...>\n  --strict-mcp-config\n  --disable-slash-commands\n"
             "  --system-prompt <prompt>\n  --bare  ... --system-prompt[-file], --append-system-prompt[-file]\n"
             "  --system-prompt-snapshot <on|off>\n  --no-session-persistence\n")
if "--help" in args:
    print(OLD if os.environ.get("FAKE_OLD") else NEW)
    sys.exit(0)
VENDOR = sorted(k for k in os.environ if k.upper().startswith(("ANTHROPIC_", "OPENAI_", "CODEX_", "CLAUDE")))
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps({"cli": "claude", "argv": args, "cwd": os.getcwd(), "vendor": VENDOR,
                        "mcp": os.environ.get("ENABLE_CLAUDEAI_MCP_SERVERS")}, ensure_ascii=False) + "\n")
bad = os.environ.get("FAKE_UNKNOWN")
if bad and bad in args:
    sys.stderr.write("error: unknown option '%s'\n" % bad)
    sys.exit(1)
resume = args[args.index("--resume") + 1] if "--resume" in args else None
if resume == "gone":
    sys.stderr.write("No conversation found with session ID: gone\n")
    sys.exit(1)
sid = resume or "sess-%d" % os.getpid()


def out(o):
    sys.stdout.write(json.dumps(o, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def said(text):
    return text.split("[사용자]\n")[-1].strip()


def ev(e):
    out({"type": "stream_event", "event": e})


time.sleep(float(os.environ.get("FAKE_BOOT", "0")))     # 뜨는 데 오래 걸려서 아직 입력을 읽지 않는 상황
if "--input-format" in args:            # 상주 세션
    n = 0
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        text = json.loads(line)["message"]["content"][0]["text"]
        n += 1
        out({"type": "system", "subtype": "init", "session_id": sid})
        if "DIE" in text:
            sys.exit(3)
        if "HANG" in text:
            time.sleep(600)
        if "LIMIT" in text:
            out({"type": "result", "is_error": True, "result": "You've hit your session limit", "session_id": sid})
            continue
        if "SEARCH" in text:
            ev({"type": "content_block_start", "content_block": {"type": "thinking"}})
            ev({"type": "content_block_start", "content_block": {"type": "tool_use", "name": "WebSearch"}})
            ev({"type": "content_block_start", "content_block": {"type": "tool_use", "name": "WebFetch"}})
        for piece in ("안", "녕"):
            ev({"type": "content_block_delta", "delta": {"type": "text_delta", "text": piece}})
        out({"type": "result", "is_error": False, "result": "답%d:%s" % (n, said(text)), "session_id": sid})
else:                                   # 한 번 실행하고 끝
    text = sys.stdin.read()
    if "LIMIT" in text:
        out({"type": "result", "is_error": True, "result": "usage limit reached", "session_id": sid})
        sys.exit(1)
    if "SLOW" in text:
        time.sleep(600)
    out({"type": "result", "is_error": False, "result": "단발:" + said(text), "session_id": sid})
'''

FAKE_CODEX = r'''
import json, os, sys, time
args = sys.argv[1:]
if "--help" in args:
    print("Usage: codex exec\n  --json\n  --skip-git-repo-check\n" + ("" if os.environ.get("FAKE_OLD") else "  --ephemeral\n"))
    sys.exit(0)


def log(o):
    with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as f:
        f.write(json.dumps(o, ensure_ascii=False) + "\n")


def out(o):
    sys.stdout.write(json.dumps(o, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def said(text):
    return text.split("[사용자]\n")[-1].strip()


if args[0] == "native":                 # node → codex.exe 처럼 한 겹 아래에서 실제 일을 하는 프로세스 (파이프를 물려받음)
    log({"native": "started"})
    time.sleep(float(os.environ.get("FAKE_WORK", "4")))
    log({"native": "finished"})
    out({"type": "thread.started", "thread_id": "exec-thread"})
    out({"type": "item.completed", "item": {"type": "agent_message", "text": "늦은 답"}})
    sys.exit(0)
REJECT = os.environ.get("FAKE_REJECT_EXTRAS", "")       # 옛 버전 흉내. "1" = 어디서든 -c 를 거절, "exec" = exec 에서만 거절
if args[:2] == ["features", "list"]:    # 기능 목록 (모델을 부르지 않는 명령). 옛 버전에는 이 명령 자체가 없음
    log({"cli": "codex", "features": True})
    if REJECT:
        sys.stderr.write("error: unrecognized subcommand 'features'\n\nUsage: codex [OPTIONS] [PROMPT]\n")
        sys.exit(2)
    print("apps                    stable             true\nshell_snapshot          under development  false\n"
          "shell_tool              stable             true\nweb_search_request      deprecated         false")
    sys.exit(0)
log({"cli": "codex", "argv": args, "cwd": os.getcwd(),
     "vendor": sorted(k for k in os.environ if k.upper().startswith(("ANTHROPIC_", "OPENAI_", "CODEX_", "CLAUDE")))})
if "-c" in args and (REJECT == "1" or (REJECT == "exec" and args[0] == "exec")):
    # 진짜 Codex(clap)의 문구 그대로: 정작 이유가 적힌 줄은 끝에서 다섯째 줄
    sys.stderr.write("error: unexpected argument '-c' found\n\n  tip: to pass '-c' as a value, use '-- -c'\n\n"
                     "Usage: codex [OPTIONS] [PROMPT]\n       codex [OPTIONS] <COMMAND> [ARGS]\n\n"
                     "For more information, try '--help'.\n")
    sys.exit(2)
BAD = os.environ.get("FAKE_REJECT_KEY", "")             # 예: "web_search=live" → 그 설정값만 모르는 버전 (진짜 문구 그대로)
if BAD and BAD in args:
    sys.stderr.write("Error: unknown variant `%s`, expected one of `disabled`, `cached`\nin `%s`\n"
                     % (BAD.split("=")[1], BAD.split("=")[0]))
    sys.exit(1)
CRASH = os.environ.get("FAKE_CRASH", "")                # app-server 가 옵션과 무관한 이유로 시작하자마자 죽음 (값 = 남기는 오류 문구)
ONCE = os.environ.get("FAKE_CRASH_ONCE", "")            # 이 파일이 아직 없을 때만 (= 처음 한 번만) 죽음
if CRASH and "app-server" in args and not (ONCE and os.path.exists(ONCE)):
    if ONCE:
        open(ONCE, "w").close()
    sys.stderr.write(("panic: something broke" if CRASH == "1" else CRASH) + "\n")
    sys.exit(101)
if args[0] == "exec":
    text = sys.stdin.read() if args[-1] == "-" else args[-1]
    if "LIMIT" in text:
        out({"type": "turn.failed", "error": {"message": "usage limit reached"}})
        sys.exit(1)
    if "TREE" in text:
        import subprocess
        sys.exit(subprocess.call([sys.executable, "-B", "-X", "utf8", __file__, "native"]))
    out({"type": "thread.started", "thread_id": "exec-thread"})
    if "HALF" in text:                  # 시작은 했는데 답 없이 죽음
        sys.exit(1)
    if "EMPTY" in text:                 # 정상으로 끝났고 할 말이 없음
        out({"type": "turn.started"})
        if "ITEM" in text:
            out({"type": "item.completed", "item": {"type": "agent_message", "text": ""}})
        out({"type": "turn.completed", "usage": {"input_tokens": 9000, "output_tokens": 0}})
        sys.exit(0)
    if "MULTI" in text:                 # 답이 여러 메시지로 나뉘어 옴
        for phase, body in (("commentary", "찾아볼게."), ("partial_answer", "첫째 소식"), ("final_answer", "둘째 소식")):
            out({"type": "item.completed", "item": {"type": "agent_message", "phase": phase, "text": body}})
        out({"type": "turn.completed"})
        sys.exit(0)
    out({"type": "item.completed", "item": {"type": "agent_message", "text": "단발:" + said(text)}})
    sys.exit(0)

n = 0
hanging = None
for line in sys.stdin:                  # app-server
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    m, p, rid = msg.get("method"), msg.get("params") or {}, msg.get("id")
    log({"cli": "codex", "rpc": m, "params": p})
    if m == "initialize":
        out({"id": rid, "result": {}})
    elif m == "thread/start":
        if os.environ.get("FAKE_NO_THREAD"):
            out({"id": rid, "error": {"code": -1, "message": "Not logged in"}})
            continue
        if os.environ.get("FAKE_BAD_PROTOCOL"):     # Codex 가 바뀌어 요청 형식을 거절하는 상황
            out({"id": rid, "error": {"code": -32600, "message": "Invalid request: unknown variant `read-only`"}})
            continue
        out({"id": rid, "result": {"thread": {"id": "thread-%d" % os.getpid()}}})
    elif m == "thread/resume":
        if p.get("threadId") == "gone":
            out({"id": rid, "error": {"code": -1, "message": "no rollout found"}})
        else:
            out({"id": rid, "result": {"thread": {"id": p["threadId"]}}})
    elif m == "turn/interrupt":
        out({"id": rid, "result": {}})
        if hanging:
            out({"method": "turn/completed", "params": {"threadId": "t", "turn": {"id": hanging, "status": "interrupted"}}})
            hanging = None
    elif m == "turn/start":
        if "effort" in p and os.environ.get("FAKE_NO_EFFORT"):
            out({"id": rid, "error": {"code": -32602, "message": "unknown field effort"}})
            continue
        n += 1
        tid = "turn-%d" % n
        text = p["input"][0]["text"]
        out({"method": "turn/started", "params": {"threadId": "t", "turn": {"id": tid}}})
        out({"id": rid, "result": {"turn": {"id": tid}}})
        if "DIE" in text:
            sys.exit(3)
        if "HANG" in text:
            hanging = tid
            continue
        if "LIMIT" in text:
            out({"method": "turn/completed", "params": {"turn": {"id": tid, "status": "failed",
                                                                  "error": {"message": "usage limit reached"}}}})
            continue
        note = {"threadId": "t", "turnId": tid}
        if "MULTI" in text:                 # 답이 여러 메시지로 나뉘어 옴 (OLD: 단계·메시지 id 를 안 알려주는 옛 버전)
            old = "OLD" in text
            for iid, phase, body in (("m1", "commentary", "찾아볼게."), ("m2", "partial_answer", "첫째 소식"),
                                     ("m3", "final_answer", "둘째 소식")):
                out({"method": "item/agentMessage/delta",
                     "params": dict(note, delta=body) if old else dict(note, delta=body, itemId=iid)})
                item = {"type": "agentMessage", "id": iid, "text": body}
                if not old:
                    item["phase"] = phase
                out({"method": "item/completed", "params": dict(note, item=item)})
            out({"method": "turn/completed", "params": {"threadId": "t", "turn": {"id": tid, "status": "completed"}}})
            continue
        if "SEARCH" in text:
            out({"method": "item/started", "params": dict(note, item={"type": "reasoning"})})
            out({"method": "item/started", "params": dict(note, item={"type": "webSearch"})})
        out({"method": "item/agentMessage/delta", "params": dict(note, delta="STALE", turnId="turn-0")})
        for piece in ("안", "녕"):
            out({"method": "item/agentMessage/delta", "params": dict(note, delta=piece)})
        out({"method": "item/completed", "params": dict(note, item={"type": "agentMessage",
                                                                    "text": "답%d:%s" % (n, said(text))})})
        out({"method": "turn/completed", "params": {"threadId": "t", "turn": {"id": tid, "status": "completed"}}})
'''

# macOS 에서 도는 것처럼 꾸며서(sys.platform = "darwin", Windows 전용 상수 제거) 따로 띄운 파이썬에서 providers 를 불러 확인.
# 결과는 표준 출력에 JSON 한 줄. 진짜 Mac 에서 돌려보는 것을 대신하지는 못하지만, Windows 전용 호출이 섞여 들어가는 것은 잡아냄
DARWIN_SIM = r'''
import io, json, os, sys, tarfile, hashlib, time, types
sys.dont_write_bytecode = True
sys.platform = "darwin"
import subprocess
for name in ("CREATE_NO_WINDOW", "BELOW_NORMAL_PRIORITY_CLASS"):       # these do not exist on macOS
    if hasattr(subprocess, name):
        delattr(subprocess, name)
spawned = []
RealPopen = subprocess.Popen


class Popen(RealPopen):
    def __init__(self, args, *a, **kw):
        spawned.append({"args": [str(x) for x in (args if isinstance(args, (list, tuple)) else [args])],
                        "creationflags": kw.get("creationflags", 0), "session": bool(kw.get("start_new_session"))})
        super().__init__(args, *a, **kw)


subprocess.Popen = Popen
import signal
if not hasattr(signal, "SIGKILL"):
    signal.SIGKILL = 9
killpg = []
os.killpg = lambda pid, sig: killpg.append([pid, int(sig)])
sys.path.insert(0, sys.argv[1])
import pathlib
import platform
import providers
import settings

out = {"win": providers.WIN, "group_kw": providers._GROUP_KW, "no_window": providers.NO_WINDOW,
       "npm_names": list(providers._NPM_NAMES), "node_bin": str(providers._node_bin()),
       "portable": str(providers.PORTABLE_NODE), "unix_dirs": [d.as_posix() for d in providers._unix_dirs()]}
home = os.environ["HOME"]
os.environ["PATH"] = os.pathsep.join(["/usr/bin", "/bin", "/usr/sbin", "/sbin"])      # the short PATH of a GUI app
providers._npm_prefix = ""
out["none"] = providers.find_cmd("claude")
found = {}
for label, d in (("npm-global", os.path.join(home, ".npm-global", "bin")), ("local", os.path.join(home, ".local", "bin")),
                 ("claude-local", os.path.join(home, ".claude", "local")), ("portable", str(providers._node_bin()))):
    os.makedirs(d, exist_ok=True)
    f = os.path.join(d, "codex")
    open(f, "w").write("#!/usr/bin/env node\n")
    os.chmod(f, 0o755)
    got = providers.find_cmd("codex")
    found[label] = [os.path.normcase(got) == os.path.normcase(f), got]
    os.remove(f)
out["found"] = found
last = os.path.join(home, ".npm-global", "bin", "codex")
open(last, "w").write("#!/usr/bin/env node\n")
cfg = {"ai": {"codex_cmd": ""}}
out["launch"] = providers.CodexCLI.launch(cfg)
out["launch_is_cmd"] = os.path.normcase(out["launch"][0]) == os.path.normcase(providers.CodexCLI.cmd(cfg))
out["env_path"] = providers.CodexCLI.env()["PATH"].split(os.pathsep)
out["npm_dir"] = os.path.join(home, ".npm-global", "bin")
out["no_curdir_var"] = "NoDefaultCurrentDirectoryInExePath" in providers.clean_env()
os.remove(last)

archives = {}
for machine in ("arm64", "x86_64"):
    platform.machine = lambda m=machine: m
    archives[machine] = providers._node_archive("v9.9.9")
out["archives"] = archives
platform.machine = lambda: "arm64"

# InstallJob with a fake download: tar.gz with bin/node and bin/npm that lost their executable bit
fn = providers._node_archive("v9.9.9")
buf = io.BytesIO()
with tarfile.open(fileobj=buf, mode="w:gz") as t:
    for name in ("bin/node", "bin/npm", "lib/node_modules/npm/package.json"):
        info = tarfile.TarInfo(fn[:-7] + "/" + name)
        info.size, info.mode = 1, 0o644
        t.addfile(info, io.BytesIO(b"x"))
data = buf.getvalue()
urls, runs, chmods = [], [], []


class Resp:
    headers = {"content-length": str(len(data))}

    def __init__(self, url):
        self.text = "%s  %s\n" % (hashlib.sha256(data).hexdigest(), fn) if url.endswith("SHASUMS256.txt") else ""

    def json(self):
        return [{"version": "v9.9.9", "lts": "Test"}]

    def raise_for_status(self):
        pass

    def iter_content(self, n):
        yield data


fake = types.ModuleType("requests")
fake.get = lambda url, **kw: (urls.append(url), Resp(url))[1]
sys.modules["requests"] = fake
real_run, real_chmod = subprocess.run, pathlib.Path.chmod
subprocess.run = lambda args, **kw: (runs.append({"args": [str(a) for a in args], "flags": kw.get("creationflags", 0),
                                                 "prefix": (kw.get("env") or {}).get("npm_config_prefix"),
                                                 "path0": (kw.get("env") or {}).get("PATH", "").split(os.pathsep)[0]}),
                                     types.SimpleNamespace(returncode=0, stdout="", stderr=""))[1]
pathlib.Path.chmod = lambda self, mode, **kw: (chmods.append([self.name, mode & 0o111]), real_chmod(self, mode, **kw))[1]
# a PC without any Node.js: on a real Mac that has npm in /usr/local/bin (CI runners do) the pet would use that npm instead
real_unix_dirs = providers._unix_dirs
providers._unix_dirs = lambda: []
job = providers.install_cli("codex")
out["job_type"] = type(job).__name__
for _ in range(400):
    if not job.alive():
        break
    time.sleep(0.05)
subprocess.run, pathlib.Path.chmod = real_run, real_chmod
providers._unix_dirs = real_unix_dirs
out.update(job_rc=job.returncode, job_tail=job.tail(), urls=urls, runs=runs, chmods=sorted(chmods),
           portable_npm=providers.portable_npm())

# a login-style helper: started without any Windows-only flag, stop() ends it without taskkill
bp = providers.BackgroundProc([sys.executable, "-c", "import time; print('up', flush=True); time.sleep(30)"], tie=False)
for _ in range(400):
    if bp.lines:
        break
    time.sleep(0.05)
out["tree_marker"] = bp.proc._tree is True
bp.stop()
for _ in range(100):
    if not bp.alive():
        break
    time.sleep(0.05)
out.update(stopped=not bp.alive(), killpg=killpg, bp_pid=bp.proc.pid, spawned=spawned,
           job_api_loaded=providers._Job._k32 is not None)
print("RESULT " + json.dumps(out))
'''

CLAUDE_PY = os.path.join(SANDBOX, "fake_claude.py")
CODEX_PY = os.path.join(SANDBOX, "fake_codex.py")
Path(CLAUDE_PY).write_text(FAKE_CLAUDE, encoding="utf-8")
Path(CODEX_PY).write_text(FAKE_CODEX, encoding="utf-8")
os.environ["FAKE_LOG"] = LOG

# 진짜 찾기 함수 (실행 파일 찾기 자체를 확인하는 테스트에서만 잠깐 되돌려 씀)
REAL_LOOKUP = {cls: (cls.cmd, cls.launch) for cls in (providers.ClaudeCLI, providers.CodexCLI)}
# 진짜 CLI 를 찾지 않고 항상 가짜를 실행
providers.ClaudeCLI.cmd = staticmethod(lambda cfg: CLAUDE_PY)
providers.ClaudeCLI.launch = staticmethod(lambda cfg: PY + [CLAUDE_PY])
providers.CodexCLI.cmd = staticmethod(lambda cfg: CODEX_PY)
providers.CodexCLI.launch = staticmethod(lambda cfg: PY + [CODEX_PY])


def make_cfg(provider, **ai):
    cfg = copy.deepcopy(settings.DEFAULTS)
    cfg["ai"]["provider"] = provider
    cfg["ai"].update(ai)
    return cfg


def read_log():
    if not os.path.exists(LOG):
        return []
    with open(LOG, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def launches(cli="claude"):
    return [e for e in read_log() if e.get("cli") == cli and "argv" in e]


def flag(argv, name):
    return argv[argv.index(name) + 1]


class Catch:
    """ask() 의 콜백을 받아 적고, 끝날 때까지 기다리게 해줌"""

    def __init__(self, brain=None):
        self.brain = brain
        self.ev = threading.Event()
        self.answer = self.error = self.busy_at_done = self.thread = None
        self.calls = 0
        self.deltas, self.statuses = [], []

    def done(self, answer, is_error):
        self.calls += 1
        self.answer, self.error = answer, is_error
        self.thread = threading.current_thread()
        if self.brain is not None:
            self.busy_at_done = self.brain.busy
        self.ev.set()

    def ask(self, brain, text, context="상황 없음"):
        self.brain = brain
        ok = brain.ask(text, context, self.done, self.deltas.append, self.statuses.append)
        return ok

    def wait(self, timeout=20):
        if not self.ev.wait(timeout):
            raise AssertionError("done 콜백이 불리지 않음")
        return self.answer


def ask(brain, text, context="상황 없음", timeout=20):
    c = Catch()
    assert c.ask(brain, text, context)
    c.wait(timeout)
    return c


def pid_alive(pid):
    """그 번호의 프로세스가 아직 돌고 있는지"""
    if providers.WIN:
        import ctypes
        k32 = ctypes.WinDLL("kernel32")
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x00100000, False, int(pid))         # SYNCHRONIZE
        if not h:
            return False
        try:
            return k32.WaitForSingleObject(ctypes.c_void_p(h), 0) == 0x102      # WAIT_TIMEOUT = 아직 안 끝남
        finally:
            k32.CloseHandle(ctypes.c_void_p(h))
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def same_path(p):
    """경로 비교용: 대소문자와 바로가기(macOS 의 /var → /private/var)를 풀어서 같은 곳이면 같은 글자로"""
    return os.path.normcase(os.path.realpath(str(p)))


def fake_node_archive(size=1):
    """가짜 Node.js 묶음 파일 (bytes): 펫이 이 OS 에서 받는 형식대로 — Windows 는 zip(node.exe, npm.cmd), 그 밖은 tar.gz(bin/node, bin/npm)"""
    import io
    buf = io.BytesIO()
    names = ("node.exe", "npm.cmd", "node", "npm", "bin/node", "bin/npm")
    if providers.WIN:
        import zipfile
        with zipfile.ZipFile(buf, "w") as z:
            for n in names:
                z.writestr("node-v9.9.9-test/" + n, "x" * size)
    else:
        import tarfile
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            for n in names:
                info = tarfile.TarInfo("node-v9.9.9-test/" + n)
                info.size, info.mode = size, 0o644
                t.addfile(info, io.BytesIO(b"x" * size))
    return buf.getvalue()


def wait_until(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return bool(cond())


def kill_pid(pid):
    """테스트가 띄운 프로세스 정리 (이미 끝났으면 아무 일 없음)"""
    import signal
    try:
        os.kill(int(pid), signal.SIGTERM if providers.WIN else signal.SIGKILL)
    except OSError:
        pass


# 로그인 도우미가 브라우저를 여는 모습: 도우미 → 잠깐 뜨는 실행기(브라우저를 띄우고 바로 끝남) → 브라우저(오래 떠 있음).
# 도우미는 브라우저의 번호를 알려준 뒤 로그인이 끝나길 기다림 (argv[2] 초)
LOGIN_TREE = r'''
import subprocess, sys, time
mode = sys.argv[1]
me = [sys.executable, "-B", __file__]
quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
if mode == "browser":
    time.sleep(60)
elif mode == "launcher":
    print(subprocess.Popen(me + ["browser"], **quiet).pid)
else:
    out = subprocess.run(me + ["launcher"], capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
    print("browser", out.strip(), flush=True)
    time.sleep(float(sys.argv[2]))
'''
LOGIN_TREE_PY = os.path.join(SANDBOX, "login_tree.py")
Path(LOGIN_TREE_PY).write_text(LOGIN_TREE, encoding="utf-8")


# 자식이 손자(30초 잠)를 띄우고 그 번호를 알려준 뒤 자기도 잠 — 로그인·설치 도우미가 한 겹 더 띄우는 상황
TREE_CODE = ("import subprocess, sys, time\n"
             "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],\n"
             "                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
             "print('child', c.pid, flush=True)\n"
             "time.sleep(%s)\n")
VENDOR_ENV = {"CLAUDE_CODE_OAUTH_TOKEN": "work-token", "ANTHROPIC_API_KEY": "work-key", "ANTHROPIC_AUTH_TOKEN": "t",
              "ANTHROPIC_BASE_URL": "http://gateway.invalid", "ANTHROPIC_CUSTOM_HEADERS": "X-Team: 1",
              "ANTHROPIC_MODEL": "m", "ANTHROPIC_PROFILE": "work", "CLAUDE_CODE_USE_BEDROCK": "1",
              "CLAUDE_CODE_USE_VERTEX": "1", "CLAUDE_CODE_USE_FOUNDRY": "1", "CLAUDE_CODE_EFFORT_LEVEL": "max",
              "CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDE_AGENT_SDK_VERSION": "9", "CLAUDE_EFFORT": "high",
              "CLAUDE_PID": "1", "OPENAI_API_KEY": "work-key", "OPENAI_BASE_URL": "http://gateway.invalid/v1",
              "OPENAI_ORG_ID": "org-work", "OPENAI_PROJECT_ID": "proj-work", "CODEX_API_KEY": "work-key",
              "CODEX_HOME": "C:/somewhere/else",
              # 이름에 PROXY 가 들어가도 '인터넷에 나가는 길' 설정이 아닌 것 (CLI 가 자기 도우미에게 넘기는 내부 값 등)
              "CLAUDE_CODE_PROXY_URL": "http://gateway.invalid", "CODEX_NETWORK_PROXY_ACTIVE": "1"}
# AI 회사 접두어가 붙었지만 남겨두는 것: 회사 프록시·인증서 설정 (어느 계정을 쓸지와 무관)
KEEP_VENDOR = {"CLAUDE_CODE_GIT_BASH_PATH": "C:/Git/bin/bash.exe", "CLAUDE_CODE_CLIENT_CERT": "C:/certs/me.pem",
               "CLAUDE_CODE_CLIENT_KEY": "C:/certs/me.key", "CLAUDE_CODE_CLIENT_KEY_PASSPHRASE": "pw",
               "CLAUDE_CODE_CERT_STORE": "bundled,system", "CODEX_CA_CERTIFICATE": "C:/certs/ca.pem",
               "CLAUDE_CODE_HTTP_PROXY": "http://proxy.invalid:8080", "CLAUDE_CODE_HTTPS_PROXY": "http://proxy.invalid:8080",
               "CLAUDE_CODE_PROXY_RESOLVES_HOSTS": "1"}
KEEP_ENV = dict(KEEP_VENDOR, HTTPS_PROXY="http://proxy.invalid:8080", HTTP_PROXY="http://proxy.invalid:8080",
                NO_PROXY="localhost", NODE_EXTRA_CA_CERTS="C:/certs/ca.pem", SSL_CERT_FILE="C:/certs/ca.pem")


def vendor_names(env):
    return sorted(k for k in env if k.upper().startswith(("ANTHROPIC_", "OPENAI_", "CODEX_", "CLAUDE")))


def seen_vendor(run):
    """가짜 CLI 가 실제로 본 AI 회사 관련 환경 변수 이름 (계정과 무관해서 남겨두는 프록시·인증서·bash 위치 값은 빼고)"""
    return sorted(set(run["vendor"]) - set(KEEP_VENDOR))


class Base(unittest.TestCase):
    def setUp(self):
        self.brains = []
        if os.path.exists(LOG):
            os.remove(LOG)
        for k in ("FAKE_OLD", "FAKE_UNKNOWN", "FAKE_NO_EFFORT", "FAKE_NO_THREAD", "FAKE_BOOT", "FAKE_WORK",
                  "FAKE_REJECT_EXTRAS", "FAKE_REJECT_KEY", "FAKE_CRASH", "FAKE_CRASH_ONCE", "FAKE_BAD_PROTOCOL"):
            os.environ.pop(k, None)
        providers._caps_cache.clear()
        providers._features_cache.clear()
        C = providers.CodexCLI
        C._effort_ok = C._extras_ok = C._search_ok = C._server_ok = True
        self._limits = (providers.IDLE_LIMIT, providers.TURN_LIMIT, providers.ONESHOT_LIMIT)
        self._environ = dict(os.environ)

    def tearDown(self):
        providers.IDLE_LIMIT, providers.TURN_LIMIT, providers.ONESHOT_LIMIT = self._limits
        for b in self.brains:
            b.close()
        for k in set(os.environ) - set(self._environ):       # 테스트가 넣은 환경 변수는 다음 테스트에 남기지 않음
            del os.environ[k]
        os.environ.update(self._environ)

    def brain(self, provider, **ai):
        b = providers.make(make_cfg(provider, **ai))
        self.brains.append(b)
        return b


# ================================================================== 기본
class BasicsTest(Base):
    def test_speed_of(self):
        self.assertEqual(providers.SPEEDS, ("fast", "balanced", "smart"))
        self.assertEqual(providers.speed_of({"ai": {}}), "balanced")
        self.assertEqual(providers.speed_of({"ai": {"speed": "turbo"}}), "balanced")
        self.assertEqual(providers.speed_of({"ai": {"speed": None}}), "balanced")
        for s in providers.SPEEDS:
            self.assertEqual(providers.speed_of({"ai": {"speed": s}}), s)

    def test_public_names_still_there(self):
        for n in ("status", "friendly", "make", "find_cmd", "has_node", "install_cli", "BackgroundProc", "InstallJob",
                  "system_prompt", "write_workspace", "CLAUDE_HOME", "CODEX_HOME", "PROVIDERS", "CLASSES",
                  "prune_sessions", "PORTABLE_NODE", "SessionLost", "speed_of", "SPEEDS"):
            self.assertTrue(hasattr(providers, n) or hasattr(providers.Provider, n), n)
        self.assertTrue(issubclass(providers.SessionLost, RuntimeError))
        self.assertEqual(providers.PORTABLE_NODE, settings.local_path("node"))
        self.assertEqual(set(providers.CLASSES), set(settings.PROVIDERS))
        self.assertIsNone(providers.make(make_cfg("")))
        for key, cls in providers.CLASSES.items():
            for m in ("ask", "warm", "cancel", "close", "oneshot", "reset", "test", "status"):
                self.assertTrue(callable(getattr(cls, m)), (key, m))

    def test_write_workspace_only_when_changed(self):
        cfg = make_cfg("claude_cli")
        providers.write_workspace(cfg)
        files = [settings.WORK_DIR / n for n in ("persona.md", "AGENTS.md", "CLAUDE.md")]
        for f in files:
            self.assertIn("모찌", f.read_text(encoding="utf-8"))
            os.utime(f, ns=(1_000_000_000, 1_000_000_000))       # 아주 옛날로 돌려놓고
        providers.write_workspace(cfg)
        for f in files:
            self.assertEqual(f.stat().st_mtime_ns, 1_000_000_000, f.name)   # 내용이 같으면 다시 쓰지 않음
        cfg["pet"]["name"] = "두부"
        providers.write_workspace(cfg, claude_md=False)
        self.assertIn("두부", files[0].read_text(encoding="utf-8"))
        self.assertGreater(files[1].stat().st_mtime_ns, 1_000_000_000)
        self.assertFalse(files[2].exists())                     # 시스템 프롬프트로 넘길 땐 CLAUDE.md 를 두지 않음

    def test_prune_sessions(self):
        old = time.time() - 30 * 86400
        keep, gone = [], []
        for root in (providers.CLAUDE_HOME / "projects" / "p1", providers.CODEX_HOME / "sessions" / "2026" / "11"):
            root.mkdir(parents=True, exist_ok=True)
            for name, aged, deleted in (("old.jsonl", True, True), ("new.jsonl", False, False), ("old.txt", True, False)):
                f = root / name
                f.write_text("x", encoding="utf-8")
                if aged:
                    os.utime(f, (old, old))
                (gone if deleted else keep).append(f)
        outside = [providers.CLAUDE_HOME / "old.jsonl", settings.DATA_DIR / "chat_log.jsonl",
                   providers.CODEX_HOME / "history.jsonl"]
        for f in outside:
            f.write_text("x", encoding="utf-8")
            os.utime(f, (old, old))
        self.assertEqual(providers.prune_sessions(), 2)
        self.assertTrue(all(not f.exists() for f in gone))
        self.assertTrue(all(f.exists() for f in keep + outside))
        self.assertEqual(providers.prune_sessions(days=0), 0)       # 0 을 넘겨도 하루 안쪽은 안 지움
        shutil.rmtree(providers.CLAUDE_HOME / "projects")
        shutil.rmtree(providers.CODEX_HOME / "sessions")
        self.assertEqual(providers.prune_sessions(), 0)             # 폴더가 없어도 예외 없음

    def test_npm_install_uses_private_cache(self):
        orig = providers.npm_cmd
        providers.npm_cmd = lambda: "npm"
        try:
            a = providers._npm_install_args("claude")
        finally:
            providers.npm_cmd = orig
        self.assertEqual(a, ["npm", "install", "-g", "@anthropic-ai/claude-code"])    # 경로는 인자로 넘기지 않음
        env = providers._npm_env()
        self.assertEqual(env["npm_config_cache"], str(settings.LOCAL_DIR / "npm-cache"))
        self.assertEqual((env["npm_config_audit"], env["npm_config_fund"]), ("false", "false"))
        self.assertIn("PATH", env)
        providers.NPM_CACHE.mkdir(parents=True, exist_ok=True)
        (providers.NPM_CACHE / "x").write_text("x")
        providers._drop_npm_cache()
        self.assertFalse(providers.NPM_CACHE.exists())

    @unittest.skipUnless(providers.WIN, "npm.cmd 는 Windows 에만 있음")
    def test_npm_install_survives_ampersand_in_profile_path(self):
        # 사용자 폴더 이름에 & 가 있어도 설치 명령이 cmd.exe 에서 잘리지 않음 (캐시 경로를 환경 변수로 넘기므로)
        base = Path(SANDBOX) / "npmtest"
        base.mkdir(exist_ok=True)
        dump, helper, npm = base / "seen.json", base / "dump.py", base / "npm.cmd"
        helper.write_text("import json, os, sys\n"
                          "json.dump({'argv': sys.argv[2:], 'cache': os.environ.get('npm_config_cache'),\n"
                          "           'audit': os.environ.get('npm_config_audit'), 'fund': os.environ.get('npm_config_fund')},\n"
                          "          open(sys.argv[1], 'w', encoding='utf-8'), ensure_ascii=False)\n", encoding="utf-8")
        # 진짜 npm.cmd 처럼 받은 인자를 %* 로 그대로 넘기는 셸 스크립트
        npm.write_text('@ECHO off\r\n"%s" -B -X utf8 "%s" "%s" %%*\r\n' % (sys.executable, helper, dump),
                       encoding="utf-8", newline="")
        saved = (providers.npm_cmd, providers.NPM_CACHE)
        providers.npm_cmd = lambda: str(npm)
        providers.NPM_CACHE = Path(SANDBOX) / "A&B (집)" / "npm-cache"
        try:
            providers.NPM_CACHE.mkdir(parents=True, exist_ok=True)
            job = providers.install_cli("claude")
            self.assertIsInstance(job, providers.BackgroundProc)
            for _ in range(200):
                if not job.alive() and not providers.NPM_CACHE.exists():
                    break
                time.sleep(0.05)
            self.assertEqual(job.returncode, 0, job.tail())
            seen = json.loads(dump.read_text(encoding="utf-8"))
            self.assertEqual(seen["argv"], ["install", "-g", "@anthropic-ai/claude-code"])
            self.assertEqual(seen["cache"], str(providers.NPM_CACHE))
            self.assertEqual((seen["audit"], seen["fund"]), ("false", "false"))
            self.assertFalse(providers.NPM_CACHE.exists())       # 끝나면 캐시를 지움
        finally:
            providers.npm_cmd, providers.NPM_CACHE = saved

    def _install_with_fake_download(self, sums=None, sums_status=200):
        """가짜 내려받기로 InstallJob 을 끝까지 돌림. sums: SHASUMS256.txt 내용 (None = 올바른 값).
        반환 (job, 요청한 주소들, npm 실행 기록)"""
        import hashlib
        import subprocess
        data = fake_node_archive()
        fn = providers._node_archive("v9.9.9")
        if sums is None:
            sums = "%s  other-file.zip\n%s  %s\n" % ("0" * 64, hashlib.sha256(data).hexdigest(), fn)
        urls, runs = [], []

        class Resp:
            headers = {"content-length": str(len(data))}

            def __init__(self, url):
                self.url = url
                self.text = sums if url.endswith("SHASUMS256.txt") else ""

            def json(self):
                return [{"version": "v9.9.8", "lts": False}, {"version": "v9.9.9", "lts": "Test"}]

            def raise_for_status(self):
                if self.url.endswith("SHASUMS256.txt") and sums_status != 200:
                    raise RuntimeError("404 Not Found")

            def iter_content(self, n):
                yield data[:len(data) // 2]
                yield data[len(data) // 2:]

        fake_requests = types.ModuleType("requests")
        fake_requests.get = lambda url, **kw: (urls.append(url), Resp(url))[1]

        def fake_run(args, **kw):
            runs.append((args, kw.get("env") or {}))
            providers.NPM_CACHE.mkdir(parents=True, exist_ok=True)       # npm 이 캐시를 만든 상황
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")

        saved = (sys.modules.get("requests"), subprocess.run)
        sys.modules["requests"], subprocess.run = fake_requests, fake_run
        try:
            job = providers.InstallJob("codex")
            for _ in range(200):
                if not job.alive():
                    break
                time.sleep(0.05)
        finally:
            subprocess.run = saved[1]
            if saved[0] is None:
                sys.modules.pop("requests", None)
            else:
                sys.modules["requests"] = saved[0]
        return job, urls, runs

    def test_install_job_refuses_unverified_node_download(self):
        # 내려받은 Node.js 는 풀기 전에 공개된 SHA-256 과 비교. 다르거나 확인할 수 없으면 풀지도 실행하지도 않음
        fn = providers._node_archive("v9.9.9")
        for sums, status, word in (("%s  %s\n" % ("a" * 64, fn), 200, "달라서"),       # 값이 다름 (끊기거나 바뀐 파일)
                                   ("%s  other-file.zip\n" % ("a" * 64), 200, "검증 정보"),   # 목록에 이 파일이 없음
                                   ("<html>login required</html>", 200, "검증 정보"),   # 목록 대신 엉뚱한 페이지
                                   ("", 404, "검증 정보")):                           # 목록을 받지 못함
            shutil.rmtree(providers.PORTABLE_NODE, ignore_errors=True)
            job, urls, runs = self._install_with_fake_download(sums, status)
            self.assertEqual(job.returncode, 1, (word, job.tail()))
            self.assertIn(word, job.status)
            self.assertTrue(job.status.startswith("실패"))
            self.assertTrue(urls[-1].endswith("/v9.9.9/SHASUMS256.txt"), urls)
            self.assertEqual(runs, [])                               # npm 은 실행되지 않음
            self.assertFalse(providers.PORTABLE_NODE.exists())       # 아무것도 풀지 않음
            self.assertFalse((settings.LOCAL_DIR / "node_tmp").exists())
        self.assertEqual(providers._listed_sha("%s *%s\n" % ("B" * 64, fn), fn), "b" * 64)    # '*파일' 표기와 대문자도 읽음
        self.assertIsNone(providers._listed_sha("zz  %s\n" % fn, fn))

    def test_install_job_with_real_http_download(self):
        # 진짜 requests 로 이 PC 안의 임시 서버에서 받기 (nodejs.org 에는 접속하지 않음): 조각조각 받는 길과 검증을 함께 확인
        import importlib.util
        if importlib.util.find_spec("requests") is None:
            self.skipTest("requests 없음")
        import hashlib
        import http.server
        import subprocess
        data = fake_node_archive(300000)
        fn = providers._node_archive("v9.9.9")
        files = {"/index.json": json.dumps([{"version": "v9.9.9", "lts": "Test"}]).encode(),
                 "/v9.9.9/" + fn: data,
                 "/v9.9.9/SHASUMS256.txt": ("%s  %s\n" % (hashlib.sha256(data).hexdigest(), fn)).encode()}
        hits = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                body = files.get(self.path)
                self.send_response(200 if body is not None else 404)
                self.send_header("Content-Length", str(len(body or b"")))
                self.end_headers()
                self.wfile.write(body or b"")

            def log_message(self, *a):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        runs = []
        saved = (providers.NODE_DIST, subprocess.run)
        providers.NODE_DIST = "http://127.0.0.1:%d" % server.server_address[1]
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1"
        subprocess.run = lambda args, **kw: (runs.append(args), types.SimpleNamespace(returncode=0, stdout="", stderr=""))[1]
        try:
            for tamper in (False, True):
                shutil.rmtree(providers.PORTABLE_NODE, ignore_errors=True)
                if tamper:      # 받는 도중에 내용이 바뀐 상황
                    files["/v9.9.9/" + fn] = data[:-1] + bytes([data[-1] ^ 1])
                job = providers.InstallJob("claude")
                for _ in range(400):
                    if not job.alive():
                        break
                    time.sleep(0.05)
                self.assertEqual(job.returncode, 1 if tamper else 0, job.tail())
                self.assertEqual(bool(providers.portable_npm()), not tamper)
                self.assertEqual(len(runs), 1)                       # 검증에 실패한 쪽은 npm 을 실행하지 않음
        finally:
            providers.NODE_DIST, subprocess.run = saved
            server.shutdown()
            server.server_close()
            shutil.rmtree(providers.PORTABLE_NODE, ignore_errors=True)
        self.assertEqual(hits[:3], ["/index.json", "/v9.9.9/" + fn, "/v9.9.9/SHASUMS256.txt"])

    def test_install_job_with_fake_download(self):
        job, urls, runs = self._install_with_fake_download()
        self.assertEqual(job.returncode, 0, job.tail())
        self.assertEqual(job.status, "설치 완료")
        self.assertIn("v9.9.9", urls[1])
        self.assertEqual(urls[2], "https://nodejs.org/dist/v9.9.9/SHASUMS256.txt")   # 같은 폴더의 검증 목록
        self.assertTrue(providers.portable_npm())
        self.assertEqual(Path(providers.portable_npm()).parent.parent if not providers.WIN else
                         Path(providers.portable_npm()).parent, providers.PORTABLE_NODE)
        self.assertEqual(providers.PORTABLE_NODE.parent, settings.LOCAL_DIR)     # 로밍되지 않는 폴더
        args = runs[0][0]
        self.assertEqual(args[1:], ["install", "-g", "@openai/codex"])
        self.assertEqual(runs[0][1].get("npm_config_cache"), str(providers.NPM_CACHE))
        self.assertEqual(runs[0][1].get("npm_config_audit"), "false")
        self.assertFalse(providers.NPM_CACHE.exists())           # 설치가 끝나면 캐시를 지움
        self.assertFalse((settings.LOCAL_DIR / "node_tmp").exists())
        shutil.rmtree(providers.PORTABLE_NODE, ignore_errors=True)

    def test_background_proc_cleanup_and_output(self):
        hit = threading.Event()
        bp = providers.BackgroundProc(PY + ["-c", "print('open https://example.com/login.'); print('끝')"],
                                      cleanup=hit.set)
        self.assertTrue(hit.wait(20))
        self.assertFalse(bp.alive())
        self.assertEqual(bp.returncode, 0)
        self.assertEqual(bp.url, "https://example.com/login")
        self.assertEqual(bp.status, "끝")
        self.assertIn("끝", bp.tail())
        bp.stop()       # 끝난 뒤에 불러도 예외 없음

    def test_login_url_prefers_the_sign_in_page_over_localhost(self):
        # codex login 은 자기 PC 의 임시 주소를 먼저 찍고 진짜 로그인 주소를 나중에 찍음 → 버튼은 로그인 주소를 열어야 함
        banner = ("print('Starting local login server on http://localhost:1455.')\n"
                  "print('If your browser did not open, navigate to this URL to authenticate:')\n"
                  "print()\n"
                  "print('\\x1b[94mhttps://auth.openai.com/oauth/authorize?client_id=x&redirect_uri=http%3A%2F%2Flocalhost%3A1455\\x1b[0m')\n"
                  "print('docs: https://example.com/help')\n")
        bp = providers.BackgroundProc(PY + ["-c", banner])
        self.assertTrue(wait_until(lambda: not bp.alive() and len(bp.lines) >= 4, 20))
        self.assertEqual(bp.url, "https://auth.openai.com/oauth/authorize?client_id=x&redirect_uri=http%3A%2F%2Flocalhost%3A1455")
        self.assertNotIn("\x1b", bp.tail())                      # 색 표시용 제어 문자는 줄에서도 뺌
        only_local = providers.BackgroundProc(PY + ["-c", "print('listening on http://127.0.0.1:1455/cb'); "
                                                          "print('also http://localhost:9/x')"])
        self.assertTrue(wait_until(lambda: not only_local.alive() and len(only_local.lines) >= 2, 20))
        self.assertEqual(only_local.url, "http://127.0.0.1:1455/cb")     # 바깥 주소가 없으면 처음 것 그대로

    def test_stop_returns_at_once_and_ends_the_whole_tree(self):
        # 설정 창이 화면 스레드에서 부름 → 기다리면 안 됨 (예전: taskkill 을 기다려 0.4~0.5초 멈춤). 손자까지 끝나야 함
        for tie in (True, False):
            bp = providers.BackgroundProc(PY + ["-c", TREE_CODE % 30], tie=tie)
            self.assertTrue(wait_until(lambda: bp.lines, 20), "자식이 뜨지 않음")
            child = int(bp.lines[0].split()[1])
            self.assertTrue(bp.alive() and pid_alive(child))
            self.assertIsNone(bp.returncode)
            t0 = time.perf_counter()
            bp.stop()
            took = time.perf_counter() - t0
            self.assertLess(took, 0.15, "stop() 이 기다림 (tie=%s)" % tie)
            self.assertTrue(wait_until(lambda: not bp.alive(), 5), "도우미가 끝나지 않음")
            self.assertTrue(wait_until(lambda: not pid_alive(child), 5), "손자 프로세스가 남음 (tie=%s)" % tie)
            self.assertIsNotNone(bp.returncode)                  # 끝난 뒤에는 종료 코드도 사실대로
            bp.stop()                                            # 두 번 불러도 됨

    def test_stop_after_login_helper_exited_leaves_what_it_started(self):
        # 로그인 도우미가 스스로 끝난 뒤의 stop(): 그 도우미가 띄운 것(사용자의 브라우저일 수 있음)은 건드리지 않음
        bp = providers.BackgroundProc(PY + ["-c", TREE_CODE % 0], tie=False)
        self.assertTrue(wait_until(lambda: bp.lines and not bp.alive(), 20))
        child = int(bp.lines[0].split()[1])
        bp.stop()
        time.sleep(0.8)
        try:
            self.assertTrue(pid_alive(child))
            self.assertEqual(bp.returncode, 0)
        finally:
            kill_pid(child)                                      # 테스트가 띄운 것 정리
        self.assertTrue(wait_until(lambda: not pid_alive(child), 5))

    @unittest.skipUnless(providers.WIN, "Windows: 브라우저가 도우미의 자손으로 뜨는 경우")
    def test_cancelling_a_login_leaves_the_browser_the_helper_opened(self):
        # 브라우저가 꺼져 있던 PC 에서 로그인 도우미가 브라우저를 엶 (도우미 → 잠깐 뜨는 실행기 → 브라우저).
        # 도우미가 아직 기다리는 중에 취소(stop)해도 그 브라우저는 그대로여야 함: 사용자가 그 사이 연 탭이 전부 들어 있음
        bp = providers.BackgroundProc(PY + [LOGIN_TREE_PY, "helper", "60"], tie=False)
        self.assertTrue(wait_until(lambda: bp.lines, 20), "도우미가 브라우저를 띄우지 않음")
        browser = int(bp.lines[0].split()[1])
        try:
            self.assertIsNone(getattr(bp.proc, "_tree", None))   # 로그인 도우미는 '자손까지 한 묶음' 으로 묶지 않음
            self.assertTrue(bp.alive() and pid_alive(browser))
            t0 = time.perf_counter()
            bp.stop()
            self.assertLess(time.perf_counter() - t0, 0.15)      # 화면 스레드에서 부르므로 기다리지 않음
            self.assertTrue(wait_until(lambda: not bp.alive(), 5), "도우미가 끝나지 않음")
            self.assertIsNotNone(bp.returncode)
            time.sleep(0.5)
            self.assertTrue(pid_alive(browser), "로그인을 취소했더니 브라우저까지 꺼짐")
        finally:
            kill_pid(browser)
        self.assertTrue(wait_until(lambda: not pid_alive(browser), 5))
        # 설치·로그아웃 같은 일반 도우미(tie=True)는 그런 자손까지 남김없이 끝냄 (숨은 프로세스가 남지 않게)
        bp = providers.BackgroundProc(PY + [LOGIN_TREE_PY, "helper", "60"])
        self.assertTrue(wait_until(lambda: bp.lines, 20))
        orphan = int(bp.lines[0].split()[1])
        try:
            bp.stop()
            self.assertTrue(wait_until(lambda: not bp.alive() and not pid_alive(orphan), 5), "자손이 남음")
        finally:
            kill_pid(orphan)

    def test_login_helper_stopped_on_the_way_out_does_not_outlive_the_program(self):
        # 로그인 도중에 펫을 끔: stop() 은 바로 돌아오고 곧이어 프로그램이 끝남. 그래도 도우미는 끝나 있어야 함
        # (끝내는 일을 맡은 스레드가 프로그램과 함께 사라져 버리면 도우미가 숨은 프로세스로 남음)
        import subprocess
        script = Path(SANDBOX) / "quit_sim.py"
        script.write_text(
            "import sys, time\nsys.dont_write_bytecode = True\nsys.path.insert(0, sys.argv[1])\nimport providers\n"
            "bp = providers.BackgroundProc([sys.executable, '-c', \"import time; print('up', flush=True); time.sleep(60)\"],"
            " tie=False)\n"
            "while not bp.lines:\n    time.sleep(0.02)\nprint('PID', bp.proc.pid, flush=True)\nbp.stop()\n", encoding="utf-8")
        p = subprocess.run(PY + [str(script), ROOT], capture_output=True, text=True, timeout=60, cwd=SANDBOX)
        line = next((ln for ln in p.stdout.splitlines() if ln.startswith("PID ")), None)
        self.assertIsNotNone(line, p.stderr[-2000:])
        helper = int(line.split()[1])
        try:
            self.assertTrue(wait_until(lambda: not pid_alive(helper), 3), "프로그램이 끝난 뒤에도 로그인 도우미가 남음")
        finally:
            kill_pid(helper)

    @unittest.skipUnless(providers.WIN, "Windows 전용 경로")
    def test_stop_without_job_uses_system_taskkill_off_thread(self):
        # 작업 개체를 못 만든 드문 경우: taskkill 을 전체 경로로, 다른 스레드에서 실행 (이름만 주면 펫 실행 파일 옆의 것이 실행될 수 있음)
        import subprocess
        tool = providers._sys_tool("taskkill.exe")
        self.assertTrue(os.path.isabs(tool))
        self.assertEqual(os.path.normcase(tool), os.path.normcase(
            os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "taskkill.exe")))
        bp = providers.BackgroundProc(PY + ["-c", "import time; print('up', flush=True); time.sleep(30)"])
        self.assertTrue(wait_until(lambda: bp.lines, 20))
        bp.proc._tree = None                                     # 묶지 못한 상황
        seen, gate = [], threading.Event()
        real = subprocess.run

        def slow_run(args, **kw):
            seen.append((list(args), threading.current_thread()))
            gate.wait(5)                                         # taskkill 이 오래 걸리는 상황
            return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        subprocess.run = slow_run
        try:
            t0 = time.perf_counter()
            bp.stop()
            self.assertLess(time.perf_counter() - t0, 0.15)      # 부른 쪽은 기다리지 않음
            self.assertTrue(wait_until(lambda: seen, 5))
            self.assertTrue(bp.alive())                          # 아직 안 끝났으면 살아 있다고 사실대로 알림
            gate.set()
            self.assertTrue(wait_until(lambda: not bp.alive(), 5))
        finally:
            gate.set()
            subprocess.run = real
        args, thread = seen[0]
        self.assertEqual(os.path.normcase(args[0]), os.path.normcase(tool))
        self.assertEqual(args[1:], ["/PID", str(bp.proc.pid), "/T", "/F"])
        self.assertIsNot(thread, threading.main_thread())
        src = Path(providers.__file__).read_text(encoding="utf-8")
        self.assertNotIn('["taskkill"', src)                     # 이름만으로 실행하는 곳이 없음
        self.assertNotIn("shutil.which(", src)                   # 현재 폴더부터 찾는 which 를 쓰지 않음

    def test_find_cmd_ignores_current_folder_exe_folder_and_relative_paths(self):
        # 다운로드 폴더에서 펫을 실행한 상황: 거기 놓인 claude.cmd / npm.cmd / node.exe 를 진짜 도구로 여기면 안 됨
        base = Path(SANDBOX) / "lookup"
        here, exedir, real = base / "downloads", base / "exedir", base / "real bin"
        names = ("claude.cmd", "npm.cmd", "node.exe") if providers.WIN else ("claude", "npm", "node")
        # here/npm: Windows 에서 %APPDATA%\npm 이 상대 경로 후보가 되는 상황 (다른 OS 에서는 'npm' 파일과 이름이 겹치므로 만들지 않음)
        for d in (here, exedir, real, here / "rel") + ((here / "npm",) if providers.WIN else ()):
            d.mkdir(parents=True, exist_ok=True)
            for n in names:
                (d / n).write_text("x", encoding="utf-8")
                os.chmod(d / n, 0o755)
        saved = (os.getcwd(), sys.executable, getattr(sys, "frozen", None), providers._npm_prefix)
        providers._npm_prefix = ""                               # 진짜 npm 을 실행해 전역 폴더를 묻지 않게
        try:
            os.chdir(here)
            sep = os.pathsep
            # 현재 폴더(전체 경로로 적힌 것 포함), '.', 상대 경로가 PATH 앞에 있어도 건너뛰고 진짜 폴더의 것을 씀
            os.environ["PATH"] = sep.join([".", "rel", str(here), "", str(real)])
            want = os.path.normcase(str(real / names[0]))
            self.assertEqual(os.path.normcase(providers.find_cmd("claude")), want)
            self.assertEqual(os.path.normcase(providers.npm_cmd()), os.path.normcase(str(real / names[1])))
            self.assertEqual(os.path.normcase(providers._which(names[2])), os.path.normcase(str(real / names[2])))
            self.assertTrue(os.path.isabs(providers.find_cmd("claude")))
            # 진짜가 없으면 '못 찾음' (현재 폴더의 것으로 대신하지 않음)
            os.environ["PATH"] = sep.join([".", "rel", str(here)])
            os.environ["APPDATA"] = ""                           # 값이 비면 후보가 상대 경로(npm\claude.cmd)가 됨 → 그것도 안 씀
            self.assertEqual(providers.find_cmd("claude"), "")
            self.assertEqual(providers._which(*names), "")
            self.assertEqual(providers.find_cmd("claude", names[0]), "")             # 상대 경로로 적힌 설정값도 안 따름
            self.assertEqual(providers.find_cmd("claude", str(real / names[0])), str(real / names[0]))   # 전체 경로 설정값은 따름
            if providers.WIN:
                # Node 관리 도구(Volta 등)는 npm.cmd 가 아니라 npm.exe 를 PATH 에 둠 → 그것도 npm 으로 알아봄
                # (못 알아보면 멀쩡한 npm 을 두고 포터블 Node 를 새로 내려받게 됨). 현재 폴더의 npm.exe 는 여전히 안 씀
                volta = base / "volta bin"
                volta.mkdir(exist_ok=True)
                for f in (volta / "npm.exe", volta / "node.exe", here / "npm.exe"):
                    f.write_text("x", encoding="utf-8")
                os.environ["PATH"] = sep.join([".", str(here), str(volta)])
                self.assertEqual(os.path.normcase(providers.npm_cmd()), os.path.normcase(str(volta / "npm.exe")))
                self.assertTrue(providers.has_node())
                os.environ["PATH"] = sep.join([str(volta), str(real)])           # 둘 다 있으면 예전처럼 npm.cmd 가 우선
                self.assertEqual(os.path.normcase(providers.npm_cmd()), os.path.normcase(str(real / "npm.cmd")))
                os.environ["PATH"] = sep.join([".", str(here)])
                self.assertFalse(providers.has_node())
            # 한 파일 exe 로 실행 중: 실행 파일이 놓인 폴더는 PATH 에 있어도 안 봄
            os.chdir(base)
            sys.frozen, sys.executable = True, str(exedir / "Mochi.exe")
            os.environ["PATH"] = sep.join([str(exedir), str(real)])
            self.assertEqual(os.path.normcase(providers.find_cmd("claude")), want)
            os.environ["PATH"] = str(exedir)
            self.assertEqual(providers.find_cmd("claude"), "")
            self.assertFalse(providers._trusted(str(exedir / names[0])))
            self.assertTrue(providers._trusted(str(real / names[0])))
            self.assertFalse(providers._trusted(names[0]))
        finally:
            os.chdir(saved[0])
            sys.executable = saved[1]
            if saved[2] is None:
                if hasattr(sys, "frozen"):
                    del sys.frozen
            else:
                sys.frozen = saved[2]
            providers._npm_prefix = saved[3]
            os.environ["APPDATA"] = SANDBOX

    def test_launch_never_points_into_the_current_folder(self):
        # CLI 가 설치되어 있지 않을 때 launch() 가 '현재 폴더' 기준으로 node_modules / node.exe 를 집으면 안 됨
        # (펫은 현재 폴더를 사용자 홈으로 옮기는데, 거기서 npm install 을 한 적이 있으면 바로 그런 폴더가 있음)
        import subprocess
        base = Path(SANDBOX) / "launch"
        here, real = base / "home", base / "real bin"
        tree = ("node_modules/@anthropic-ai/claude-code/bin/claude.exe", "node_modules/@anthropic-ai/claude-code/cli.js",
                "node_modules/@openai/codex/bin/codex.js", "node.exe")
        shims = ("claude.cmd", "codex.cmd") if providers.WIN else ("claude", "codex")
        for d in (here, real):
            for rel in tree + shims:
                (d / rel).parent.mkdir(parents=True, exist_ok=True)
                (d / rel).write_text("x", encoding="utf-8")
                os.chmod(d / rel, 0o755)
        cfg = make_cfg("claude_cli")
        saved = (os.getcwd(), providers._npm_prefix, {cls: (cls.__dict__["cmd"], cls.__dict__["launch"]) for cls in REAL_LOOKUP},
                 providers._unix_dirs)
        providers._npm_prefix = ""                               # 진짜 npm 을 실행해 전역 폴더를 묻지 않게
        providers._unix_dirs = lambda: []                        # (macOS / Linux) 이 컴퓨터에 진짜로 깔린 CLI 를 찾지 않게
        for cls, (cmd, launch) in REAL_LOOKUP.items():           # 이 테스트만 진짜 찾기 함수로
            cls.cmd, cls.launch = staticmethod(cmd), staticmethod(launch)
        try:
            os.chdir(here)
            os.environ["PATH"] = os.pathsep.join([".", str(here)])               # 어디에도 설치되어 있지 않음
            for cls in REAL_LOOKUP:
                self.assertEqual(cls.cmd(cfg), "")
                self.assertEqual(cls.launch(cfg), [""], cls.__name__)            # 현재 폴더의 것을 돌려주지 않음
                with self.assertRaises(OSError):                                 # 그대로 실행하면 그냥 실패 (다른 것이 실행되지 않음)
                    subprocess.run(cls.launch(cfg) + ["--version"], capture_output=True, timeout=20)
                with self.assertRaises(FileNotFoundError):
                    cls(cfg)._launch()
            for bad in ("", None, shims[1], os.path.join("sub", shims[1])):      # 전체 경로가 아니면 옆 폴더를 뒤지지 않음
                self.assertIsNone(providers.node_launch(bad, "@openai/codex", "bin/codex.js"), bad)
            os.environ["PATH"] = str(real)                                       # 제대로 설치된 경우: 전부 전체 경로
            for cls in REAL_LOOKUP:
                got = cls.launch(cfg)
                self.assertTrue(all(os.path.isabs(x) and os.path.normcase(x).startswith(os.path.normcase(str(real)))
                                    for x in got), got)
            if providers.WIN:
                self.assertEqual(providers.ClaudeCLI.launch(cfg), [str(real / tree[0])])
                self.assertEqual(providers.CodexCLI.launch(cfg), [str(real / "node.exe"), str(real / tree[2])])
                # 설정에 현재 폴더의 CLI 를 직접 적어둔 경우: 그 CLI 는 쓰되, 옆에 놓인 node.exe 는 믿지 않고 PATH 의 것을 씀
                cfg["ai"]["codex_cmd"] = str(here / "codex.cmd")
                got = providers.CodexCLI.launch(cfg)
                self.assertEqual([os.path.normcase(x) for x in got],
                                 [os.path.normcase(str(real / "node.exe")), os.path.normcase(str(here / tree[2]))])
        finally:
            os.chdir(saved[0])
            providers._npm_prefix, providers._unix_dirs = saved[1], saved[3]
            for cls, (cmd, launch) in saved[2].items():
                cls.cmd, cls.launch = cmd, launch

    def test_environment_builders_drop_other_ai_accounts(self):
        # 사용자의 셸에 회사 계정 토큰·다른 API 주소가 있어도 펫이 띄우는 프로세스에는 전해지지 않음. 프록시·인증서 값은 그대로
        os.environ.update(VENDOR_ENV)
        os.environ.update(KEEP_ENV)
        for label, env in (("clean", providers.clean_env()), ("node", providers.node_env()), ("npm", providers._npm_env()),
                           ("claude", providers.ClaudeCLI.env()), ("codex", providers.CodexCLI.env())):
            extra = {"claude": ["CLAUDE_CONFIG_DIR"], "codex": ["CODEX_HOME"]}.get(label, [])
            self.assertEqual(vendor_names(env), sorted(list(KEEP_VENDOR) + extra), label)
            for k, v in KEEP_ENV.items():       # 회사 프록시·인증서 값은 AI 회사 접두어가 붙은 것까지 그대로
                self.assertEqual(env.get(k), v, (label, k))
        self.assertEqual(providers.ClaudeCLI.env()["CLAUDE_CONFIG_DIR"], str(providers.CLAUDE_HOME))
        self.assertEqual(providers.CodexCLI.env()["CODEX_HOME"], str(providers.CODEX_HOME))     # 셸의 CODEX_HOME 이 아니라 펫 전용
        self.assertTrue(providers.CODEX_HOME.is_dir())           # 이 폴더가 없으면 Codex 가 시작하지 않음
        self.assertEqual(providers.clean_env({"openai_api_key": "k", "Path": "p"}), dict(
            {"Path": "p"}, **({"NoDefaultCurrentDirectoryInExePath": "1"} if providers.WIN else {})))
        # 로그인·로그아웃·설치용 프로세스: 넘겨준 환경에서 뺀 값이 os.environ 에서 되살아나지 않아야 함
        dump = "import json, os; print(json.dumps(dict(os.environ)))"
        for env in (providers.ClaudeCLI.env(), providers.CodexCLI.env(), providers._npm_env(), None, {"MOCHI_EXTRA": "1"}):
            bp = providers.BackgroundProc(PY + ["-c", dump], env=env)
            self.assertTrue(wait_until(lambda: not bp.alive() and bp.lines, 20))
            seen = json.loads(bp.lines[-1])
            allowed = set(KEEP_VENDOR) | {"CLAUDE_CONFIG_DIR", "CODEX_HOME"}
            self.assertLessEqual(set(vendor_names(seen)), allowed, vendor_names(seen))
            if "CODEX_HOME" in seen:
                self.assertEqual(seen["CODEX_HOME"], str(providers.CODEX_HOME))
            for k, v in KEEP_ENV.items():
                self.assertEqual(seen.get(k), v, k)
            if env == {"MOCHI_EXTRA": "1"}:
                self.assertEqual(seen.get("MOCHI_EXTRA"), "1")   # 일부만 넘겨도 기본 환경 위에 얹힘
        self.assertEqual(os.environ["CLAUDE_CODE_OAUTH_TOKEN"], "work-token")    # 이 프로세스의 환경은 바꾸지 않음

    def test_clear_sessions(self):
        old = time.time() - 30 * 86400
        gone, keep = [], []
        for root in (providers.CLAUDE_HOME / "projects", providers.CODEX_HOME / "sessions"):
            for sub in ("p1", os.path.join("2026", "11", "28"), os.path.join("p1", "memory")):
                d = root / sub
                d.mkdir(parents=True, exist_ok=True)
                for name in ("new.jsonl", "old.jsonl", "notes.md"):
                    f = d / name
                    f.write_text("x", encoding="utf-8")
                    if name.startswith("old"):
                        os.utime(f, (old, old))
                    gone.append(f)
        # 두 폴더 밖이지만 대화 내용이 든 파일: Codex 의 상태 DB(-wal/-shm 포함)와 두 CLI 의 입력 기록 → 같이 지움
        for f in (providers.CODEX_HOME / "thread_history_1.sqlite", providers.CODEX_HOME / "thread_history_1.sqlite-wal",
                  providers.CODEX_HOME / "thread_history_1.sqlite-shm", providers.CODEX_HOME / "state_5.sqlite",
                  providers.CODEX_HOME / "history.jsonl", providers.CLAUDE_HOME / "history.jsonl"):
            f.write_text("x", encoding="utf-8")
            gone.append(f)
        for f in (providers.CLAUDE_HOME / ".credentials.json", providers.CLAUDE_HOME / "old.jsonl",
                  providers.CLAUDE_HOME / ".claude.json", providers.CLAUDE_HOME / "other.sqlite",
                  providers.CODEX_HOME / "auth.json", providers.CODEX_HOME / "config.toml",
                  providers.CODEX_HOME / "models_cache.json", providers.CODEX_HOME / "notes.sqlite.txt",
                  settings.DATA_DIR / "chat_log.jsonl", settings.DATA_DIR / "settings.json"):
            f.write_text("x", encoding="utf-8")
            keep.append(f)
        # 두 폴더 안에 놓인 링크는 따라 들어가지 않음: 링크만 지우고, 가리키는 곳(바깥)의 파일은 그대로
        outside = Path(SANDBOX) / "outside-data"
        outside.mkdir(exist_ok=True)
        (outside / "precious.jsonl").write_text("x", encoding="utf-8")
        link = providers.CLAUDE_HOME / "projects" / "link"
        try:
            if providers.WIN:
                import _winapi
                _winapi.CreateJunction(str(outside), str(link))
            else:
                os.symlink(outside, link)
        except Exception:
            link = None
        n = providers.clear_sessions()
        self.assertEqual(n, len(gone))
        self.assertTrue(all(not f.exists() for f in gone))
        self.assertTrue(all(f.exists() for f in keep))                       # 로그인 정보와 다른 파일은 그대로
        self.assertTrue((outside / "precious.jsonl").exists())
        if link is not None:
            self.assertFalse(os.path.lexists(link))
        for root in (providers.CLAUDE_HOME / "projects", providers.CODEX_HOME / "sessions"):
            self.assertEqual(list(root.iterdir()), [])                       # 빈 폴더도 정리, 뿌리 폴더는 남김
        self.assertEqual(providers.clear_sessions(), 0)
        shutil.rmtree(providers.CLAUDE_HOME / "projects")
        shutil.rmtree(providers.CODEX_HOME / "sessions")
        self.assertEqual(providers.clear_sessions(), 0)                      # 폴더가 없어도 예외 없음
        for f in keep:
            f.unlink()

    @unittest.skipUnless(providers.WIN, "열려 있는 파일을 못 지우는 건 Windows 뿐")
    def test_clear_sessions_does_not_wait_for_a_file_in_use_and_retries_later(self):
        d = providers.CLAUDE_HOME / "projects" / "busy"
        d.mkdir(parents=True, exist_ok=True)
        (d / "done.jsonl").write_text("x", encoding="utf-8")
        held = open(d / "live.jsonl", "w", encoding="utf-8")     # 방금 끝낸 CLI 가 아직 쥐고 있는 파일
        try:
            t0 = time.perf_counter()
            self.assertEqual(providers.clear_sessions(), 1)      # 예외 없이, 지운 것만 셈
            self.assertLess(time.perf_counter() - t0, 0.5)       # 기다리지 않음
            self.assertTrue((d / "live.jsonl").exists())
        finally:
            held.close()
        self.assertTrue(wait_until(lambda: not d.exists(), 6), "뒤에서 다시 지우지 않음")
        time.sleep(0.3)                                          # 뒤에서 도는 정리가 완전히 끝난 뒤 다음 테스트로

    @unittest.skipUnless(providers.WIN, "열려 있는 파일을 못 지우는 건 Windows 뿐")
    def test_clear_sessions_leaves_a_database_whole_while_it_is_in_use(self):
        # CLI 가 아직 쓰는 DB: 딸린 파일(-wal)이 안 지워지면 본체도 그대로 둠 (본체만 사라지면 남은 -wal 이 새 DB 에 섞임). 나중에 다시 지움
        providers.CODEX_HOME.mkdir(parents=True, exist_ok=True)
        db = providers.CODEX_HOME / "state_5.sqlite"
        db.write_text("x", encoding="utf-8")
        (providers.CODEX_HOME / "state_5.sqlite-shm").write_text("x", encoding="utf-8")
        held = open(str(db) + "-wal", "w", encoding="utf-8")
        try:
            self.assertEqual(providers.clear_sessions(), 0)
            self.assertTrue(db.exists())
            self.assertTrue((providers.CODEX_HOME / "state_5.sqlite-shm").exists())
        finally:
            held.close()
        self.assertTrue(wait_until(lambda: not db.exists() and not Path(str(db) + "-wal").exists(), 6), "뒤에서 다시 지우지 않음")
        self.assertFalse((providers.CODEX_HOME / "state_5.sqlite-shm").exists())
        time.sleep(0.3)

    def test_end_kills_grandchildren_and_never_blocks(self):
        # 자식이 띄운 자식(파이프를 물려받음)까지 끝나야 출력 파이프가 닫힘. 바로 아래 자식만 끝내면 30초 뒤에야 닫힘
        import subprocess
        code = ("import subprocess, sys, time\n"
                "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
                "print('ready', flush=True)\ntime.sleep(30)\n")
        p = subprocess.Popen([sys.executable, "-B", "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             text=True, creationflags=providers.NO_WINDOW, **providers._GROUP_KW)
        providers.proc.tie(p)
        providers._own_tree(p)
        self.assertEqual(p.stdout.readline().strip(), "ready")
        eof = threading.Event()
        threading.Thread(target=lambda: (p.stdout.read(), eof.set()), daemon=True).start()
        t0 = time.time()
        providers._end(p)
        self.assertLess(time.time() - t0, 0.5)
        self.assertTrue(eof.wait(5), "자손이 살아남아 파이프를 쥐고 있음")
        p.wait(5)
        providers._end(p)                                        # 끝난 뒤에 또 불러도 예외 없음
        p.stdout.close()

    def test_friendly(self):
        b = self.brain("claude_api")
        self.assertEqual(b.friendly(providers.Cancelled()), providers.CANCEL_TEXT)
        self.assertIn("오래", b.friendly(providers.TurnTimeout("응답 시간 초과")))
        self.assertIn("못 찾", b.friendly(FileNotFoundError("claude")))
        self.assertIn("한도", b.friendly(providers.ProviderError("You've hit your session limit · resets 3pm")))
        self.assertIn("로그인", b.friendly(RuntimeError("Not logged in · Please run /login")))
        self.assertIn("바빠", b.friendly(RuntimeError("Error code: 429 rate_limit_error")))
        self.assertIn("머리", b.friendly(RuntimeError("could not generate integrated answer")))     # 'rate' 만으로 오해하지 않음

    def test_friendly_reads_status_codes_only_as_codes(self):
        b = self.brain("claude_api")
        # 포트 번호·개수·id 속에 우연히 든 401 / 429 / 529 는 로그인·혼잡 문제가 아님 (로그인 문구가 뜨면 펫이 AI 연결을 끊긴 것으로 봄)
        for text in ("세션이 끊어졌어: connect ECONNREFUSED 127.0.0.1:54010", "prompt is too long: 214013 tokens > 200000",
                     "request req_011CS4290abc failed", "item 15290 not found", "build 1.401.2 crashed"):
            self.assertIn("머리", b.friendly(providers.SessionLost(text)), text)
        for text in ("Error code: 401 - invalid x-api-key", "HTTP 401", 'upstream said {"status":401}', "(401) denied"):
            self.assertIn("로그인", b.friendly(RuntimeError(text)), text)
        for text in ("Error code: 429 - slow down", "Error code: 529 - {'type': 'overloaded_error'}", "status 529."):
            self.assertIn("바빠", b.friendly(RuntimeError(text)), text)
        # 잔액이 없는 건 기다려도 안 풀림 → 결제를 확인하라고 알리고, 이유를 잘리지 않게 보여줌
        credit = ("Error code: 400 - {'type': 'error', 'error': {'type': 'invalid_request_error', 'message': "
                  "'Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing.'}}")
        msg = b.friendly(RuntimeError(credit))
        self.assertIn("잔액", msg)
        self.assertIn("Your credit balance is too low", msg)
        self.assertNotIn("다시 물어봐", msg)
        self.assertNotIn("로그인이 필요", msg)
        quota = ('Error code: 429 - {"error": {"message": "You exceeded your current quota, please check your plan '
                 'and billing details.", "type": "insufficient_quota"}}')
        self.assertIn("잔액", b.friendly(RuntimeError(quota)))
        self.assertIn("You exceeded your current quota", b.friendly(RuntimeError(quota)))
        self.assertIn("한도", b.friendly(providers.ProviderError("usage limit reached")))     # 구독 한도는 예전 그대로


# ================================================================== macOS 준비 (꾸며낸 환경에서 확인)
class MacReadinessTest(Base):
    def test_simulated_macos(self):
        import subprocess
        box = Path(SANDBOX) / "mac home"
        box.mkdir(exist_ok=True)
        script = Path(SANDBOX) / "darwin_sim.py"
        script.write_text(DARWIN_SIM, encoding="utf-8")
        env = dict(os.environ, HOME=str(box), USERPROFILE=str(box), APPDATA=str(box), LOCALAPPDATA=str(box))
        env.pop("XDG_CONFIG_HOME", None)
        p = subprocess.run(PY + [str(script), ROOT], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env=env, timeout=120, cwd=SANDBOX)
        line = next((ln for ln in p.stdout.splitlines() if ln.startswith("RESULT ")), None)
        self.assertIsNotNone(line, (p.stdout[-1500:], p.stderr[-3000:]))
        r = json.loads(line[7:])
        # 기본: Windows 전용 설정이 꺼져 있고, 포터블 Node 는 bin/ 아래
        self.assertEqual((r["win"], r["group_kw"], r["no_window"]), (False, {"start_new_session": True}, 0))
        self.assertEqual(r["npm_names"], ["npm"])
        self.assertEqual(Path(r["node_bin"]), Path(r["portable"]) / "bin")
        self.assertIn("Library", Path(r["portable"]).parts)      # ~/Library/Application Support/Mochi/node
        # 앱의 짧은 PATH 로도 흔한 설치 위치에서 CLI 를 찾음
        for want in ("/opt/homebrew/bin", "/usr/local/bin"):
            self.assertIn(want, r["unix_dirs"])
        for tail in (".npm-global/bin", ".local/bin", ".claude/local", "node/bin"):
            self.assertTrue(any(d.endswith(tail) for d in r["unix_dirs"]), tail)
        self.assertEqual(r["none"], "")
        for label, (ok, got) in r["found"].items():
            self.assertTrue(ok, (label, got))
            self.assertFalse(got.endswith((".cmd", ".exe")), got)
        self.assertTrue(r["launch_is_cmd"])                      # 찾은 실행 파일을 그대로 실행 (.cmd / node.exe 우회 없음)
        self.assertEqual(len(r["launch"]), 1)
        self.assertIn(os.path.normcase(r["npm_dir"]), [os.path.normcase(d) for d in r["env_path"]])   # 'env node' 가 node 를 찾게
        self.assertFalse(r["no_curdir_var"])
        # 설치: 기종에 맞는 묶음 파일, 검증, bin/node · bin/npm 에 실행 권한, 펫 전용 폴더에 설치
        self.assertEqual(r["archives"], {"arm64": "node-v9.9.9-darwin-arm64.tar.gz", "x86_64": "node-v9.9.9-darwin-x64.tar.gz"})
        self.assertEqual((r["job_type"], r["job_rc"]), ("InstallJob", 0), r["job_tail"])
        self.assertTrue(r["urls"][1].endswith("/v9.9.9/node-v9.9.9-darwin-arm64.tar.gz"))
        self.assertTrue(r["urls"][2].endswith("/v9.9.9/SHASUMS256.txt"))
        self.assertEqual(Path(r["portable_npm"]), Path(r["portable"]) / "bin" / "npm")
        self.assertEqual(r["chmods"], [["node", 0o111], ["npm", 0o111]])
        run = r["runs"][0]
        self.assertEqual(run["args"][1:], ["install", "-g", "@openai/codex"])
        self.assertEqual(Path(run["args"][0]), Path(r["portable"]) / "bin" / "npm")
        self.assertEqual((run["flags"], run["prefix"]), (0, r["portable"]))
        self.assertEqual(Path(run["path0"]), Path(r["portable"]) / "bin")
        # 로그인 도우미: 콘솔·창 관련 Windows 옵션 없이 뜨고, 끝낼 때 taskkill 이 아니라 프로세스 묶음에 신호를 보냄
        self.assertTrue(r["tree_marker"] and r["stopped"])
        self.assertEqual(r["killpg"], [[r["bp_pid"], 9]])
        self.assertFalse(r["job_api_loaded"])                    # Windows 작업 개체 API 를 건드리지 않음
        self.assertEqual(len(r["spawned"]), 1)
        for s in r["spawned"]:
            self.assertEqual((s["creationflags"], s["session"]), (0, True), s)
            self.assertFalse(any("taskkill" in a.lower() or a.lower().endswith(".cmd") for a in s["args"]), s)


# ================================================================== Claude CLI (가짜 CLI)
class ClaudeCLITest(Base):
    def test_chat_flags_and_answer(self):
        b = self.brain("claude_cli", claude_model="claude-opus-5-5")     # API용 모델 설정은 CLI 에서 무시
        c = ask(b, "안녕")
        self.assertFalse(c.error, c.answer)
        self.assertEqual(c.answer, "답1:안녕")
        self.assertEqual(c.deltas, ["안", "녕"])
        self.assertEqual(c.calls, 1)
        self.assertIs(c.busy_at_done, False)                     # done 이 불릴 땐 이미 busy 가 내려가 있음
        self.assertFalse(b.busy)
        runs = launches()
        self.assertEqual(len(runs), 1)
        a = runs[0]["argv"]
        self.assertEqual(flag(a, "--model"), "sonnet")
        self.assertEqual(flag(a, "--effort"), "medium")
        self.assertEqual(flag(a, "--tools"), "WebSearch,WebFetch")
        self.assertEqual(flag(a, "--allowedTools"), "WebSearch,WebFetch")
        self.assertIn("--strict-mcp-config", a)
        self.assertIn("--disable-slash-commands", a)
        self.assertEqual(flag(a, "--input-format"), "stream-json")
        self.assertNotIn("--resume", a)
        self.assertNotIn("claude-opus-5-5", a)
        persona = Path(flag(a, "--system-prompt-file"))
        self.assertEqual(persona, settings.WORK_DIR / "persona.md")
        self.assertIn("모찌", persona.read_text(encoding="utf-8"))
        self.assertFalse((settings.WORK_DIR / "CLAUDE.md").exists())
        self.assertEqual(same_path(runs[0]["cwd"]), same_path(settings.WORK_DIR))
        self.assertEqual(runs[0]["mcp"], "false")
        self.assertTrue(b.session.startswith("sess-"))

    def test_cli_children_never_see_other_ai_accounts(self):
        # 셸에 회사 계정 토큰·다른 API 주소가 있어도 대화·단발·대비책 프로세스 어디에도 전해지지 않음 (펫 전용 폴더 값만)
        os.environ.update(VENDOR_ENV)
        os.environ.update(KEEP_ENV)
        b = self.brain("claude_cli")
        self.assertEqual(ask(b, "하나").answer, "답1:하나")
        self.assertEqual(ask(b, "DIE 둘").answer, "단발:DIE 둘")
        self.assertEqual(b.oneshot("추출"), "단발:추출")
        runs = launches()
        self.assertEqual(len(runs), 3)
        for r in runs:
            self.assertEqual(seen_vendor(r), ["CLAUDE_CONFIG_DIR"], r["argv"][:3])
            self.assertLessEqual(set(KEEP_VENDOR), set(r["vendor"]))     # 회사 프록시·인증서 설정은 그대로 전해짐
        os.remove(LOG)
        b = self.brain("codex_cli")
        self.assertEqual(ask(b, "하나").answer, "답1:하나")
        self.assertEqual(ask(b, "DIE 둘").answer, "단발:DIE 둘")
        self.assertEqual(b.oneshot("추출"), "단발:추출")
        runs = launches("codex")
        self.assertEqual(len(runs), 3)
        for r in runs:
            self.assertEqual(seen_vendor(r), ["CODEX_HOME"], r["argv"][:3])

    def test_speed_presets(self):
        for speed, model, effort in (("fast", "haiku", "low"), ("smart", "opus", "medium"), ("이상한값", "sonnet", "medium")):
            os.remove(LOG) if os.path.exists(LOG) else None
            b = self.brain("claude_cli", speed=speed)
            self.assertFalse(ask(b, "hi").error)
            a = launches()[0]["argv"]
            self.assertEqual((flag(a, "--model"), flag(a, "--effort")), (model, effort))
            b.close()

    def test_callable_context_runs_in_worker_and_busy_is_immediate(self):
        b = self.brain("claude_cli")
        seen, gate = {}, threading.Event()

        def ctx():
            seen["thread"] = threading.current_thread()
            seen["busy"] = b.busy
            gate.wait(10)
            return "지금은 테스트 중"

        c = Catch()
        self.assertTrue(c.ask(b, "첫째", ctx))
        self.assertTrue(b.busy)                                  # ask 가 반환될 때 이미 busy
        self.assertFalse(b.ask("둘째", "x", lambda a, e: None))     # 답하는 중엔 거절
        gate.set()
        c.wait()
        self.assertEqual(c.answer, "답1:첫째")
        self.assertIsNot(seen["thread"], threading.main_thread())
        self.assertTrue(seen["busy"])
        self.assertIsNot(c.thread, threading.main_thread())

    def test_status_words(self):
        b = self.brain("claude_cli")
        c = ask(b, "SEARCH 날씨")
        self.assertEqual(c.statuses, ["생각 중", "웹에서 찾는 중", "페이지 읽는 중"])
        b.ask("상태 콜백 없이도", "x", c.done)                        # on_delta / on_status 는 생략 가능
        c.ev.clear()
        c.wait()

    def test_persistent_process_is_reused_and_resumed_after_close(self):
        b = self.brain("claude_cli")
        self.assertEqual(ask(b, "하나").answer, "답1:하나")
        self.assertEqual(ask(b, "둘").answer, "답2:둘")           # 같은 프로세스가 두 번째 질문도 받음
        self.assertEqual(len(launches()), 1)
        sid = b.session
        t = threading.Thread(target=b.close)                    # 다른 스레드에서 닫아도 됨
        t.start()
        t.join(5)
        self.assertIsNone(b.proc)
        self.assertEqual(ask(b, "셋").answer, "답1:셋")
        runs = launches()
        self.assertEqual(len(runs), 2)
        self.assertEqual(flag(runs[1]["argv"], "--resume"), sid)     # 같은 대화로 이어감
        self.assertEqual(b.session, sid)

    def test_model_error_surfaces_at_once_without_fallback(self):
        b = self.brain("claude_cli")
        c = ask(b, "LIMIT")
        self.assertTrue(c.error)
        self.assertIn("한도", c.answer)
        self.assertEqual(len(launches()), 1)                     # 단발 재시도 없음
        self.assertIsNotNone(b.proc)                             # 세션은 멀쩡하니 그대로
        self.assertEqual(ask(b, "다시").answer, "답2:다시")
        self.assertEqual(len(launches()), 1)

    def test_fallback_only_when_session_died(self):
        b = self.brain("claude_cli")
        self.assertEqual(ask(b, "하나").answer, "답1:하나")
        sid = b.session
        c = ask(b, "DIE 둘")
        self.assertFalse(c.error, c.answer)
        self.assertEqual(c.answer, "단발:DIE 둘")
        runs = launches()
        self.assertEqual(len(runs), 2)
        one = runs[1]["argv"]
        self.assertEqual(flag(one, "--output-format"), "json")
        self.assertNotIn("--input-format", one)
        self.assertEqual(flag(one, "--resume"), sid)
        self.assertEqual(flag(one, "--model"), "sonnet")         # 대화의 대비책은 대화용 설정 그대로
        self.assertNotIn("--no-session-persistence", one)
        self.assertEqual(ask(b, "셋").answer, "답1:셋")           # 다음 질문은 다시 상주 세션으로
        self.assertEqual(flag(launches()[2]["argv"], "--input-format"), "stream-json")

    def test_cancel(self):
        b = self.brain("claude_cli")
        self.assertFalse(b.cancel())                             # 진행 중인 게 없으면 False
        self.assertEqual(ask(b, "하나").answer, "답1:하나")
        sid = b.session
        c = Catch()
        self.assertTrue(c.ask(b, "HANG"))
        time.sleep(0.5)
        t0 = time.time()
        self.assertTrue(b.cancel())
        c.wait(3)
        self.assertLess(time.time() - t0, 2.0)
        self.assertTrue(c.error)
        self.assertEqual(c.answer, providers.CANCEL_TEXT)
        self.assertFalse(b.busy)
        time.sleep(providers.CANCEL_GRACE + 0.5)
        self.assertEqual(c.calls, 1)                             # 보증 타이머가 한 번 더 부르지 않음
        self.assertEqual(len(launches()), 1)                     # 중지된 턴은 단발 재시도도 없음
        self.assertEqual(ask(b, "둘").answer, "답1:둘")           # 다음 질문은 새 프로세스로 (같은 대화)
        self.assertEqual(flag(launches()[1]["argv"], "--resume"), sid)

    def test_cancel_while_context_is_being_built(self):
        b = self.brain("claude_cli")
        gate = threading.Event()
        c = Catch()
        self.assertTrue(c.ask(b, "질문", lambda: gate.wait(10) and "늦은 상황"))
        self.assertTrue(b.cancel())
        c.wait(3)                                                # 작업 스레드가 막혀 있어도 2초 안에 끝남
        self.assertEqual((c.answer, c.error), (providers.CANCEL_TEXT, True))
        self.assertFalse(b.busy)
        gate.set()
        time.sleep(0.5)
        self.assertEqual(launches(), [])                         # 중지된 질문은 보내지지 않음
        self.assertEqual(ask(b, "다음").answer, "답1:다음")

    def test_cancel_and_close_do_not_block_while_prompt_is_being_written(self):
        # CLI 가 아직 뜨는 중이라 입력을 읽지 않으면 긴 질문(파이프 용량 초과)은 쓰기가 멈춰 있음.
        # 그때 중지/닫기를 눌러도 부른 쪽(화면 스레드)이 멈추지 않고, 2초 안에 턴이 끝나야 함
        for how in ("cancel", "close"):
            os.environ["FAKE_BOOT"] = "30"
            b = self.brain("claude_cli")
            c = Catch()
            self.assertTrue(c.ask(b, "안녕", "기억: " + "가" * 20000))
            time.sleep(1.0)                                      # 작업 스레드는 쓰기에서 멈춰 있음
            self.assertFalse(c.ev.is_set())
            t0 = time.time()
            if how == "cancel":
                self.assertTrue(b.cancel())
            else:
                b.close()
            self.assertLess(time.time() - t0, 0.5, how)          # 부른 쪽은 바로 돌아옴
            c.wait(3)
            self.assertLess(time.time() - t0, 2.0, how)
            self.assertEqual((c.answer, c.error), (providers.CANCEL_TEXT, True))
            self.assertFalse(b.busy)
            self.assertEqual(len(launches()), 1)                 # 단발 재시도 없음
            del os.environ["FAKE_BOOT"]
            self.assertEqual(ask(b, "다음").answer, "답1:다음")     # 잠금이 풀려 있어서 다음 질문이 바로 됨
            b.close()
            os.remove(LOG)

    def test_write_to_cli_that_never_reads_times_out(self):
        providers.IDLE_LIMIT = 0.8
        os.environ["FAKE_BOOT"] = "30"
        b = self.brain("claude_cli")
        t0 = time.time()
        c = ask(b, "안녕", "기억: " + "가" * 20000)
        self.assertLess(time.time() - t0, 5)
        self.assertTrue(c.error)
        self.assertIn("오래", c.answer)
        self.assertEqual(len(launches()), 1)                     # 시간 초과는 단발 재시도 없음
        self.assertIsNone(b.proc)
        self.assertFalse(b.busy)

    def test_oneshot_to_cli_that_never_reads_times_out(self):
        providers.ONESHOT_LIMIT = 1.0
        os.environ["FAKE_BOOT"] = "30"
        b = self.brain("claude_cli")
        t0 = time.time()
        with self.assertRaises(providers.TurnTimeout):
            b.oneshot("가" * 20000)
        self.assertLess(time.time() - t0, 4)

    def test_close_during_turn_ends_it_without_fallback(self):
        b = self.brain("claude_cli")
        c = Catch()
        self.assertTrue(c.ask(b, "HANG"))
        time.sleep(0.5)
        b.close()
        c.wait(3)
        self.assertTrue(c.error)
        self.assertEqual(len(launches()), 1)

    def test_idle_timeout(self):
        providers.IDLE_LIMIT = 0.6
        b = self.brain("claude_cli")
        t0 = time.time()
        c = ask(b, "HANG")
        self.assertLess(time.time() - t0, 5)
        self.assertTrue(c.error)
        self.assertIn("오래", c.answer)
        self.assertEqual(len(launches()), 1)                     # 시간 초과도 단발 재시도 없음
        self.assertIsNone(b.proc)

    def test_warm_starts_exactly_one_process(self):
        b = self.brain("claude_cli")
        for _ in range(3):
            b.warm()
        c = ask(b, "안녕")
        b.warm()                                                 # 이미 떠 있으면 아무 일도 없음
        time.sleep(0.5)
        self.assertEqual(c.answer, "답1:안녕")
        self.assertEqual(len(launches()), 1)

    def test_warm_never_raises_and_close_wins(self):
        orig = providers.ClaudeCLI.__dict__["cmd"]
        providers.ClaudeCLI.cmd = staticmethod(lambda cfg: "")       # 설치 안 됨
        try:
            b = self.brain("claude_cli")
            b.warm()
            time.sleep(0.3)
            c = ask(b, "안녕")
            self.assertTrue(c.error)
            self.assertIn("못 찾", c.answer)
        finally:
            providers.ClaudeCLI.cmd = orig
        b = self.brain("claude_cli")
        b.warm()
        b.close()                                                # 띄우는 도중에 닫아도 프로세스가 남지 않음
        time.sleep(1.5)
        self.assertIsNone(b.proc)

    def test_oneshot_is_cheap_stateless_and_toolless(self):
        b = self.brain("claude_cli", speed="smart")
        b.history, b.session = [("user", "x")], "keep-me"
        self.assertEqual(b.oneshot("사실만 뽑아줘"), "단발:사실만 뽑아줘")
        self.assertEqual((b.history, b.session, b.proc, b.busy), ([("user", "x")], "keep-me", None, False))
        run = launches()[0]
        a = run["argv"]
        self.assertEqual((flag(a, "--model"), flag(a, "--effort")), ("haiku", "low"))   # 대화 설정(opus)을 쓰지 않음
        self.assertEqual(flag(a, "--tools"), "")
        self.assertNotIn("--allowedTools", a)
        self.assertNotIn("--resume", a)
        self.assertIn("--no-session-persistence", a)
        self.assertIn("--strict-mcp-config", a)
        sysfile = Path(flag(a, "--system-prompt-file"))
        self.assertEqual(sysfile.read_text(encoding="utf-8"), providers.ONESHOT_SYSTEM)
        self.assertEqual(same_path(run["cwd"]), same_path(providers.PLAIN_DIR))
        self.assertFalse((providers.PLAIN_DIR / "CLAUDE.md").exists())
        self.assertFalse((providers.PLAIN_DIR / "AGENTS.md").exists())

    def test_oneshot_runs_while_chat_turn_is_in_flight(self):
        b = self.brain("claude_cli")
        c = Catch()
        self.assertTrue(c.ask(b, "HANG"))
        time.sleep(0.3)
        self.assertEqual(b.oneshot("추출"), "단발:추출")
        self.assertTrue(b.busy)                                  # 대화 턴은 그대로 진행 중
        self.assertFalse(c.ev.is_set())
        b.cancel()
        c.wait(3)

    def test_oneshot_error_is_reported(self):
        b = self.brain("claude_cli")
        with self.assertRaises(providers.ProviderError):
            b.oneshot("LIMIT")

    def test_old_cli_without_new_flags_degrades(self):
        os.environ["FAKE_OLD"] = "1"
        b = self.brain("claude_cli")
        self.assertEqual(ask(b, "안녕").answer, "답1:안녕")
        a = launches()[0]["argv"]
        for f in ("--effort", "--tools", "--strict-mcp-config", "--disable-slash-commands",
                  "--system-prompt-file", "--system-prompt"):
            self.assertNotIn(f, a)
        self.assertEqual(flag(a, "--model"), "sonnet")
        self.assertEqual(flag(a, "--allowedTools"), "WebSearch,WebFetch")
        self.assertIn("모찌", (settings.WORK_DIR / "CLAUDE.md").read_text(encoding="utf-8"))    # 성격은 예전 방식으로
        self.assertEqual(b.oneshot("추출"), "단발:추출")
        one = launches()[1]["argv"]
        self.assertNotIn("--no-session-persistence", one)
        self.assertNotIn("--allowedTools", one)                  # 도구를 미리 허용하지 않음 → 웹 도구를 못 씀

    def test_unknown_flag_at_runtime_is_dropped_once(self):
        os.environ["FAKE_UNKNOWN"] = "--effort"                  # 도움말엔 있는데 실제로는 거절하는 경우
        b = self.brain("claude_cli")
        c = ask(b, "안녕")
        self.assertEqual((c.answer, c.error), ("답1:안녕", False))
        runs = launches()
        self.assertEqual(len(runs), 2)
        self.assertIn("--effort", runs[0]["argv"])
        self.assertNotIn("--effort", runs[1]["argv"])
        self.assertEqual(flag(runs[1]["argv"], "--input-format"), "stream-json")    # 단발이 아니라 상주 세션으로 다시
        self.assertEqual(b.oneshot("추출"), "단발:추출")           # 한 번 알아낸 뒤로는 처음부터 뺌
        self.assertNotIn("--effort", launches()[2]["argv"])

    def test_missing_transcript_starts_new_conversation(self):
        b = self.brain("claude_cli")
        b.session = "gone"
        c = ask(b, "안녕")
        self.assertEqual((c.answer, c.error), ("답1:안녕", False))
        runs = launches()
        self.assertEqual(len(runs), 2)
        self.assertNotIn("--resume", runs[1]["argv"])
        self.assertEqual(flag(runs[1]["argv"], "--input-format"), "stream-json")
        self.assertTrue(b.session.startswith("sess-"))

    def test_reset_and_test(self):
        b = self.brain("claude_cli")
        ask(b, "하나")
        b.reset()
        self.assertEqual((b.session, b.proc, b.history), (None, None, []))
        b.session = "s-1"
        ok, msg = b.test()
        self.assertTrue(ok, msg)
        self.assertIn("한 단어로 인사해줘", msg)
        self.assertEqual((b.session, b.proc), ("s-1", None))     # 테스트가 대화 상태를 바꾸지 않음
        self.assertNotIn("--resume", launches()[-1]["argv"])


# ================================================================== Codex CLI (가짜 app-server / exec)
def rpcs(method=None):
    return [e for e in read_log() if e.get("cli") == "codex" and "rpc" in e and method in (None, e["rpc"])]


class CodexCLITest(Base):
    def test_chat_and_effort_by_speed(self):
        for speed, effort in (("fast", "low"), ("balanced", None), ("smart", "high")):
            os.remove(LOG) if os.path.exists(LOG) else None
            b = self.brain("codex_cli", speed=speed)
            c = ask(b, "SEARCH 안녕")
            self.assertEqual((c.answer, c.error), ("답1:SEARCH 안녕", False))
            self.assertEqual(c.deltas, ["안", "녕"])              # 다른 턴의 뒤늦은 조각(STALE)은 버림
            self.assertEqual(c.statuses, ["생각 중", "웹에서 찾는 중"])
            self.assertEqual(rpcs("turn/start")[0]["params"].get("effort"), effort)
            start = rpcs("thread/start")[0]["params"]
            self.assertNotIn("model", start)                     # API용 모델명을 넘기지 않음
            self.assertEqual((start["approvalPolicy"], start["sandbox"]), ("never", "read-only"))
            # 명령 실행 도구를 끄고 띄움 (켜 두면 묻지 않고 PC 의 아무 파일이나 읽을 수 있음). 웹 검색은 건드리지 않음
            self.assertEqual(launches("codex")[0]["argv"], ["-c", "features.shell_tool=false", "app-server"])
            self.assertEqual(seen_vendor(launches("codex")[0]), ["CODEX_HOME"])
            self.assertIn("모찌", (settings.WORK_DIR / "AGENTS.md").read_text(encoding="utf-8"))
            b.close()

    def test_app_server_that_rejects_the_no_shell_option_is_retried_without_it(self):
        os.environ["FAKE_REJECT_EXTRAS"] = "1"                   # 옛 버전: 추가 옵션을 못 받아 시작도 못 함
        b = self.brain("codex_cli")
        c = ask(b, "하나")
        self.assertEqual((c.answer, c.error), ("답1:하나", False))
        runs = [r["argv"] for r in launches("codex")]
        self.assertEqual(runs, [["-c", "features.shell_tool=false", "app-server"], ["app-server"]])   # 빼고 딱 한 번 더
        self.assertFalse(providers.CodexCLI._extras_ok)
        b.close()
        self.assertEqual(ask(b, "둘").answer, "답1:둘")
        self.assertEqual(launches("codex")[2]["argv"], ["app-server"])       # 기억해두고 다음부터는 처음부터 뺌
        self.assertEqual(ask(b, "DIE 셋").answer, "단발:DIE 셋")
        self.assertNotIn("-c", launches("codex")[3]["argv"])                 # 대비책(exec)도 마찬가지

    def test_start_failure_for_another_reason_does_not_switch_the_shell_tool_back_on(self):
        # app-server 가 옵션과 무관한 이유로 한 번 죽음 (백신이 파일을 잡고 있음, 상태 파일 손상 ...). 남긴 문구에 흔한 말
        # ('failed to load', 'invalid value', 'Usage:')이 있어도 옵션 탓으로 보지 않음 → 명령 도구가 켜진 채 다시 뜨지 않음.
        # 마지막 줄: 문구가 진짜 거절과 똑같아도, 설치된 Codex 가 그 기능을 아는 버전이면(기능 목록에 있음) 빼지 않음
        for i, text in enumerate(("1", "WARN codex_core: failed to load skills from C:/x: Access is denied. (os error 5)",
                                  "ERROR: invalid value in state db, rebuilding",
                                  "Error loading configuration: invalid type: found string, expected a sequence\nUsage: codex",
                                  "error: unexpected argument '-c' found\n\nUsage: codex [OPTIONS] [PROMPT]")):
            os.remove(LOG) if os.path.exists(LOG) else None
            os.environ["FAKE_CRASH"] = text
            os.environ["FAKE_CRASH_ONCE"] = os.path.join(SANDBOX, "crash_once_%d" % i)
            b = self.brain("codex_cli")
            c = ask(b, "하나")
            self.assertEqual((c.answer, c.error), ("단발:하나", False), text)    # exec 방식으로 대신 답함
            self.assertEqual(ask(b, "둘").answer, "답1:둘", text)                # 다음 질문은 다시 상주 세션으로
            runs = [r["argv"] for r in launches("codex")]
            self.assertEqual(len(runs), 3, text)                 # 옵션을 뺀 app-server 를 한 번 더 띄우지 않음
            self.assertEqual(runs[0], ["-c", "features.shell_tool=false", "app-server"])
            self.assertEqual(runs[1][:2], ["exec", "--json"])
            self.assertEqual(runs[2], ["-c", "features.shell_tool=false", "app-server"])
            for r in runs:
                self.assertIn("features.shell_tool=false", r, text)
            self.assertTrue(providers.CodexCLI._extras_ok, text)
            b.close()

    def test_option_rejection_is_recognised_only_by_codex_own_wording(self):
        shell, search = providers.CODEX_NO_SHELL, ["-c", "web_search=live"]
        rejected = providers._option_rejected
        # 진짜 Codex 0.172 가 남기는 문구
        self.assertTrue(rejected("error: unexpected argument '-c' found\n\nUsage: codex [OPTIONS] [PROMPT]", shell))
        self.assertTrue(rejected("Error: unknown variant `live`, expected one of `disabled`, `cached`\nin `web_search`",
                                 shell + search))
        self.assertTrue(rejected("Error: failed to load bootstrap configuration\n\nCaused by:\n"
                                 "    invalid type: string \"maybe\", expected a boolean\n    in `features`", shell))
        self.assertTrue(rejected("Error: invalid type: boolean `false`, expected a map\nin `features.shell_tool`", shell))
        # 같은 꼴이어도 우리가 붙인 설정 얘기가 아니면 아님
        self.assertFalse(rejected("Error: unknown variant `live`, expected one of `disabled`\nin `web_search`", shell))
        self.assertFalse(rejected("error: unexpected argument '--no-such-flag' found\n\nUsage: codex", shell))
        for text in ("", None, "panic: boom", "Usage: codex [OPTIONS]", "Error: failed to load bootstrap configuration",
                     "WARN codex_core: failed to load skills from C:/x: Access is denied. (os error 5)",
                     "ERROR: invalid value in state db, rebuilding", "error: unknown configuration key",
                     "ERROR codex_core: failed to load features cache for web_search: invalid value at line 1",
                     "Error loading configuration: invalid type: found string, expected a sequence"):
            self.assertFalse(rejected(text, shell + search), text)

    def test_search_option_that_the_cli_rejects_is_dropped_without_touching_the_shell_switch(self):
        # 웹 검색 방식 값만 모르는 버전: 그 옵션만 빼고 다시 띄움. 명령 도구 끄기는 그대로 (기능 목록에 있으므로 뺄 이유가 없음)
        providers.CODEX_CHAT_SEARCH = "live"
        os.environ["FAKE_REJECT_KEY"] = "web_search=live"
        try:
            b = self.brain("codex_cli")
            self.assertEqual(ask(b, "하나").answer, "답1:하나")
            self.assertEqual([r["argv"] for r in launches("codex")],
                             [["-c", "features.shell_tool=false", "-c", "web_search=live", "app-server"],
                              ["-c", "features.shell_tool=false", "app-server"]])
            self.assertEqual((providers.CodexCLI._extras_ok, providers.CodexCLI._search_ok), (True, False))
            self.assertEqual(len([e for e in read_log() if e.get("features")]), 1)       # 기능 목록은 한 번만 물어봄
            os.remove(LOG)
            self.assertEqual(ask(b, "DIE 둘").answer, "단발:DIE 둘")                     # 대비책(exec)도 기억한 대로
            a = launches("codex")[0]["argv"]
            self.assertTrue("features.shell_tool=false" in a and "web_search=live" not in a, a)
        finally:
            providers.CODEX_CHAT_SEARCH = None

    def test_chat_exec_fallback_has_no_shell_tool_and_remembers_a_rejection(self):
        b = self.brain("codex_cli")
        self.assertEqual(ask(b, "DIE 하나").answer, "단발:DIE 하나")
        a = launches("codex")[1]["argv"]
        self.assertEqual(a[:6], ["exec", "--json", "--skip-git-repo-check", "-c", "features.shell_tool=false", "resume"])
        self.assertTrue(a[6].startswith("thread-") and a[7:] == ["-"], a)
        self.assertNotIn("web_search=disabled", a)               # 대화에서는 웹 검색을 끄지 않음
        self.assertNotIn("model_reasoning_effort=low", a)
        b.close()
        os.remove(LOG)
        os.environ["FAKE_REJECT_EXTRAS"] = "exec"                # exec 만 그 옵션을 못 받는 버전
        self.assertEqual(ask(b, "DIE 둘").answer, "단발:DIE 둘")
        execs = [r["argv"] for r in launches("codex") if r["argv"][0] == "exec"]
        self.assertEqual(["-c" in a for a in execs], [True, False])          # 빼고 한 번 더
        self.assertFalse(providers.CodexCLI._extras_ok)
        os.remove(LOG)
        self.assertEqual(ask(b, "DIE 셋").answer, "단발:DIE 셋")
        self.assertTrue(all("-c" not in r["argv"] for r in launches("codex")))   # 그 뒤로는 처음부터 뺌

    def test_chat_web_search_mode_is_the_codex_default_unless_set(self):
        self.assertIsNone(providers.CODEX_CHAT_SEARCH)           # 기본: Codex 기본값(검색 색인) 그대로 → 옵션을 안 붙임
        providers.CODEX_CHAT_SEARCH = "live"
        try:
            b = self.brain("codex_cli")
            self.assertEqual(ask(b, "DIE 하나").answer, "단발:DIE 하나")
            server, one = [r["argv"] for r in launches("codex")]
            self.assertEqual(server, ["-c", "features.shell_tool=false", "-c", "web_search=live", "app-server"])
            self.assertIn("web_search=live", one)
            self.assertIn("features.shell_tool=false", one)
            os.remove(LOG)
            b.oneshot("추출")
            self.assertIn("web_search=disabled", launches("codex")[0]["argv"])   # 단발 작업은 언제나 웹 검색 없음
            self.assertNotIn("web_search=live", launches("codex")[0]["argv"])
        finally:
            providers.CODEX_CHAT_SEARCH = None

    def test_answer_split_over_several_messages_is_kept_whole(self):
        # 웹 검색을 하면 답이 '진행 알림 + 답 앞부분 + 답 뒷부분' 으로 나뉘어 옴. 마지막 것만 쓰면 답의 앞부분이 사라짐
        b = self.brain("codex_cli")
        c = ask(b, "MULTI 소식")
        self.assertEqual((c.answer, c.error), ("첫째 소식\n\n둘째 소식", False))    # 진행 알림은 빼고 답은 전부
        self.assertEqual(c.deltas, ["찾아볼게.", "\n\n", "첫째 소식", "\n\n", "둘째 소식"])    # 흘러나올 때도 붙어 보이지 않게
        c = ask(b, "MULTI OLD 소식")                              # 단계를 안 알려주는 옛 버전: 예전처럼 마지막 메시지
        self.assertEqual(c.answer, "둘째 소식")
        self.assertEqual(c.deltas, ["찾아볼게.", "첫째 소식", "둘째 소식"])
        self.assertEqual(ask(b, "DIE MULTI").answer, "첫째 소식\n\n둘째 소식")     # exec 방식도 같음
        join = providers._join_messages
        self.assertEqual(join([], "흘러나온 글"), "흘러나온 글")
        self.assertEqual(join([("commentary", "찾는 중")]), "찾는 중")       # 답 표시가 붙은 게 없으면 있는 것이라도
        self.assertEqual(join([(None, "가"), ("final_answer", "나")]), "가\n\n나")

    def test_rejected_handshake_falls_back_to_exec_and_is_remembered(self):
        os.environ["FAKE_BAD_PROTOCOL"] = "1"                    # Codex 가 바뀌어 app-server 가 요청 형식을 거절
        b = self.brain("codex_cli")
        c = ask(b, "하나")
        self.assertEqual((c.answer, c.error), ("단발:하나", False))        # 모델 오류로 보여주지 않고 exec 로 답함
        self.assertIsNone(b.proc)
        self.assertEqual([r["argv"][0] for r in launches("codex")], ["-c", "exec"])
        self.assertFalse(providers.CodexCLI._server_ok)
        self.assertEqual(b.session, "exec-thread")
        self.assertEqual(ask(b, "둘").answer, "단발:둘")
        runs = launches("codex")
        self.assertEqual(len(runs), 3)                           # 그 뒤로는 app-server 를 다시 띄워보지 않고 바로 exec
        self.assertEqual(runs[2]["argv"][-3:], ["resume", "exec-thread", "-"])
        b.warm()
        time.sleep(0.5)
        self.assertEqual(len(launches("codex")), 3)

    def test_effort_rejected_by_old_app_server(self):
        os.environ["FAKE_NO_EFFORT"] = "1"
        b = self.brain("codex_cli", speed="fast")
        self.assertEqual(ask(b, "하나").answer, "답1:하나")
        self.assertEqual([r["params"].get("effort") for r in rpcs("turn/start")], ["low", None])
        self.assertFalse(providers.CodexCLI._effort_ok)
        self.assertEqual(ask(b, "둘").answer, "답2:둘")
        self.assertEqual(len(rpcs("turn/start")), 3)             # 그 뒤로는 처음부터 빼고 보냄

    def test_reuse_then_resume_after_close(self):
        b = self.brain("codex_cli")
        self.assertEqual(ask(b, "하나").answer, "답1:하나")
        self.assertEqual(ask(b, "둘").answer, "답2:둘")
        self.assertEqual(len(launches("codex")), 1)
        tid = b.session
        b.close()
        self.assertEqual(ask(b, "셋").answer, "답1:셋")
        self.assertEqual(rpcs("thread/resume")[0]["params"]["threadId"], tid)
        self.assertEqual(len(rpcs("thread/start")), 1)
        self.assertEqual(b.session, tid)

    def test_resume_of_missing_thread_starts_new(self):
        b = self.brain("codex_cli")
        b.session = "gone"
        self.assertEqual(ask(b, "하나").answer, "답1:하나")
        self.assertEqual(len(rpcs("thread/start")), 1)
        self.assertTrue(b.session.startswith("thread-"))

    def test_model_error_no_fallback(self):
        b = self.brain("codex_cli")
        c = ask(b, "LIMIT")
        self.assertTrue(c.error)
        self.assertIn("한도", c.answer)
        self.assertEqual(len(launches("codex")), 1)
        self.assertEqual(ask(b, "다시").answer, "답2:다시")

    def test_fallback_only_when_session_died(self):
        b = self.brain("codex_cli")
        self.assertEqual(ask(b, "하나").answer, "답1:하나")
        tid = b.session
        c = ask(b, "DIE 둘")
        self.assertEqual((c.answer, c.error), ("단발:DIE 둘", False))
        a = launches("codex")[1]["argv"]
        self.assertEqual(a[:2], ["exec", "--json"])
        self.assertEqual(a[-3:], ["resume", tid, "-"])           # 질문은 표준 입력으로
        self.assertNotIn("--ephemeral", a)
        self.assertEqual(b.session, "exec-thread")

    def test_cancel_interrupts_turn_and_keeps_process(self):
        b = self.brain("codex_cli")
        c = Catch()
        self.assertTrue(c.ask(b, "HANG"))
        time.sleep(0.6)
        t0 = time.time()
        self.assertTrue(b.cancel())
        c.wait(3)
        self.assertLess(time.time() - t0, 2.0)
        self.assertEqual((c.answer, c.error), (providers.CANCEL_TEXT, True))
        self.assertFalse(b.busy)
        self.assertEqual(rpcs("turn/interrupt")[0]["params"]["turnId"], "turn-1")
        self.assertEqual(ask(b, "둘").answer, "답2:둘")           # 같은 프로세스, 같은 대화
        self.assertEqual(len(launches("codex")), 1)

    def test_failed_handshake_leaves_no_half_ready_process(self):
        os.environ["FAKE_NO_THREAD"] = "1"
        b = self.brain("codex_cli")
        c = ask(b, "하나")
        self.assertTrue(c.error)
        self.assertIn("로그인", c.answer)                          # 서버가 알려준 오류를 바로 보여줌
        self.assertIsNone(b.proc)
        self.assertEqual(len(launches("codex")), 1)              # exec 재시도 없음
        del os.environ["FAKE_NO_THREAD"]
        self.assertEqual(ask(b, "둘").answer, "답1:둘")           # 다음 질문은 새로 시작해서 정상

    def test_warm_then_ask_uses_one_process(self):
        b = self.brain("codex_cli")
        b.warm()
        b.warm()
        self.assertEqual(ask(b, "하나").answer, "답1:하나")
        self.assertEqual(len(launches("codex")), 1)
        self.assertEqual(len(rpcs("thread/start")), 1)

    def test_oneshot(self):
        b = self.brain("codex_cli", speed="smart")
        b.session = "keep-me"
        self.assertEqual(b.oneshot("사실만 뽑아줘"), "단발:사실만 뽑아줘")
        self.assertEqual((b.session, b.proc, b.busy), ("keep-me", None, False))
        run = launches("codex")[0]
        a = run["argv"]
        self.assertEqual(a[:2], ["exec", "--json"])
        self.assertIn("--skip-git-repo-check", a)
        self.assertIn("--ephemeral", a)
        self.assertIn("model_reasoning_effort=low", a)
        self.assertIn("web_search=disabled", a)
        self.assertIn("features.shell_tool=false", a)
        self.assertNotIn("--search", a)
        self.assertNotIn("resume", a)
        self.assertEqual(a[-1], "-")
        self.assertEqual(same_path(run["cwd"]), same_path(providers.PLAIN_DIR))
        with self.assertRaises(providers.ProviderError):
            b.oneshot("LIMIT")

    def test_oneshot_empty_answer_is_an_answer_not_a_failure(self):
        # '뽑을 사실이 없으면 아무것도 출력하지 마' → 턴이 정상으로 끝났으면 빈 답을 그대로 돌려줌 (다시 실행하지 않음)
        b = self.brain("codex_cli")
        for prompt in ("EMPTY", "EMPTY ITEM"):
            os.remove(LOG) if os.path.exists(LOG) else None
            self.assertEqual(b.oneshot(prompt), "")
            runs = launches("codex")
            self.assertEqual(len(runs), 1, prompt)
            self.assertIn("web_search=disabled", runs[0]["argv"])

    def test_oneshot_retries_without_extras_only_when_nothing_started(self):
        b = self.brain("codex_cli")
        with self.assertRaises(providers.SessionLost):           # 대화는 시작됐는데 답 없이 죽음: 옵션 탓이 아님
            b.oneshot("HALF")
        self.assertEqual(len(launches("codex")), 1)
        os.remove(LOG)
        os.environ["FAKE_REJECT_EXTRAS"] = "1"                   # 옛 버전: 추가 옵션을 못 받아 시작도 못 함
        self.assertEqual(b.oneshot("추출"), "단발:추출")
        runs = launches("codex")
        self.assertEqual(len(runs), 2)
        self.assertIn("-c", runs[0]["argv"])
        self.assertNotIn("-c", runs[1]["argv"])
        self.assertIn("--ephemeral", runs[1]["argv"])
        os.remove(LOG)
        del os.environ["FAKE_REJECT_EXTRAS"]
        providers._features_cache.clear()
        os.environ["FAKE_REJECT_KEY"] = "web_search=disabled"    # 이 설정값만 모르는 버전: 명령 도구 끄기는 남기고 나머지만 뺌
        self.assertEqual(b.oneshot("추출"), "단발:추출")
        runs = [r["argv"] for r in launches("codex")]
        self.assertEqual(len(runs), 2)
        self.assertIn("web_search=disabled", runs[0])
        self.assertEqual(runs[1], ["exec", "--json", "--skip-git-repo-check", "--ephemeral",
                                   "-c", "features.shell_tool=false", "-"])

    def test_chat_fallback_with_empty_answer_does_not_run_twice(self):
        b = self.brain("codex_cli")
        c = ask(b, "DIE EMPTY")
        self.assertEqual((c.answer, c.error), ("...?", False))
        self.assertEqual(len(launches("codex")), 2)              # app-server 하나 + exec 하나 (새 대화로 한 번 더 하지 않음)

    def test_cancel_during_exec_fallback_stops_the_whole_tree(self):
        # app-server 가 죽어 exec 로 답을 만드는 중(실제 일은 한 겹 아래 프로세스가 함)에 중지 →
        # 그 프로세스까지 끝나고, 다음 질문이 그걸 기다리지 않음
        os.environ["FAKE_WORK"] = "4"
        b = self.brain("codex_cli")
        c = Catch()
        self.assertTrue(c.ask(b, "DIE TREE"))
        for _ in range(200):
            if any(e.get("native") == "started" for e in read_log()):
                break
            time.sleep(0.05)
        else:
            self.fail("exec 의 자식 프로세스가 시작되지 않음")
        t0 = time.time()
        self.assertTrue(b.cancel())
        c.wait(3)
        self.assertLess(time.time() - t0, 1.0)                   # 보증 타이머(1.5초)가 아니라 작업 스레드가 직접 끝냄
        self.assertEqual((c.answer, c.error), (providers.CANCEL_TEXT, True))
        t1 = time.time()
        self.assertEqual(ask(b, "둘").answer, "답1:둘")
        self.assertLess(time.time() - t1, 3.0)                   # 버려진 exec 가 끝나길 기다리지 않음
        time.sleep(max(0, 5.0 - (time.time() - t0)))
        self.assertFalse(any(e.get("native") == "finished" for e in read_log()))    # 버려진 일은 끝까지 가지 않음


# ================================================================== API 방식 (가짜 SDK)
def ns(**kw):
    return types.SimpleNamespace(**kw)


class FakeStream:
    def __init__(self, events, final, gate=None):
        self.events, self.final, self.gate, self.closed = events, final, gate, False

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.closed = True

    def __iter__(self):
        for e in self.events:
            yield e
        if self.gate is not None:           # 답이 오다가 멈춘 상황
            while not self.closed and not self.gate.wait(0.05):
                pass
            if self.closed:
                raise RuntimeError("stream closed")

    def close(self):
        self.closed = True

    def get_final_message(self):
        return self.final


def text_msg(text, stop="end_turn"):
    return ns(content=[ns(type="text", text=text)], stop_reason=stop)


class FakeAnthropic:
    """anthropic 모듈 흉내: 요청 인자를 적어두고, 대본대로 응답"""

    def __init__(self):
        self.mod = types.ModuleType("anthropic")
        self.clients = 0
        self.calls = []         # (경로, kwargs)
        self.script = []        # 다음 응답들: FakeStream 또는 예외
        self.create_script = []  # messages.create 의 다음 응답들: 예외 (없으면 정상 답)
        fake = self

        class BadRequestError(Exception):
            pass

        class Messages:
            def __init__(self, path):
                self.path = path

            def stream(self, **kw):
                fake.calls.append((self.path, kw))
                item = fake.script.pop(0) if fake.script else FakeStream([ns(type="text", text="응")], text_msg("응"))
                if isinstance(item, Exception):
                    raise item
                return item

            def create(self, **kw):
                fake.calls.append((self.path + ".create", dict(kw)))
                item = fake.create_script.pop(0) if fake.create_script else None
                if isinstance(item, Exception):
                    raise item
                return text_msg("- 사실 하나")

        class Anthropic:
            def __init__(self, **kw):
                fake.clients += 1
                fake.client_kw = kw
                fake.env_seen = [k for k in vendor_names(os.environ) if k != "CLAUDE_CODE_GIT_BASH_PATH"]
                self.messages = Messages("messages")
                self.beta = ns(messages=Messages("beta"))

        self.mod.Anthropic = Anthropic
        self.mod.BadRequestError = BadRequestError


class ClaudeAPITest(Base):
    def setUp(self):
        super().setUp()
        self.fake = FakeAnthropic()
        self._saved = sys.modules.get("anthropic")
        sys.modules["anthropic"] = self.fake.mod

    def tearDown(self):
        super().tearDown()
        if self._saved is None:
            sys.modules.pop("anthropic", None)
        else:
            sys.modules["anthropic"] = self._saved

    def test_history_keeps_only_user_words_and_client_is_reused(self):
        b = self.brain("claude_api", claude_api_key="k")
        b.warm()
        b.warm()
        self.fake.script = [FakeStream([ns(type="text", text="안"), ns(type="text", text="녕")], text_msg("안녕"))]
        c = ask(b, "첫 질문", "기억: 아주 긴 상황 설명")
        self.assertEqual((c.answer, c.error, c.deltas), ("안녕", False, ["안", "녕"]))
        ask(b, "둘째 질문", lambda: "두 번째 상황")
        self.assertEqual(b.history, [("user", "첫 질문"), ("assistant", "안녕"), ("user", "둘째 질문"), ("assistant", "응")])
        path, kw = self.fake.calls[1]
        self.assertEqual([m["content"] for m in kw["messages"]],
                         ["첫 질문", "안녕", "[상황]\n두 번째 상황\n\n[사용자]\n둘째 질문"])   # 예전 [상황] 은 다시 안 보냄
        self.assertEqual(self.fake.clients, 1)                   # warm 두 번 + 질문 두 번에도 클라이언트는 하나
        self.assertEqual(self.fake.client_kw["api_key"], "k")
        self.assertEqual(kw["system"][0]["text"], b.system)
        self.assertEqual([t["name"] for t in kw["tools"]], ["web_search"])

    def test_model_and_effort_by_speed(self):
        for speed, model, effort, path in (("fast", "claude-haiku-5-5", "low", "messages"),
                                           ("balanced", "claude-sonnet-5-5", "medium", "beta"),
                                           ("smart", "claude-opus-5-5", "medium", "beta")):
            del self.fake.calls[:]
            ask(self.brain("claude_api", claude_api_key="k", speed=speed), "hi")
            p, kw = self.fake.calls[0]
            self.assertEqual((kw["model"], kw["output_config"], p), (model, {"effort": effort}, path))
            self.assertEqual("fallbacks" in kw, path == "beta")  # Haiku 는 자동 대체 모델을 지원하지 않음
        del self.fake.calls[:]
        ask(self.brain("claude_api", claude_api_key="k", speed="fast", claude_model="claude-opus-4-8"), "hi")
        kw = self.fake.calls[0][1]
        self.assertEqual((kw["model"], kw["output_config"]), ("claude-opus-4-8", {"effort": "low"}))   # 직접 적은 모델이 우선

    def test_pause_turn_is_continued_at_most_three_times(self):
        b = self.brain("claude_api", claude_api_key="k")
        paused = ns(content=[ns(type="text", text="찾는 중. "), ns(type="server_tool_use", name="web_search")],
                    stop_reason="pause_turn")
        start = ns(type="content_block_start", content_block=ns(type="server_tool_use", name="web_search"))
        self.fake.script = [FakeStream([ns(type="text", text="찾는 중. "), start], paused),
                            FakeStream([ns(type="text", text="찾았어")], text_msg("찾았어"))]
        c = ask(b, "오늘 뉴스")
        self.assertEqual((c.answer, c.error), ("찾는 중. 찾았어", False))
        self.assertEqual(c.statuses, ["웹에서 찾는 중"])
        self.assertEqual(len(self.fake.calls), 2)
        cont = self.fake.calls[1][1]["messages"]
        self.assertEqual([m["role"] for m in cont], ["user", "assistant"])
        self.assertIs(cont[1]["content"], paused.content)        # 받은 내용을 그대로 붙여 다시 보냄 ('계속' 같은 말 없이)
        self.assertEqual(b.history[-1], ("assistant", "찾는 중. 찾았어"))
        del self.fake.calls[:]
        self.fake.script = [FakeStream([], paused) for _ in range(10)]
        c = ask(b, "끝없이 멈추는 경우")
        self.assertEqual(len(self.fake.calls), 1 + providers.MAX_CONTINUE)
        self.assertFalse(c.error)

    def test_unsupported_options_are_dropped_once(self):
        b = self.brain("claude_api", claude_api_key="k")
        bad = self.fake.mod.BadRequestError
        self.fake.script = [bad("fallbacks: not supported for this model"),
                            bad("output_config.effort: not supported"),
                            bad("tools.0: web_search_20260209 is not supported")]
        c = ask(b, "hi")
        self.assertEqual((c.answer, c.error), ("응", False))
        self.assertEqual([p for p, _ in self.fake.calls], ["beta", "messages", "messages", "messages"])
        last = self.fake.calls[-1][1]
        self.assertNotIn("output_config", last)
        self.assertEqual(last["tools"][0]["type"], "web_search_20250305")
        ask(b, "또")
        self.assertEqual(len(self.fake.calls), 5)                # 다음부터는 처음부터 빼고 보냄
        b2 = self.brain("claude_api", claude_api_key="k")
        del self.fake.calls[:]
        self.fake.script = [bad("Your credit balance is too low to access the Anthropic API."), bad("두 번째 요청")]
        c = ask(b2, "hi")
        self.assertTrue(c.error)                                 # 선택 기능과 무관한 400 은 그대로 알림
        self.assertIn("잔액", c.answer)
        self.assertEqual(len(self.fake.calls), 1)                # 같은 요청을 두 번 보내지 않음
        self.assertEqual(b2._off, set())                         # 아무 기능도 꺼지지 않음 (거절 시 대체 모델 기능 유지)
        self.assertEqual(b2.history, [])
        self.fake.script = []
        ask(b2, "다시")
        self.assertEqual(self.fake.calls[-1][0], "beta")

    def test_client_ignores_base_url_and_tokens_from_the_environment(self):
        os.environ.update(VENDOR_ENV)
        b = self.brain("claude_api", claude_api_key="my-own-key")
        self.assertFalse(ask(b, "hi").error)
        kw = self.fake.client_kw
        self.assertEqual((kw["api_key"], kw["base_url"]), ("my-own-key", "https://api.anthropic.com"))
        self.assertNotIn("auth_token", kw)
        self.assertEqual(self.fake.env_seen, [])                 # SDK 가 만들어지는 동안에는 환경 변수가 안 보임
        self.assertEqual(os.environ["ANTHROPIC_BASE_URL"], VENDOR_ENV["ANTHROPIC_BASE_URL"])    # 끝나면 원래대로

    def test_refusal_and_error_do_not_touch_history(self):
        b = self.brain("claude_api", claude_api_key="k")
        self.fake.script = [FakeStream([], text_msg("", stop="refusal"))]
        self.assertIn("어려워", ask(b, "거절될 질문").answer)
        self.fake.script = [RuntimeError("Error code: 401 invalid x-api-key")]
        c = ask(b, "hi")
        self.assertTrue(c.error)
        self.assertIn("로그인", c.answer)
        self.assertEqual(b.history, [])

    def test_oneshot_is_separate_request(self):
        b = self.brain("claude_api", claude_api_key="k", speed="smart")
        b.history = [("user", "a"), ("assistant", "b")]
        gate = threading.Event()
        self.fake.script = [FakeStream([ns(type="text", text="생각")], text_msg("생각 끝"), gate)]
        c = Catch()
        self.assertTrue(c.ask(b, "오래 걸리는 질문"))
        time.sleep(0.2)
        self.assertEqual(b.oneshot("아래에서 사실만 뽑아줘"), "- 사실 하나")     # 대화 중에도 안전
        path, kw = self.fake.calls[-1]
        self.assertEqual(path, "messages.create")
        self.assertEqual((kw["model"], kw["output_config"]), ("claude-haiku-5-5", {"effort": "low"}))
        self.assertNotIn("tools", kw)
        self.assertEqual(kw["system"], providers.ONESHOT_SYSTEM)
        self.assertEqual(kw["messages"], [{"role": "user", "content": "아래에서 사실만 뽑아줘"}])
        self.assertEqual(b.history, [("user", "a"), ("assistant", "b")])
        gate.set()
        c.wait()
        self.assertEqual(b.history[-2:], [("user", "오래 걸리는 질문"), ("assistant", "생각 끝")])
        self.assertEqual(self.fake.clients, 1)

    def test_oneshot_drops_effort_when_the_model_rejects_it(self):
        bad = self.fake.mod.BadRequestError
        b = self.brain("claude_api", claude_api_key="k")         # 대화는 sonnet, 단발은 haiku
        self.fake.create_script = [bad("This model does not support the effort parameter.")]
        self.assertEqual(b.oneshot("뽑아줘"), "- 사실 하나")
        creates = [kw for p, kw in self.fake.calls if p == "messages.create"]
        self.assertEqual(["output_config" in kw for kw in creates], [True, False])   # 빼고 한 번 더
        self.assertEqual(b.oneshot("또 뽑아줘"), "- 사실 하나")
        creates = [kw for p, kw in self.fake.calls if p == "messages.create"]
        self.assertEqual(len(creates), 3)                        # 다음부터는 처음부터 빼고 보냄
        self.assertNotIn("output_config", creates[2])
        ask(b, "hi")
        self.assertIn("output_config", self.fake.calls[-1][1])   # 대화용 모델의 설정은 건드리지 않음
        self.fake.create_script = [bad("model: not found")]
        with self.assertRaises(bad):                             # 다른 이유의 거절은 그대로 알림
            b.oneshot("뽑아줘")
        # 대화가 같은 모델(haiku)에서 이미 거절당한 걸 알고 있으면 단발도 처음부터 뺌
        b2 = self.brain("claude_api", claude_api_key="k", speed="fast")
        self.fake.script = [bad("This model does not support the effort parameter.")]
        self.assertFalse(ask(b2, "hi").error)
        del self.fake.calls[:]
        self.assertEqual(b2.oneshot("뽑아줘"), "- 사실 하나")
        self.assertEqual(len(self.fake.calls), 1)
        self.assertNotIn("output_config", self.fake.calls[0][1])

    def test_answer_without_text_is_not_stored_in_history(self):
        b = self.brain("claude_api", claude_api_key="k")
        ask(b, "첫 질문")
        thinking_only = ns(content=[ns(type="thinking", thinking="...")], stop_reason="max_tokens")
        self.fake.script = [FakeStream([], thinking_only)]
        c = ask(b, "생각만 하다 끝나는 질문")
        self.assertEqual((c.answer, c.error), ("...?", False))
        self.assertEqual(b.history, [("user", "첫 질문"), ("assistant", "응")])     # 빈 답은 이력에 넣지 않음
        self.assertFalse(ask(b, "다음 질문").error)
        sent = self.fake.calls[-1][1]["messages"]
        self.assertTrue(all(m["content"] for m in sent))         # 빈 메시지가 다시 올라가지 않음 (올라가면 그 뒤로 계속 거절됨)
        self.assertEqual(len(b.history), 4)

    def test_cancel_stream(self):
        b = self.brain("claude_api", claude_api_key="k")
        stream = FakeStream([ns(type="text", text="생각")], text_msg("끝"), threading.Event())
        self.fake.script = [stream]
        c = Catch()
        self.assertTrue(c.ask(b, "오래 걸리는 질문"))
        time.sleep(0.3)
        t0 = time.time()
        self.assertTrue(b.cancel())
        c.wait(3)
        self.assertLess(time.time() - t0, 2.0)
        self.assertEqual((c.answer, c.error), (providers.CANCEL_TEXT, True))
        self.assertTrue(stream.closed)
        self.assertFalse(b.busy)
        self.assertEqual(b.history, [])
        self.assertEqual(len(self.fake.calls), 1)                # 다시 보내지 않음
        self.assertEqual(ask(b, "다음").answer, "응")


class FakeOpenAI:
    def __init__(self):
        self.mod = types.ModuleType("openai")
        self.clients = 0
        self.calls = []
        self.script = []
        fake = self

        class Responses:
            def create(self, **kw):
                fake.calls.append(kw)
                if not kw.get("stream"):
                    return ns(output_text="- 사실 하나")
                if fake.script:
                    item = fake.script.pop(0)
                    if isinstance(item, Exception):
                        raise item
                    return item
                return FakeStream([ns(type="response.web_search_call.searching"),
                                   ns(type="response.output_text.delta", delta="응"),
                                   ns(type="response.completed", response=ns(output_text="응"))], None)

        class OpenAI:
            def __init__(self, **kw):
                fake.clients += 1
                fake.client_kw = kw
                fake.env_seen = [k for k in vendor_names(os.environ) if k != "CLAUDE_CODE_GIT_BASH_PATH"]
                self.responses = Responses()

        class BadRequestError(Exception):
            status_code = 400

        self.BadRequestError = BadRequestError

        self.mod.OpenAI = OpenAI


class OpenAIAPITest(Base):
    def setUp(self):
        super().setUp()
        self.fake = FakeOpenAI()
        self._saved = sys.modules.get("openai")
        sys.modules["openai"] = self.fake.mod

    def tearDown(self):
        super().tearDown()
        if self._saved is None:
            sys.modules.pop("openai", None)
        else:
            sys.modules["openai"] = self._saved

    def test_speed_sets_reasoning_effort_and_degrades(self):
        # '답변 속도' 가 OpenAI API 키 방식에서도 통함: 빠르게 = 얕게, 똑똑하게 = 깊게, 균형 = 모델 기본값(아무것도 안 붙임)
        for speed, effort in (("fast", "low"), ("balanced", None), ("smart", "high"), ("이상한값", None)):
            del self.fake.calls[:]
            self.assertFalse(ask(self.brain("openai_api", openai_api_key="k", speed=speed), "hi").error)
            self.assertEqual(self.fake.calls[0].get("reasoning"), {"effort": effort} if effort else None, speed)
            self.assertEqual("reasoning" in self.fake.calls[0], bool(effort))
        # 그 옵션을 못 받는 모델: 빼고 한 번 더 보낸 뒤 기억
        b = self.brain("openai_api", openai_api_key="k", speed="fast", openai_model="gpt-old")
        del self.fake.calls[:]
        self.fake.script = [self.fake.BadRequestError("Unsupported parameter: 'reasoning.effort' is not supported with this model.")]
        c = ask(b, "hi")
        self.assertEqual((c.answer, c.error), ("응", False))
        self.assertEqual(["reasoning" in kw for kw in self.fake.calls], [True, False])
        ask(b, "또")
        self.assertEqual(len(self.fake.calls), 3)
        self.assertNotIn("reasoning", self.fake.calls[2])
        # 다른 이유의 오류는 다시 보내지 않고 그대로 알림
        b2 = self.brain("openai_api", openai_api_key="k", speed="smart")
        del self.fake.calls[:]
        self.fake.script = [self.fake.BadRequestError("The model `gpt-5.5` does not exist")]
        self.assertTrue(ask(b2, "hi").error)
        self.assertEqual(len(self.fake.calls), 1)
        self.assertEqual(b2.history, [])

    def test_client_ignores_base_url_and_org_from_the_environment(self):
        os.environ.update(VENDOR_ENV)
        b = self.brain("openai_api", openai_api_key="my-own-key")
        self.assertFalse(ask(b, "hi").error)
        kw = self.fake.client_kw
        self.assertEqual((kw["api_key"], kw["base_url"]), ("my-own-key", "https://api.openai.com/v1"))
        self.assertEqual(self.fake.env_seen, [])                 # 조직·프로젝트·주소 값이 SDK 에 보이지 않음
        self.assertEqual(os.environ["OPENAI_ORG_ID"], "org-work")

    def test_chat_history_and_parameters(self):
        b = self.brain("openai_api", openai_api_key="k")
        b.warm()
        c = ask(b, "첫 질문", "긴 상황")
        self.assertEqual((c.answer, c.error, c.deltas, c.statuses), ("응", False, ["응"], ["웹에서 찾는 중"]))
        ask(b, "둘째 질문", "새 상황")
        self.assertEqual(b.history, [("user", "첫 질문"), ("assistant", "응"), ("user", "둘째 질문"), ("assistant", "응")])
        kw = self.fake.calls[1]
        self.assertEqual(set(kw), {"model", "instructions", "input", "tools", "stream"})    # 확인 안 된 인자를 넣지 않음
        self.assertEqual(kw["model"], "gpt-5.5")
        self.assertEqual([m["content"] for m in kw["input"]], ["첫 질문", "응", "[상황]\n새 상황\n\n[사용자]\n둘째 질문"])
        self.assertEqual(self.fake.clients, 1)
        ask(self.brain("openai_api", openai_api_key="k", openai_model="gpt-x"), "hi")
        self.assertEqual(self.fake.calls[-1]["model"], "gpt-x")

    def test_answer_without_text_is_not_stored_in_history(self):
        b = self.brain("openai_api", openai_api_key="k")
        self.fake.script = [FakeStream([ns(type="response.completed", response=ns(output_text=""))], None)]
        c = ask(b, "빈 답이 오는 질문")
        self.assertEqual((c.answer, c.error), ("...?", False))
        self.assertEqual(b.history, [])
        ask(b, "다음 질문")
        self.assertEqual(b.history, [("user", "다음 질문"), ("assistant", "응")])

    def test_oneshot_and_cancel(self):
        b = self.brain("openai_api", openai_api_key="k")
        b.history = [("user", "a")]
        self.assertEqual(b.oneshot("뽑아줘"), "- 사실 하나")
        kw = self.fake.calls[-1]
        self.assertEqual(set(kw), {"model", "instructions", "input"})        # 도구 없음, 스트리밍 없음
        self.assertEqual((kw["instructions"], kw["input"]), (providers.ONESHOT_SYSTEM, "뽑아줘"))
        self.assertEqual(b.history, [("user", "a")])
        stream = FakeStream([ns(type="response.output_text.delta", delta="생")], None, threading.Event())
        self.fake.script = [stream]
        c = Catch()
        self.assertTrue(c.ask(b, "오래"))
        time.sleep(0.3)
        self.assertTrue(b.cancel())
        c.wait(3)
        self.assertEqual((c.answer, c.error), (providers.CANCEL_TEXT, True))
        self.assertTrue(stream.closed)
        self.assertEqual(b.history, [("user", "a")])


if __name__ == "__main__":
    try:
        unittest.main(verbosity=1)
    finally:
        for _ in range(10):         # 가짜 CLI 프로세스가 완전히 끝나야 폴더가 지워짐
            shutil.rmtree(SANDBOX, ignore_errors=True)
            if not os.path.exists(SANDBOX):
                break
            time.sleep(0.3)
