# -*- coding: utf-8 -*-
"""AI 두뇌: Claude / ChatGPT 를 구독 로그인(CLI) 또는 API 키로 연결

바깥에서 쓰는 것
- make(cfg) → Provider. ask() 로 대화, oneshot() 으로 기억 추출 같은 단발 작업
- Provider.ask(text, context, done, on_delta=None, on_status=None): 바로 반환(True=접수). 콜백은 작업 스레드에서 불림
- Provider.warm(): 미리 준비(프로세스 띄우기 / SDK 불러오기). Provider.cancel(): 지금 답 만드는 것 중지
- Provider.close(): 상주 프로세스 정리 (다음 ask 때 같은 대화로 다시 시작). Provider.reset(): 새 대화
- prune_sessions(): 오래된 CLI 대화 기록 파일 정리 (시작할 때 한 번). clear_sessions(): 전부 지우기 ('기억 전부 지우기'용)
- clean_env(): 펫이 띄우는 프로세스의 기본 환경 (이 PC 의 다른 AI 계정 설정을 뺀 것)

속도 설정 cfg["ai"]["speed"] = fast | balanced | smart 가 모델과 생각 깊이를 정함 (speed_of 참고).
"""
import collections
import contextlib
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import characters
import proc
import settings
from settings import DATA_DIR, WORK_DIR, PROVIDERS, resource

WIN = sys.platform == "win32"
CLAUDE_HOME = DATA_DIR / "claude"     # 개인 Claude 로그인 정보 (다른 계정과 분리)
CODEX_HOME = DATA_DIR / "codex"       # 개인 ChatGPT 로그인 정보
PLAIN_DIR = DATA_DIR / "workspace-plain"   # 기억 추출 같은 단발 작업용 빈 폴더 (성격 파일이 없어야 함)
PORTABLE_NODE = settings.local_path("node")     # 관리자 권한 없이 설치되는 포터블 Node.js (로밍되지 않는 폴더)
NPM_CACHE = settings.LOCAL_DIR / "npm-cache"    # 설치할 때만 쓰고 바로 지우는 npm 캐시
NO_WINDOW = proc.NO_WINDOW
NPM_PKG = {"claude": "@anthropic-ai/claude-code", "codex": "@openai/codex"}
NODE_DIST = "https://nodejs.org/dist"           # 포터블 Node.js 를 받는 곳 (묶음 파일과 검증 목록 SHASUMS256.txt)
CLAUDE_API_URL = "https://api.anthropic.com"    # API 키 방식은 항상 공식 주소로만 보냄 (환경 변수의 다른 주소를 따르지 않음)
OPENAI_API_URL = "https://api.openai.com/v1"

# ---- 속도 설정: 모델 + 생각 깊이
SPEEDS = ("fast", "balanced", "smart")
CLAUDE_CLI_SPEED = {"fast": ("haiku", "low"), "balanced": ("sonnet", "medium"), "smart": ("opus", "medium")}
CLAUDE_API_SPEED = {"fast": ("claude-haiku-5-5", "low"), "balanced": ("claude-sonnet-5-5", "medium"),
                    "smart": ("claude-opus-5-5", "medium")}
CODEX_EFFORT = {"fast": "low", "balanced": None, "smart": "high"}     # None = Codex 기본값 그대로
OPENAI_EFFORT = {"fast": "low", "balanced": None, "smart": "high"}    # OpenAI API 키 방식도 같은 뜻 (None = 모델 기본값)
# ChatGPT(Codex) 대화는 명령 실행 도구를 끔: 켜 두면 묻지도 않고 이 PC 의 아무 파일이나 읽을 수 있음 (웹 도구는 그대로)
CODEX_NO_SHELL = ["-c", "features.shell_tool=false"]
# ChatGPT(Codex) 대화의 웹 검색 방식. None = Codex 기본값(OpenAI 가 모아둔 검색 색인, 실시간으로 페이지를 열지는 않음).
# "live" 로 바꾸면 실시간 검색 (더 최신이지만 느리고, 낯선 웹 페이지의 글이 그대로 모델에 들어감)
CODEX_CHAT_SEARCH = None
ONESHOT_CLAUDE = ("haiku", "low")               # 백그라운드 단발 작업은 항상 가장 싼 조합 (대화용 설정을 쓰지 않음)
ONESHOT_CLAUDE_API = ("claude-haiku-5-5", "low")
ONESHOT_SYSTEM = "텍스트에서 요청한 것만 목록으로 출력"
ONESHOT_SYSTEM_ASCII = "Output only the list that the text asks for. No extra words."   # .cmd 를 거쳐 실행될 때 (한글 인자 깨짐 방지)
CHAT_TOOLS = "WebSearch,WebFetch"
PERSONA_FILE = "persona.md"                     # Claude CLI 에 시스템 프롬프트로 넘기는 성격 파일

# ---- 기다리는 한도 (초)
IDLE_LIMIT = 120        # 이 시간 동안 아무 소식(글자, 도구 사용, 진행 이벤트)도 없으면 포기
TURN_LIMIT = 600        # 한 번의 답 전체 한도
ONESHOT_LIMIT = 180     # 단발 작업 한도
CANCEL_GRACE = 1.5      # 중지 요청 뒤 이 시간 안에 작업 스레드가 못 끝내면 대신 끝냄

STATUS_SEARCH = "웹에서 찾는 중"
STATUS_FETCH = "페이지 읽는 중"
STATUS_THINK = "생각 중"
CANCEL_TEXT = "알겠어, 멈출게!"    # 중지된 턴의 done(answer, True) 에 들어가는 문구
MAX_CONTINUE = 3        # API: 서버 쪽 웹 검색이 길어져 멈췄을 때(pause_turn) 이어 달리는 횟수
FALLBACK_BETA = "server-side-fallback-2026-07-01"


def speed_of(cfg):
    """설정의 속도값. 없거나 모르는 값이면 balanced"""
    s = (cfg.get("ai") or {}).get("speed")
    return s if s in SPEEDS else "balanced"


class ProviderError(RuntimeError):
    """모델이나 CLI 가 직접 알려준 오류 (사용량 한도, 로그인 필요, 거절 등). 다시 시도하지 않고 바로 보여줌"""


class SessionLost(RuntimeError):
    """상주 프로세스 자체가 죽음 (파이프 끊김, 실행 실패). 이때만 단발 호출로 대신함"""


class Cancelled(RuntimeError):
    """사용자가 중지함"""


class TurnTimeout(RuntimeError):
    """너무 오래 아무 소식이 없음"""


# ================================================================== 계정 분리: 이 PC 의 다른 AI 설정을 섞지 않기
# 펫은 자기 폴더에 저장된 로그인과 설정 창에 넣은 키만 씀. 사용자의 셸에 회사 계정 토큰(CLAUDE_CODE_OAUTH_TOKEN),
# 다른 API 주소(ANTHROPIC_BASE_URL / OPENAI_BASE_URL), Bedrock·Vertex 전환 값 등이 있으면 그쪽이 펫의 로그인보다 우선해서
# 개인 기억·일정이 회사 계정으로 나가게 됨 → 펫이 띄우는 모든 프로세스와 SDK 에서 뺌. (프록시·인증서 값은 그대로 둠)
# 펫 본체(mochi.pyw)도 시작할 때 지우지만, 이 모듈은 그것에 기대지 않음
_VENDOR_PREFIXES = ("ANTHROPIC_", "OPENAI_", "CODEX_", "CLAUDE_CODE_", "CLAUDECODE", "CLAUDE_AGENT", "CLAUDE_EFFORT",
                    "CLAUDE_PID", "CLAUDE_CONFIG_DIR")
# 위 접두어로 시작해도 남겨두는 것: 어느 계정·어느 주소를 쓸지와는 무관하고, 회사 PC 에서 인터넷에 나가는 길
# (프록시)과 믿을 인증서를 정하는 값. 빼면 사용자의 터미널에서는 되는 CLI 가 펫에서만 인증서 오류로 안 됨.
# (HTTPS_PROXY, NODE_EXTRA_CA_CERTS, SSL_CERT_FILE 처럼 접두어가 없는 값은 원래 건드리지 않음)
_VENDOR_KEEP = ("CLAUDE_CODE_GIT_BASH_PATH",        # Claude Code 가 쓸 bash 위치
                "CLAUDE_CODE_CLIENT_CERT", "CLAUDE_CODE_CLIENT_KEY", "CLAUDE_CODE_CLIENT_KEY_PASSPHRASE",   # 회사 프록시용 인증서
                "CLAUDE_CODE_CERT_STORE", "CODEX_CA_CERTIFICATE",                                           # 믿을 인증 기관 목록
                "CLAUDE_CODE_HTTP_PROXY", "CLAUDE_CODE_HTTPS_PROXY", "CLAUDE_CODE_PROXY_RESOLVES_HOSTS")    # 프록시
_env_lock = threading.Lock()


def _vendor_var(name):
    u = name.upper()
    return u.startswith(_VENDOR_PREFIXES) and u not in _VENDOR_KEEP


def clean_env(env=None):
    """펫이 띄우는 프로세스의 기본 환경: 지금 환경(또는 env)에서 AI 회사 관련 변수를 뺀 것.
    펫 전용 값(CLAUDE_CONFIG_DIR, CODEX_HOME ...)은 이걸 받은 쪽에서 그 뒤에 넣음"""
    e = {k: v for k, v in (os.environ if env is None else env).items() if not _vendor_var(k)}
    if WIN:     # cmd.exe (npm.cmd 같은 셸 스크립트)가 '현재 폴더'에 놓인 node.exe 등을 먼저 집지 않게
        e["NoDefaultCurrentDirectoryInExePath"] = "1"
    return e


@contextlib.contextmanager
def _vendor_env_hidden():
    """API 키 방식의 SDK 는 만들어질 때 환경 변수에서 주소·추가 헤더·조직 id 등을 집어옴 → 그 순간에만 감춤.
    (값을 아예 지우지는 않음: 펫이 아닌 프로그램이 이 모듈을 불러 쓸 때 그 프로그램의 환경을 바꾸지 않으려고)"""
    with _env_lock:
        hidden = {k: os.environ.pop(k) for k in list(os.environ) if _vendor_var(k)}
        try:
            yield
        finally:
            os.environ.update(hidden)


# ================================================================== 실행 파일 찾기 / 설치
_npm_prefix = None
_NPM_NAMES = ("npm.cmd", "npm.exe") if WIN else ("npm",)    # npm.exe: Volta 같은 Node 관리 도구가 PATH 에 두는 형태
_found_dirs = []        # macOS / Linux: CLI 를 찾은 폴더들 (그 CLI 가 node 를 찾을 수 있게 PATH 에 넣어줌)


def _sys_tool(name):
    """Windows 기본 도구의 전체 경로. 이름만 주고 실행하면 윈도우는 펫 실행 파일이 놓인 폴더부터 찾아서,
    다운로드 폴더에 놓인 같은 이름의 파일이 대신 실행될 수 있음"""
    return os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", name)


def _norm_dir(p):
    return os.path.normcase(os.path.normpath(p))


def _unsafe_dirs():
    """실행 파일을 찾으면 안 되는 폴더: 현재 폴더와, 펫 실행 파일(Mochi.exe)이 놓인 폴더.
    둘 다 '다운로드' 같은 곳일 수 있어서, 거기 놓인 claude.cmd / npm.cmd / node.exe 를 진짜 도구로 여기면 안 됨"""
    dirs, out = [], set()
    try:
        dirs.append(os.getcwd())
    except OSError:
        pass
    if getattr(sys, "frozen", False):
        dirs.append(os.path.dirname(sys.executable))
    for d in dirs:
        for f in (os.path.abspath, os.path.realpath):       # 바로가기(링크)로 가리킨 경우까지
            try:
                out.add(_norm_dir(f(d)))
            except (OSError, ValueError):
                pass
    return out


def _trusted(path, bad=None):
    """찾은 실행 파일을 써도 되는지: 전체 경로여야 하고, 위의 폴더들 바로 안에 있으면 안 됨"""
    path = str(path or "")
    if not path or not os.path.isabs(path):
        return False
    bad = _unsafe_dirs() if bad is None else bad
    d = os.path.dirname(path)
    try:
        return _norm_dir(d) not in bad and _norm_dir(os.path.realpath(d)) not in bad
    except (OSError, ValueError):
        return False


def _which(*names):
    """PATH 에서 실행 파일 찾기 (앞에 적은 이름이 우선). shutil.which 를 쓰지 않는 이유: Windows 에서는 현재 폴더를
    맨 먼저 보고, PATH 에 '.' 같은 상대 경로가 들어 있으면 그것도 그대로 따름"""
    bad = _unsafe_dirs()
    dirs = [d for d in (x.strip().strip('"') for x in os.environ.get("PATH", "").split(os.pathsep))
            if d and os.path.isabs(d) and _norm_dir(d) not in bad]
    for n in names:
        for d in dirs:
            p = os.path.join(d, n)
            if os.path.isfile(p) and (WIN or os.access(p, os.X_OK)) and _trusted(p, bad):
                return p
    return ""


def _node_bin():
    """포터블 Node 의 실행 파일 폴더 (Windows 는 폴더 바로 아래, 그 밖에는 bin/)"""
    return PORTABLE_NODE if WIN else PORTABLE_NODE / "bin"


def _unix_dirs():
    """macOS / Linux 에서 node 와 CLI 가 흔히 놓이는 곳. 화면에서 실행한 앱의 PATH 는 /usr/bin:/bin 정도뿐이라
    (터미널에서 잡아주는 Homebrew 등의 경로가 없음) 직접 살펴봐야 함"""
    home = Path.home()
    return [home / ".local" / "bin", _node_bin(), Path("/opt/homebrew/bin"), Path("/usr/local/bin"),
            home / ".npm-global" / "bin", home / ".claude" / "local"]


def portable_npm():
    d = _node_bin()
    npm, node = (d / "npm.cmd", d / "node.exe") if WIN else (d / "npm", d / "node")
    return str(npm) if npm.exists() and node.exists() else ""


def npm_cmd():
    p = _which(*_NPM_NAMES)
    if not p and not WIN:       # PATH 가 짧은 경우 (macOS 앱): 흔한 설치 위치에서 직접 찾음
        p = next((str(d / "npm") for d in _unix_dirs() if (d / "npm").is_file() and (d / "node").exists()), "")
    return p or portable_npm()


def has_node():
    return bool(npm_cmd())


def npm_prefix():
    global _npm_prefix
    if _npm_prefix is None:
        _npm_prefix = ""
        try:
            npm = npm_cmd()
            if npm:
                p = subprocess.run([npm, "prefix", "-g"], capture_output=True, text=True, env=node_env(),
                                   timeout=20, creationflags=NO_WINDOW)
                if p.returncode == 0:
                    _npm_prefix = p.stdout.strip()
        except Exception:
            pass
    return _npm_prefix


def _found(path):
    """찾은 실행 파일. macOS / Linux 에서는 그 폴더를 기억해둠 (node_env 가 PATH 에 넣어줌)"""
    d = os.path.dirname(path)
    if not WIN and d not in _found_dirs:
        _found_dirs.append(d)
    return path


def find_cmd(name, override=""):
    """CLI 실행 파일 찾기 (설정값 → PATH → 알려진 설치 폴더 → npm 전역 폴더). 못 찾으면 "".
    전체 경로가 아니거나 현재 폴더·펫 실행 파일 폴더에 놓인 것은 쓰지 않음 (_trusted). 설정값은 전체 경로일 때만 따름"""
    if override and os.path.isabs(override) and os.path.isfile(override):
        return _found(override)
    # Windows: 확장자 없는 같은 이름의 파일(npm 이 같이 두는 셸 스크립트)은 실행할 수 없으므로 찾지 않음
    p = _which(*((name + ".cmd", name + ".exe") if WIN else (name,)))
    if p:
        return _found(p)
    if WIN:
        cands = [Path.home() / ".local" / "bin" / f"{name}.exe",          # 네이티브 설치기 (Node 불필요)
                 PORTABLE_NODE / f"{name}.cmd",                            # 포터블 Node로 설치한 것
                 Path(os.environ.get("APPDATA", "")) / "npm" / f"{name}.cmd"]
    else:
        cands = [d / name for d in _unix_dirs()]
    for c in cands:
        if c.is_file() and _trusted(c):
            return _found(str(c))
    pre = npm_prefix()        # 마지막 수단 (npm 을 한 번 실행해야 해서 느림)
    if pre:
        c = (Path(pre) / f"{name}.cmd") if WIN else (Path(pre) / "bin" / name)
        if c.is_file() and _trusted(c):
            return _found(str(c))
    return ""


def node_env():
    """CLI·npm 을 띄울 때의 환경: clean_env() + node 를 찾을 수 있는 PATH.
    포터블 Node 가 있으면 PATH 앞에 붙이고, macOS / Linux 에서는 흔한 설치 폴더와 CLI 를 찾은 폴더를 뒤에 덧붙임
    (npm 으로 깐 CLI 는 'env node' 로 시작하는 스크립트라, 앱의 짧은 PATH 로는 node 를 못 찾음)"""
    env = clean_env()
    dirs = [x for x in env.get("PATH", "").split(os.pathsep) if x]
    if portable_npm():
        dirs.insert(0, str(_node_bin()))
    if not WIN:
        for d in [str(x) for x in _unix_dirs()] + list(_found_dirs):
            if d not in dirs and os.path.isdir(d):
                dirs.append(d)
    env["PATH"] = os.pathsep.join(dirs)
    return env


def _npm_install_args(name):
    """npm 설치 명령. 경로가 들어가는 옵션은 인자로 넘기지 않음: npm.cmd 는 cmd.exe 를 거쳐 실행돼서, 사용자 폴더 이름에
    & 같은 글자가 있으면 인자가 거기서 잘림 → 캐시 위치 등은 환경 변수로 전달 (_npm_env)"""
    return [npm_cmd(), "install", "-g", NPM_PKG[name]]


def _npm_env():
    """전용 캐시를 쓰고(끝나면 지움) 불필요한 검사는 끔 → 사용자 PC 의 npm 캐시에 흔적을 남기지 않음"""
    env = node_env()
    env["npm_config_cache"] = str(NPM_CACHE)
    env["npm_config_audit"] = "false"
    env["npm_config_fund"] = "false"
    if not WIN:     # macOS / Linux: 시스템 npm 의 전역 폴더(/usr/local 등)는 관리자 권한이 필요할 수 있음 → 항상 펫 전용 폴더에 설치
        env["npm_config_prefix"] = str(PORTABLE_NODE)
    return env


def _drop_npm_cache():
    shutil.rmtree(NPM_CACHE, ignore_errors=True)


# ---- 도우미 프로세스를 자손까지 한 번에 끝내기
# CLI 는 보통 한 겹 더 띄움 (node → 실제 실행 파일). 바로 아래 자식만 끝내면 그 아래 프로세스가 파이프를 쥔 채 계속 돌아서
# 중지한 답이 끝까지 만들어지거나, 막혀 있던 쓰기·읽기가 풀리지 않음 → 띄울 때 묶어두고(_own_tree) 끝낼 때 묶음째 끝냄(_end)
_GROUP_KW = {} if WIN else {"start_new_session": True}     # Windows 가 아니면 자기만의 프로세스 그룹으로 띄움


class _Job:
    """Windows 작업 개체 하나 = 도우미 프로세스 하나와 그 자손들. 펫 전체 묶음(proc.tie) 안에 겹쳐 들어가므로
    반드시 proc.tie 다음에 만듦. 만들지 못하면 h 가 None → 그때는 바로 아래 자식만 끝내는 방식으로 동작"""
    _k32 = None

    @classmethod
    def _api(cls):
        if cls._k32 is None:
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)      # 다른 모듈의 함수 설정과 섞이지 않게 따로 불러옴
            k.CreateJobObjectW.restype = wintypes.HANDLE
            k.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
            k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            k.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
            k.CloseHandle.argtypes = [wintypes.HANDLE]
            cls._k32 = k
        return cls._k32

    def __init__(self, popen):
        self.h = None
        try:
            k = self._api()
            h = k.CreateJobObjectW(None, None)
            if h and k.AssignProcessToJobObject(h, int(popen._handle)):
                self.h = h
            elif h:
                k.CloseHandle(h)
        except Exception:
            pass

    def kill(self):
        """묶음 안의 프로세스를 전부 바로 끝냄 (이미 끝났어도 문제없음)"""
        if self.h:
            self._k32.TerminateJobObject(self.h, 1)

    def __del__(self):      # 프로세스 객체가 사라질 때 핸들도 닫음 (닫는다고 프로세스가 끝나지는 않음)
        try:
            if self.h:
                self._k32.CloseHandle(self.h)
        except Exception:
            pass
        self.h = None


def _own_tree(p):
    """방금 띄운 프로세스를 '자손까지 한 번에 끝낼 수 있게' 표시. Popen 에 **_GROUP_KW 를 준 프로세스에만 씀"""
    p._tree = _Job(p) if WIN else True


def _close_quietly(f):
    try:
        f.close()
    except Exception:
        pass


def _end(p, stdin=True):
    """프로세스를 자손까지 바로 끝냄. 예외 없음, 기다리지 않음 → 화면 스레드에서 불러도 멈추지 않음.
    순서가 중요: 먼저 끝내야, 아직 입력을 읽지 않는 CLI 에 긴 질문을 쓰다 멈춰 있던 작업 스레드가 풀림
    (파이프는 4KB 쯤만 담아서, 그보다 긴 글은 상대가 읽을 때까지 쓰기가 멈춤).
    입력을 닫는 일은 그 쓰기가 쥔 잠금을 기다릴 수 있어서 따로 스레드에서 함. 닫아두면 묶지 못한 자손도 입력이 끝난 걸 보고
    스스로 끝남. stdin=False: communicate() 가 입력을 직접 다루는 단발 프로세스"""
    try:
        tree = getattr(p, "_tree", None)
        if isinstance(tree, _Job):
            tree.kill()
        elif tree and p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
    except Exception:
        pass
    try:
        p.kill()
    except Exception:
        pass
    if stdin and p.stdin:
        try:
            threading.Thread(target=_close_quietly, args=(p.stdin,), daemon=True).start()
        except Exception:
            pass


def _reap(p, pipe):
    """읽기 스레드의 마무리: 파이프를 닫고, 끝난 프로세스의 종료 코드를 거둠 (핸들이 남지 않게)"""
    try:
        pipe.close()
    except Exception:
        pass
    if p is not None:
        try:
            p.wait(timeout=5)
        except Exception:
            pass


def _taskkill(p):
    """작업 개체로 묶지 않은 프로세스를 윈도우 도구로 끝냄: 그 프로세스와, 지금 살아 있는 부모-자식 줄로 이어진 자손까지
    (0.5초쯤 걸리므로 화면 스레드에서 직접 부르지 않음)"""
    try:
        subprocess.run([_sys_tool("taskkill.exe"), "/PID", str(p.pid), "/T", "/F"], capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=8, creationflags=NO_WINDOW)
    except Exception:
        pass
    try:
        p.kill()
    except Exception:
        pass


_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_LOCAL_URL = re.compile(r"https?://(localhost|127\.0\.0\.1|\[::1\])([:/]|$)", re.I)


class BackgroundProc:
    """창 없이 실행되는 CLI 작업 (로그인/설치). 출력은 줄 단위로 모으고 URL은 따로 기억.
    tie=True 면 펫이 끝날 때 같이 끝남. 로그인은 tie=False: 로그인 도우미가 띄운 브라우저까지 같은 묶음에 들어가
    펫을 끄거나 로그인을 취소할 때 사용자의 브라우저가 같이 꺼지는 일을 막기 위해서.
    env: 기본 환경(clean_env) 위에 얹을 값. cleanup: 프로세스가 끝난 뒤 한 번 불리는 정리 함수"""

    def __init__(self, args, env=None, cwd=None, tie=True, cleanup=None):
        e = clean_env()         # 이 PC 의 다른 AI 계정 설정은 빼고 시작 (os.environ 을 그대로 깔면 env 에서 뺀 값이 되살아남)
        e.update(env or {})
        self.lines = []
        self.url = None
        self._cleanup = cleanup
        self._tied = tie
        self.proc = subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=e, cwd=cwd, text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=NO_WINDOW, **_GROUP_KW)
        if tie:
            proc.tie(self.proc)
        # stop() 이 자손까지 기다리지 않고 끝낼 수 있게 따로 묶어둠. 단, Windows 의 로그인 도우미(tie=False)는 묶지 않음:
        # 묶음에는 '도우미 → 잠깐 뜨는 실행기 → 브라우저' 처럼 중간 프로세스가 이미 끝난 자손까지 들어가서,
        # 로그인을 취소하면 그때 새로 뜬 사용자의 브라우저(열어둔 탭 전부)가 같이 꺼짐 → stop() 에서 taskkill 로 끝냄
        # (taskkill /T 는 지금 살아 있는 부모-자식 줄만 따라가서 그런 브라우저는 건드리지 않음).
        # macOS 에서는 브라우저가 도우미의 자손으로 뜨지 않으므로(시스템이 대신 띄움) 묶어도 됨
        if tie or not WIN:
            _own_tree(self.proc)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self.proc.stdout:
                line = _ANSI.sub("", line).rstrip()         # 색 표시용 제어 문자는 뺌 (주소 끝에 붙어 들어가지 않게)
                if line:
                    self.lines.append(line)
                for u in re.findall(r"https?://[^\s\"'<>]+", line):
                    # 로그인 도우미는 자기 PC 안의 임시 주소(localhost)를 먼저 찍고 진짜 로그인 주소를 나중에 찍음
                    # → 처음 나온 주소를 쓰되, 그게 localhost 였으면 뒤에 나온 바깥 주소로 바꿈
                    if not self.url or (_LOCAL_URL.match(self.url) and not _LOCAL_URL.match(u)):
                        self.url = u.rstrip(".,)")
        except Exception:
            pass
        try:
            self.proc.wait(timeout=30)      # 출력이 끝났으면 곧 종료됨 → 종료 코드를 거둠
        except Exception:
            pass
        for f in (self.proc.stdout, self.proc.stdin):
            try:
                f.close()
            except Exception:
                pass
        if self._cleanup:
            try:
                self._cleanup()
            except Exception:
                pass

    def alive(self):
        return self.proc.poll() is None

    @property
    def returncode(self):
        return self.proc.returncode

    @property
    def status(self):
        return self.lines[-1] if self.lines else "진행 중..."

    def send(self, text):
        try:
            self.proc.stdin.write(text.strip() + "\n")
            self.proc.stdin.flush()
        except Exception:
            pass

    def stop(self):
        """도우미를 자손까지 끝냄. 기다리지 않고 바로 반환: 설정 창이 화면 스레드에서 부르므로 여기서 기다리면 창이 멈춤
        (예전에는 taskkill 이 끝나길 기다려서 로그인 취소·저장 때마다 0.5초쯤 멈췄음).
        alive() / returncode 는 프로세스가 실제로 끝난 뒤에 바뀜 (설치·로그아웃은 곧바로, 로그인 도우미는 0.5초쯤 뒤)"""
        p = self.proc
        try:
            if p.poll() is not None and not self._tied:
                return      # 이미 끝난 로그인 도우미: 남아 있는 건 사용자가 쓰는 브라우저뿐일 수 있으니 건드리지 않음
            if WIN and not getattr(getattr(p, "_tree", None), "h", None):
                # 로그인 도우미(일부러 묶지 않음), 또는 묶지 못한 드문 경우: 다른 스레드에서 taskkill.
                # daemon 스레드가 아님: 펫을 끄는 길에 불렸어도 taskkill 이 실제로 실행된 뒤에 펫이 끝나야 도우미가 남지 않음
                threading.Thread(target=_taskkill, args=(p,)).start()
            else:
                _end(p, stdin=False)
        except Exception:
            pass

    def tail(self, n=6):
        return "\n".join(self.lines[-n:])


def _node_archive(ver):
    """내려받을 Node.js 묶음 파일 이름 (Windows: zip 안에 node.exe / npm.cmd, 그 밖: tar.gz 안에 bin/node, bin/npm)"""
    if WIN:
        return f"node-{ver}-win-x64.zip"
    import platform
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    return f"node-{ver}-{'darwin' if sys.platform == 'darwin' else 'linux'}-{arch}.tar.gz"


def _listed_sha(sums, fn):
    """SHASUMS256.txt (한 줄에 '해시  파일이름') 에서 그 파일의 SHA-256. 없으면 None"""
    for line in (sums or "").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == fn and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            return parts[0].lower()
    return None


def _unpack_node(buf, fn, dest):
    """받은 묶음 파일(메모리)을 dest 에 풂"""
    buf.seek(0)
    if fn.endswith(".zip"):
        import zipfile
        with zipfile.ZipFile(buf) as z:
            z.extractall(dest)
    else:
        import tarfile
        with tarfile.open(fileobj=buf, mode="r:*") as t:       # gz / xz 모두
            t.extractall(dest, filter="data")                   # 폴더 밖으로 나가는 경로·특수 파일은 거부


def _make_runnable(folder):
    """macOS / Linux: 실행 권한이 빠져 있으면 node / npm 이 실행되지 않음 → bin 안의 파일에 실행 권한을 줌"""
    if WIN:
        return
    try:
        for f in folder.iterdir():
            try:
                f.chmod(f.stat().st_mode | 0o755)
            except OSError:
                pass
    except OSError:
        pass


class InstallJob:
    """Node.js가 없을 때: 포터블 Node.js 내려받기 → 압축 풀기 → npm으로 CLI 설치 (창 없음, 관리자 권한 불필요)"""

    def __init__(self, name):
        self.name = name
        self.status = "준비 중..."
        self.returncode = None
        self.lines = []
        threading.Thread(target=self._run, daemon=True).start()

    def alive(self):
        return self.returncode is None

    def tail(self, n=6):
        return "\n".join(self.lines[-n:])

    def _log(self, s):
        self.status = s
        self.lines.append(s)

    def _run(self):
        import hashlib
        import io
        import requests
        try:
            if not portable_npm():
                self._log("Node.js 최신 LTS 버전 확인 중...")
                idx = requests.get(f"{NODE_DIST}/index.json", timeout=30).json()
                ver = next(e["version"] for e in idx if e.get("lts"))
                fn = _node_archive(ver)
                self._log(f"Node.js {ver} 내려받는 중... 0%")
                r = requests.get(f"{NODE_DIST}/{ver}/{fn}", stream=True, timeout=60)
                r.raise_for_status()
                total = int(r.headers.get("content-length") or 0)
                buf, got, sha = io.BytesIO(), 0, hashlib.sha256()
                for chunk in r.iter_content(1 << 16):
                    buf.write(chunk)
                    sha.update(chunk)
                    got += len(chunk)
                    if total:
                        self.status = f"Node.js {ver} 내려받는 중... {got * 100 // total}%"
                # 풀기 전에 확인: 같은 폴더에 공개된 검증 목록의 값과 다르면(중간에 끊김·바뀜) 실행 파일로 쓰지 않음
                self._log("내려받은 파일 확인 중...")
                try:
                    s = requests.get(f"{NODE_DIST}/{ver}/SHASUMS256.txt", timeout=30)
                    s.raise_for_status()
                    want = _listed_sha(s.text, fn)
                except Exception:
                    want = None
                if not want:
                    raise RuntimeError("Node.js 파일의 검증 정보(SHASUMS256)를 받지 못해서 설치를 멈췄어요. 잠시 뒤 다시 시도해 주세요")
                if sha.hexdigest() != want:
                    raise RuntimeError("내려받은 Node.js 파일이 공식 배포본과 달라서 설치를 멈췄어요 "
                                       "(네트워크 문제일 수 있어요). 다시 시도해 주세요")
                self._log("압축 푸는 중...")
                PORTABLE_NODE.parent.mkdir(parents=True, exist_ok=True)
                tmp = PORTABLE_NODE.parent / "node_tmp"      # 같은 드라이브 → 옮기기가 이름 바꾸기로 끝남
                shutil.rmtree(tmp, ignore_errors=True)
                _unpack_node(buf, fn, tmp)
                inner = next(p for p in tmp.iterdir() if p.is_dir())
                shutil.rmtree(PORTABLE_NODE, ignore_errors=True)
                shutil.move(str(inner), str(PORTABLE_NODE))
                shutil.rmtree(tmp, ignore_errors=True)
                _make_runnable(_node_bin())
                if not portable_npm():
                    raise RuntimeError("Node.js 압축 해제 결과가 이상해요")
            self._log(f"{NPM_PKG[self.name]} 설치 중... (1~2분)")
            p = subprocess.run(_npm_install_args(self.name), capture_output=True,
                               text=True, encoding="utf-8", errors="replace", env=_npm_env(),
                               timeout=600, creationflags=NO_WINDOW)
            if p.returncode != 0:
                self.lines += (p.stderr or p.stdout).strip().splitlines()[-8:]
                raise RuntimeError("npm 설치 실패")
            self._log("설치 완료")
            self.returncode = 0
        except Exception as e:
            self._log(f"실패: {str(e)[:200]}")
            self.returncode = 1
        finally:
            _drop_npm_cache()


def can_install(name):
    return True     # Node가 없어도 포터블로 받아서 설치 가능


def node_launch(cmd_path, pkg, entry):
    """.cmd 셸 스크립트를 거치지 않고 node.exe로 직접 실행 (Windows에서 한글 인자가 깨지는 것 방지).
    다른 OS 에서는 필요 없음 (None → 찾은 실행 파일을 그대로 씀)"""
    if not WIN or not os.path.isabs(str(cmd_path or "")):
        return None         # 전체 경로가 아니면(못 찾아서 "" 인 경우 포함) 옆 폴더를 '현재 폴더' 기준으로 뒤지게 되므로 그만둠
    try:
        d = Path(cmd_path).parent
        js = d / "node_modules" / pkg / entry
        node = str(d / "node.exe")
        node = node if os.path.isfile(node) and _trusted(node) else _which("node.exe")
        if js.exists() and node:
            return [node, str(js)]
    except Exception:
        pass
    return None


def install_cli(name):
    """시스템/포터블 npm이 있으면 그걸로, 없으면 포터블 Node를 내려받아 설치 (전부 입력 없이 자동)"""
    if has_node():
        return BackgroundProc(_npm_install_args(name), env=_npm_env(), cleanup=_drop_npm_cache)
    return InstallJob(name)


# ================================================================== 성격(시스템 프롬프트) 파일
def system_prompt(cfg):
    pet = cfg["pet"]
    c = characters.get(pet.get("character", "mochi"))
    text = resource("prompts/system.md").read_text(encoding="utf-8")
    for k, v in (("{name}", pet.get("name") or c["name"]), ("{story}", c.get("story", "")),
                 ("{traits}", c.get("traits", "") or "없음"), ("{voice}", c.get("voice", ""))):
        text = text.replace(k, v)
    return text.replace("{{", "{").replace("}}", "}")


def _write_if_changed(path, text):
    """내용이 달라졌을 때만 씀 (매번 다시 쓰면 디스크와 백신 검사를 쓸데없이 깨움). 반환: 썼는지"""
    try:
        if path.read_text(encoding="utf-8") == text:
            return False
    except (OSError, ValueError):
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return True


def write_workspace(cfg, claude_md=True):
    """CLI 에이전트가 읽는 성격 파일. persona.md = Claude 시스템 프롬프트, AGENTS.md = Codex.
    claude_md=False: 성격을 시스템 프롬프트로 직접 넘기는 경우 → CLAUDE.md 가 있으면 같은 내용이 두 번 들어가므로 지움"""
    text = system_prompt(cfg)
    for fn in (PERSONA_FILE, "AGENTS.md") + (("CLAUDE.md",) if claude_md else ()):
        _write_if_changed(WORK_DIR / fn, text)
    if not claude_md:
        try:
            (WORK_DIR / "CLAUDE.md").unlink(missing_ok=True)
        except OSError:
            pass


# ================================================================== CLI 가 지원하는 옵션 확인 (실행 파일마다 한 번)
_CLAUDE_OPTIONAL = ("--effort", "--tools", "--strict-mcp-config", "--disable-slash-commands",
                    "--system-prompt-file", "--system-prompt", "--no-session-persistence")
_CODEX_EXEC_OPTIONAL = ("--ephemeral", "--skip-git-repo-check")
_caps_cache = {}
_caps_lock = threading.Lock()


def _help_text(args, env):
    try:
        p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, env=env, timeout=15, creationflags=NO_WINDOW)
        return (p.stdout or "") + "\n" + (p.stderr or "")
    except Exception:
        return ""


def _caps(launch, help_args, optional, env, marker):
    """도움말에 나오는 옵션만 골라 기억. 도움말을 못 읽으면 최신 버전으로 보고 전부 켬
    (틀렸으면 실행할 때 'unknown option' 오류를 보고 하나씩 뺌 → _drop_flag)"""
    key = tuple(launch)
    with _caps_lock:
        caps = _caps_cache.get(key)
        if caps is None:
            text = _help_text(list(launch) + help_args, env)
            if marker not in text:
                caps = set(optional)
            else:
                caps = {f for f in optional if re.search(re.escape(f) + r"(?![\w-])", text)}
                if "--system-prompt[-file]" in text:        # 도움말에는 이 형태로만 언급됨
                    caps.add("--system-prompt-file")
            _caps_cache[key] = caps
        return caps


def _drop_flag(caps, message):
    """오류 문구가 '모르는 옵션'이면 그 옵션을 지원 목록에서 뺌. 반환: 뺐는지 (뺐으면 다시 실행해볼 만함)"""
    m = re.search(r"unknown option\s+'?(--[\w-]+)", message or "", re.I) or \
        re.search(r"unexpected argument\s+'?(--[\w-]+)", message or "", re.I)
    if m and m.group(1) in caps:
        caps.discard(m.group(1))
        return True
    return False


def _last_json(text):
    for line in reversed((text or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except Exception:
                return None
    return None


def _tool_status(name):
    low = str(name or "").lower()
    if "search" in low:
        return STATUS_SEARCH
    if "fetch" in low or "open" in low:
        return STATUS_FETCH
    return STATUS_THINK


def _bare(prompt):
    """'[상황] ... [사용자] 말' 에서 사용자의 말만"""
    return prompt.split("\n\n[사용자]\n", 1)[-1]


def _has_code(low, *codes):
    """오류 문구에 그 상태 코드가 '따로 떨어진 숫자'로 들어 있는지. 포트(127.0.0.1:54010)·개수(214013) 속의 같은 숫자는 아님"""
    return any(re.search(r"(?<![\d.])" + c + r"(?!\d|\.\d)", low) for c in codes)


def _reason(msg, n):
    """오류 문구에서 보여줄 부분. API 오류는 앞쪽이 '{'type': 'error', ...' 같은 껍데기라, 안에 든 설명(message)을 꺼냄"""
    m = re.search(r"""['"]message['"]\s*:\s*(['"])(.+?)\1\s*[,}]""", msg)
    return (m.group(2) if m else msg)[:n]


# ================================================================== base
class _Turn:
    """진행 중인 질문 하나: 콜백, 중지 표시, 끝났는지"""

    def __init__(self, text="", done=None, on_delta=None, on_status=None):
        self.text = text
        self.done = done
        self.on_delta = on_delta
        self.on_status = on_status
        self.cancelled = threading.Event()
        self.finished = False
        self.streamed = 0           # 지금까지 내보낸 글자 조각 수
        self._last_status = None

    def delta(self, piece):
        if not piece or self.finished or self.cancelled.is_set():
            return
        self.streamed += 1
        self._last_status = None    # 글자가 나온 뒤 다시 조용해지면 상태를 또 알림
        if self.on_delta:
            try:
                self.on_delta(piece)
            except Exception:
                pass

    def status(self, text):
        if not self.on_status or text == self._last_status or self.finished or self.cancelled.is_set():
            return
        self._last_status = text
        try:
            self.on_status(text)
        except Exception:
            pass


class Provider:
    name = ""
    needs = ""      # 설정 화면 안내

    def __init__(self, cfg):
        self.cfg = cfg
        self.ai = cfg["ai"]
        self.pet_name = cfg["pet"]["name"]
        self.system = system_prompt(cfg)
        self.speed = speed_of(cfg)
        self.busy = False
        self.history = []   # API 방식: [(role, text)]  (사용자의 말만, [상황] 은 넣지 않음)
        self.session = None  # CLI 방식: 세션 id (None = 아직 대화 전이거나 새 대화)
        self.turns = 0      # 이 대화에서 성공한 답의 수 (reset() 하면 0). 세션을 주기적으로 새로 시작할 때 참고용
        self._state = threading.Lock()      # busy / 진행 중인 턴 / 프로세스 핸들 교체용 (짧게만 잡음)
        self._turn = None

    def reset(self):
        """새 대화: 이력과 세션을 버리고 상주 프로세스도 정리"""
        self.history = []
        self.session = None
        self.turns = 0
        self.close()

    def close(self):
        """상주 프로세스 등 정리 (필요한 쪽에서 override)"""

    def warm(self):
        """미리 준비해두기 (바로 반환, 예외 없음). 필요한 쪽에서 override"""

    def _abort(self):
        """진행 중인 요청을 끊음 (다른 스레드에서 불림, 필요한 쪽에서 override)"""

    def _reply(self, prompt, turn):
        raise NotImplementedError

    def ask(self, text, context, done, on_delta=None, on_status=None):
        """질문 하나를 보냄. 이미 답을 만드는 중이면 False.
        context: 문자열 또는 인자 없는 함수(작업 스레드에서 계산 → 이 함수가 반환될 때 이미 busy=True).
        done(answer, is_error) / on_delta(조각) / on_status(짧은 진행 문구) 는 작업 스레드에서 호출됨.
        done 은 정확히 한 번 불리고, 그 직전에 busy 가 False 로 돌아감"""
        with self._state:
            if self.busy:
                return False
            self.busy = True
            turn = self._turn = _Turn(text, done, on_delta, on_status)

        def run():
            try:
                ctx = context() if callable(context) else context
                if turn.cancelled.is_set():
                    raise Cancelled()
                ans = self._reply(f"[상황]\n{ctx}\n\n[사용자]\n{text}", turn)
                if turn.cancelled.is_set():
                    raise Cancelled()
                self.turns += 1
                self._finish(turn, (ans or "").strip() or "...?", False)
            except Exception as e:
                self._finish(turn, CANCEL_TEXT if turn.cancelled.is_set() else self.friendly(e), True)

        try:
            threading.Thread(target=run, daemon=True).start()
        except Exception as e:
            self._finish(turn, self.friendly(e), True)
        return True

    def _finish(self, turn, answer, is_error):
        """턴을 끝냄 (한 번만). busy 를 먼저 내리고 done 을 부름"""
        with self._state:
            if turn.finished:
                return
            turn.finished = True
            if self._turn is turn:
                self._turn = None
                self.busy = False
        if turn.done:
            try:
                turn.done(answer, is_error)
            except Exception:
                pass

    def cancel(self):
        """지금 만들고 있는 답을 중지. 진행 중인 게 없으면 False.
        잠시 뒤 done(CANCEL_TEXT, True) 가 불리고 busy 가 False 가 됨. 중지된 턴은 다시 시도하지 않음"""
        with self._state:
            turn = self._turn
            if turn is None or turn.finished:
                return False
            turn.cancelled.set()
        # 작업 스레드가 네트워크 대기 등으로 바로 못 끝내는 경우를 대비한 보증. 끊는 일보다 먼저 걸어둠
        try:
            t = threading.Timer(CANCEL_GRACE, self._finish, (turn, CANCEL_TEXT, True))
            t.daemon = True
            t.start()
        except Exception:
            pass
        try:
            self._abort()
        except Exception:
            pass
        return True

    def oneshot(self, prompt):
        """대화와 완전히 분리된 단발 호출 (기억 추출 같은 백그라운드 작업용).
        이력·세션·상주 프로세스를 건드리지 않고, 도구 없이, 가장 싼 설정으로. 대화 중에 불러도 됨"""
        raise NotImplementedError

    def friendly(self, e):
        msg = str(e)
        low = msg.lower()
        if isinstance(e, Cancelled):
            return CANCEL_TEXT
        if isinstance(e, (subprocess.TimeoutExpired, TurnTimeout)) or "timed out" in low or "timeout" in low:
            return "너무 오래 걸려서 포기했어 ㅠㅠ"
        if isinstance(e, FileNotFoundError):
            return "AI 프로그램을 못 찾겠어. 설정에서 다시 연결해줘!"
        # 잔액이 없는 건 기다려도 안 풀림 → '조금 뒤에 다시' 가 아니라 결제를 확인하라고 알림
        if any(s in low for s in ("credit balance", "out of credits", "insufficient_quota", "exceeded your current quota",
                                  "billing")):
            return f"API 잔액(크레딧)이 부족해. 결제 설정을 확인해줘 ({_reason(msg, 100)})"
        if any(s in low for s in ("usage limit", "session limit", "weekly limit", "hit your limit", "limit reached",
                                  "reached your", "quota")):
            return f"사용량 한도에 걸렸어 ㅠㅠ 조금 뒤에 다시 물어봐 ({_reason(msg, 80)})"
        # 숫자는 '상태 코드'로 쓰였을 때만 (포트 번호·글자 수 같은 다른 숫자 속의 401 / 429 는 무시)
        if any(s in low for s in ("login", "log in", "logged in", "authenticat", "unauthorized", "oauth",
                                  "api key", "api_key", "credential")) or _has_code(low, "401"):
            return "로그인이 필요해! 설정 화면에서 연결해줘"
        if any(s in low for s in ("rate limit", "rate_limit", "ratelimit", "overloaded")) or _has_code(low, "429", "529"):
            return "지금 너무 바빠... 잠깐 뒤에 다시 물어봐"
        return f"머리가 아파... ({_reason(msg, 120)})"

    def test(self):
        """(성공 여부, 메시지). 실제 대화와 같은 경로로 한 번 물어봄. 이 객체의 대화 상태는 그대로 돌려놓음"""
        saved = (self.history, self.session)
        self.history, self.session = [], None
        try:
            self.close()
            ans = self._reply("[상황]\n연결 테스트 중\n\n[사용자]\n한 단어로 인사해줘", _Turn("한 단어로 인사해줘"))
            return True, (ans or "").strip()[:60]
        except Exception as e:
            return False, str(e)[:300]
        finally:
            self.close()
            self.history, self.session = saved

    @staticmethod
    def status(cfg):
        """(ok, 설명)"""
        return True, ""


# ================================================================== CLI 방식 공통 (상주 프로세스 + 단발 실행)
_WAKE = {"_wake": True}     # 대기 중인 작업 스레드를 깨우는 표시 (중지 요청)


class _Clock:
    """응답 대기 한도: 아무 소식 없이 IDLE_LIMIT 초, 또는 전체 TURN_LIMIT 초"""

    def __init__(self, total=None):
        self.end = time.monotonic() + (TURN_LIMIT if total is None else total)
        self.last = time.monotonic()

    def touch(self):
        self.last = time.monotonic()

    def left(self):
        now = time.monotonic()
        return min(self.last + IDLE_LIMIT - now, self.end - now)


class CLIProvider(Provider):
    proc = None         # 상주 프로세스 (없으면 None)
    _events = None      # 그 프로세스의 표준 출력에서 읽은 JSON 줄들 (끝나면 None 이 하나 들어옴)
    _errlines = None    # 표준 오류의 마지막 몇 줄 (끊겼을 때 이유를 알기 위해)
    _start_epoch = None  # warm() 이 불린 시점의 _epoch (그 뒤에 close() 가 불렸으면 띄우지 않기 위해)

    def __init__(self, cfg):
        super().__init__(cfg)
        self._lock = threading.RLock()   # 프로세스 시작과 턴 전체를 감싸는 잠금 → warm() 과 ask() 가 동시에 두 개를 띄우지 못함
        self._wlock = threading.Lock()   # 표준 입력 쓰기 (작업 스레드와 cancel() 이 같이 씀)
        self._epoch = 0                  # close() 가 불릴 때마다 증가 → 시작 도중에 닫힌 것을 알아챔
        self._oneprocs = set()           # 진행 중인 턴이 띄운 단발 프로세스 (중지할 때 같이 끝냄)

    # ---- 상주 프로세스
    def _spawn(self, args, cwd, env):
        epoch = self._epoch if self._start_epoch is None else self._start_epoch
        q, err = queue.Queue(), collections.deque(maxlen=30)
        try:
            p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, encoding="utf-8", errors="replace", bufsize=1,
                                 cwd=str(cwd), env=env, creationflags=NO_WINDOW, **_GROUP_KW)
        except FileNotFoundError:
            raise
        except OSError as e:
            raise SessionLost(f"실행 실패: {e}")
        proc.tie(p)         # 펫이 어떤 이유로 끝나든 같이 끝나게
        _own_tree(p)        # 중지·정리할 때 자손까지 한 번에 끝낼 수 있게 (proc.tie 다음이어야 함)

        def read_out():
            try:
                for line in p.stdout:
                    line = line.strip()
                    if line.startswith("{"):
                        try:
                            q.put(json.loads(line))
                        except Exception:
                            pass
            except Exception:
                pass
            q.put(None)
            _reap(p, p.stdout)

        def read_err():
            try:
                for line in p.stderr:
                    line = line.strip()
                    if line:
                        err.append(line)
            except Exception:
                pass
            _reap(None, p.stderr)

        threading.Thread(target=read_out, daemon=True).start()
        threading.Thread(target=read_err, daemon=True).start()
        with self._state:
            stale = self._epoch != epoch
            if not stale:
                self.proc, self._events, self._errlines = p, q, err
        if stale:           # 띄우는 사이에 close() 가 불림 → 남기지 않음
            _end(p)
            raise SessionLost("닫힘")

    def _alive(self):
        p = self.proc
        return p is not None and p.poll() is None

    def _kill(self):
        with self._state:
            p, self.proc = self.proc, None
        if p is not None:
            _end(p)

    def _lost_text(self):
        time.sleep(0.05)        # 표준 오류를 읽는 스레드가 마지막 줄을 담을 틈
        tail = " / ".join(list(self._errlines or [])[-4:])
        return ("세션이 끊어졌어: " + tail[-300:]) if tail else "세션이 끊어졌어"

    def _write(self, obj, patience=None):
        """상주 프로세스에 한 줄 보냄. CLI 가 입력을 읽지 않으면(아직 뜨는 중이거나 멈춤) 긴 글은 쓰기 자체가 멈추므로,
        한도(IDLE_LIMIT)가 지나면 프로세스를 끝내서 풀어줌 → 그때는 TurnTimeout (단발 호출로 다시 시도하지 않음).
        patience: 중지 요청처럼 화면 스레드에서 보낼 때의 짧은 한도(초). 그 안에 잠금을 못 잡으면 SessionLost"""
        p = self.proc
        if p is None:
            raise SessionLost("프로세스 없음")
        line = json.dumps(obj, ensure_ascii=False) + "\n"
        if not self._wlock.acquire(timeout=-1 if patience is None else patience):
            raise SessionLost("보내기 실패: 앞선 쓰기가 끝나지 않음")
        stuck = threading.Event()
        guard = threading.Timer(IDLE_LIMIT if patience is None else patience, lambda: (stuck.set(), _end(p)))
        guard.daemon = True
        try:
            try:
                guard.start()
            except Exception:
                pass                    # 감시 스레드를 못 띄워도 보내기는 함
            p.stdin.write(line)
            p.stdin.flush()
        except (OSError, ValueError) as e:
            if stuck.is_set():
                raise TurnTimeout("응답 시간 초과")
            raise SessionLost(f"보내기 실패: {e}")
        finally:
            guard.cancel()
            self._wlock.release()

    def _event(self, q, turn, clock):
        """다음 이벤트 하나. 프로세스가 죽으면 SessionLost, 중지 요청이면 Cancelled, 너무 조용하면 TurnTimeout"""
        while True:
            if turn is not None and turn.cancelled.is_set():
                raise Cancelled()
            left = clock.left()
            if left <= 0:
                raise TurnTimeout("응답 시간 초과")
            try:
                ev = q.get(timeout=left)
            except queue.Empty:
                continue
            if ev is _WAKE:
                continue
            if ev is None:
                if turn is not None and turn.cancelled.is_set():
                    raise Cancelled()
                raise SessionLost(self._lost_text())
            clock.touch()
            return ev

    def _drain(self):
        """턴 사이에 쌓인 이벤트를 비움. 반환: 프로세스가 끝났다는 표시(None)를 봤는지"""
        q, dead = self._events, False
        while q is not None:
            try:
                ev = q.get_nowait()
            except queue.Empty:
                break
            if ev is None:
                dead = True
        return dead

    def _start(self):
        raise NotImplementedError

    def _ensure(self):
        """상주 프로세스가 없거나 죽었으면 시작 (self._lock 을 잡은 상태에서 호출)"""
        if self._alive() and not self._drain():
            return
        self._start()

    def warm(self):
        """채팅창을 열 때 등: 상주 프로세스를 미리 띄워둠. 바로 반환, 여러 번 불러도 되고 답하는 중에 불러도 됨"""
        epoch = self._epoch

        def run():
            if not self._lock.acquire(blocking=False):      # 이미 시작 중이거나 답하는 중
                return
            try:
                if self._epoch == epoch:                    # 그 사이에 close() 가 불렸으면 띄우지 않음
                    self._start_epoch = epoch
                    self._ensure()
            except Exception:
                self._kill()
            finally:
                self._start_epoch = None
                self._lock.release()
        try:
            threading.Thread(target=run, daemon=True).start()
        except Exception:
            pass

    def _abort(self):
        with self._state:
            ones = list(self._oneprocs)
        for p in ones:
            _end(p, stdin=False)
        self._kill()
        q = self._events
        if q is not None:
            q.put(_WAKE)

    def close(self):
        """상주 프로세스를 끝냄 (세션 id 는 남겨서 다음 질문 때 같은 대화로 다시 시작).
        다른 스레드에서 불러도 됨. 답하는 중이면 그 턴은 중지된 것으로 끝남 (다시 시도하지 않음)"""
        with self._state:
            self._epoch += 1
            turn = self._turn
            if turn is not None and not turn.finished:
                turn.cancelled.set()
            ones = list(self._oneprocs)
            q = self._events
        for p in ones:
            _end(p, stdin=False)
        self._kill()
        if q is not None:
            q.put(_WAKE)

    # ---- 한 번 실행하고 끝나는 호출
    def _run_once(self, args, text, cwd, env, timeout, turn=None, background=False):
        """반환 (종료 코드, 표준 출력, 표준 오류). background=True 면 낮은 우선순위로 (펫 움직임을 방해하지 않게)"""
        Path(cwd).mkdir(parents=True, exist_ok=True)
        try:
            p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, encoding="utf-8", errors="replace", cwd=str(cwd), env=env,
                                 creationflags=NO_WINDOW | (proc.BELOW_NORMAL if background else 0), **_GROUP_KW)
        except FileNotFoundError:
            raise
        except OSError as e:
            raise SessionLost(f"실행 실패: {e}")
        proc.tie(p)
        _own_tree(p)
        if turn is not None:
            with self._state:
                self._oneprocs.add(p)
        end = time.monotonic() + timeout
        try:
            # 짧게 끊어 기다림: 중지되거나 한도가 지나면, 자손이 파이프를 쥐고 있더라도 더 기다리지 않고 바로 포기
            # (끝까지 기다리면 그동안 다음 질문이 잠금에 걸려 '생각 중' 에서 멈춤)
            while True:
                if turn is not None and turn.cancelled.is_set():
                    raise Cancelled()
                left = end - time.monotonic()
                if left <= 0:
                    raise TurnTimeout("응답 시간 초과")
                try:
                    out, err = p.communicate(text, timeout=min(0.25, left))
                    break
                except subprocess.TimeoutExpired:
                    text = None         # 입력은 첫 호출이 이미 보내는 중 (다시 넘기면 안 됨). 그동안 받은 출력은 잃지 않음
        finally:
            if p.poll() is None:
                _end(p, stdin=False)
            with self._state:
                self._oneprocs.discard(p)
        if turn is not None and turn.cancelled.is_set():
            raise Cancelled()
        return p.returncode, out or "", err or ""


# ================================================================== Claude CLI
class ClaudeCLI(CLIProvider):
    name = PROVIDERS["claude_cli"]

    @staticmethod
    def cmd(cfg):
        return find_cmd("claude", cfg["ai"].get("claude_cmd", ""))

    @staticmethod
    def env():
        # node_env() 에서 이 PC 의 다른 Claude 설정은 이미 빠져 있음: 회사 계정 토큰·API 키·다른 주소·Bedrock/Vertex 전환,
        # --model / --effort 를 덮어쓰는 값(ANTHROPIC_MODEL, CLAUDE_CODE_EFFORT_LEVEL), 다른 Claude Code 세션의 흔적
        env = node_env()
        env["CLAUDE_CONFIG_DIR"] = str(CLAUDE_HOME)     # 로그인은 펫 전용 폴더의 것만
        env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"    # claude.ai 계정에 연결된 커넥터(MCP)를 끌어오지 않음
        return env

    @staticmethod
    def logged_in(cfg):
        c = ClaudeCLI.cmd(cfg)
        if not c:
            return False
        try:
            p = subprocess.run([c, "auth", "status", "--json"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", env=ClaudeCLI.env(),
                               timeout=40, creationflags=NO_WINDOW)
            s = p.stdout
            data = json.loads(s[s.find("{"):s.rfind("}") + 1])
            return bool(data.get("loggedIn"))
        except Exception:
            return False

    @staticmethod
    def status(cfg):
        if not ClaudeCLI.cmd(cfg):
            return False, "Claude Code가 설치되어 있지 않아요"
        if not ClaudeCLI.logged_in(cfg):
            return False, "설치됨 · 로그인 필요"
        return True, "설치됨 · 로그인됨"

    @staticmethod
    def login(cfg):
        """브라우저가 자동으로 열림. 반환된 프로세스에 코드를 보낼 수도 있음"""
        CLAUDE_HOME.mkdir(exist_ok=True)
        return BackgroundProc([ClaudeCLI.cmd(cfg), "auth", "login"], env=ClaudeCLI.env(),
                              cwd=str(WORK_DIR), tie=False)

    @staticmethod
    def launch(cfg):
        """실행할 명령 (목록). 설치되어 있지 않으면 [""] — 실행하면 바로 오류가 남 (현재 폴더에서 대신 찾지 않음)"""
        c = ClaudeCLI.cmd(cfg)
        if WIN and os.path.isabs(c):
            exe = Path(c).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
            if exe.exists():        # .cmd 셸 스크립트 대신 실행 파일 직접
                return [str(exe)]
        return node_launch(c, "@anthropic-ai/claude-code", "cli.js") or [c]

    def _launch(self):
        if not self.cmd(self.cfg):
            raise FileNotFoundError("claude")
        return self.launch(self.cfg)

    def _caps(self, launch):
        return _caps(launch, ["--help"], _CLAUDE_OPTIONAL, self.env(), "--output-format")

    def _flags(self, launch, plain):
        """가볍게 띄우는 옵션. plain=False: 대화(웹 도구 두 개 + 성격), plain=True: 단발 작업(도구 없음, 가장 싼 모델).
        기본값으로 띄우면 코딩 에이전트용 도구 25개와 커넥터까지 실려서 메시지마다 2만 토큰 넘게 더 듦"""
        caps = self._caps(launch)
        shim = launch[0].lower().endswith((".cmd", ".bat"))     # 셸 스크립트를 거치면 한글 인자가 깨질 수 있음
        model, effort = ONESHOT_CLAUDE if plain else CLAUDE_CLI_SPEED[self.speed]
        tools = "" if plain else CHAT_TOOLS
        a = ["--model", model]      # 구독 로그인은 --model 이 없으면 가장 무거운 모델이 기본. API용 모델 설정은 여기서 안 씀
        if "--effort" in caps:
            a += ["--effort", effort]
        if "--tools" in caps:
            a += ["--tools", tools]             # 쓸 수 있는 도구 자체를 제한
        if tools:
            a += ["--allowedTools", tools]      # 그 도구들은 묻지 않고 쓰게 미리 허용
        for f in ("--strict-mcp-config", "--disable-slash-commands"):
            if f in caps:
                a.append(f)
        if plain:
            if "--system-prompt-file" in caps:
                f = PLAIN_DIR / "system.md"
                _write_if_changed(f, ONESHOT_SYSTEM)
                a += ["--system-prompt-file", str(f)]
            elif "--system-prompt" in caps:
                a += ["--system-prompt", ONESHOT_SYSTEM_ASCII if shim else ONESHOT_SYSTEM]
        elif "--system-prompt-file" in caps:
            write_workspace(self.cfg, claude_md=False)
            a += ["--system-prompt-file", str(WORK_DIR / PERSONA_FILE)]
        elif "--system-prompt" in caps and not shim:
            write_workspace(self.cfg, claude_md=False)
            a += ["--system-prompt", self.system]
        else:
            write_workspace(self.cfg)           # 옛 버전: 작업 폴더의 CLAUDE.md 로 성격 전달
        return a

    # ---- 상주 세션: 프로세스를 한 번 띄워두고 메시지마다 재사용 (시작 지연 제거) + 글자 단위 스트리밍
    def _start(self):
        self._kill()
        launch = self._launch()
        args = launch + ["-p", "--input-format", "stream-json", "--output-format", "stream-json",
                         "--verbose", "--include-partial-messages"] + self._flags(launch, False)
        if self.session:
            args += ["--resume", self.session]
        self._spawn(args, WORK_DIR, self.env())

    def _stream_turn(self, prompt, turn):
        self._ensure()
        if turn.cancelled.is_set():             # 띄우는 사이에 중지됨 → 질문을 보내지 않음
            raise Cancelled()
        q = self._events
        self._write({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": prompt}]}})
        parts, clock = [], _Clock()
        while True:
            ev = self._event(q, turn, clock)
            t = ev.get("type")
            if t == "system":
                if ev.get("subtype") == "init":
                    self.session = ev.get("session_id") or self.session
            elif t == "stream_event":
                e = ev.get("event") or {}
                et = e.get("type")
                if et == "content_block_delta":
                    d = e.get("delta") or {}
                    if d.get("type") == "text_delta" and d.get("text"):
                        parts.append(d["text"])
                        turn.delta(d["text"])
                elif et == "content_block_start":       # 글자가 안 나오는 구간에 들어감 → 뭘 하는 중인지 알림
                    cb = e.get("content_block") or {}
                    if cb.get("type") in ("tool_use", "server_tool_use"):
                        turn.status(_tool_status(cb.get("name")))
                    elif "thinking" in str(cb.get("type")):
                        turn.status(STATUS_THINK)
            elif t == "result":
                self.session = ev.get("session_id") or self.session
                if ev.get("is_error"):
                    raise ProviderError(str(ev.get("result") or ev.get("subtype") or "오류")[:300])
                final = ev.get("result")
                return final if final is not None else "".join(parts)

    def _call(self, prompt, resume, plain=False, turn=None):
        """한 번 실행하고 끝나는 방식. plain=False: 상주 세션이 죽었을 때의 대비책, plain=True: 단발 작업.
        모델이 알려준 오류는 ProviderError, 결과 없이 프로세스가 끝나면 SessionLost"""
        launch = self._launch()
        caps = self._caps(launch)
        while True:
            args = launch + ["-p", "--output-format", "json"] + self._flags(launch, plain)
            if plain:
                if "--no-session-persistence" in caps:
                    args.append("--no-session-persistence")     # 대화 기록 파일을 남기지 않음
            elif resume:
                args += ["--resume", resume]
            rc, out, err = self._run_once(args, prompt, PLAIN_DIR if plain else WORK_DIR, self.env(),
                                          ONESHOT_LIMIT if plain else TURN_LIMIT, turn, background=plain)
            data = _last_json(out)
            if data is None:
                msg = (err or out or "응답 없음").strip()[-300:]
                if _drop_flag(caps, msg):       # 옛 버전 CLI: 모르는 옵션을 빼고 다시
                    continue
                raise SessionLost(msg)
            if data.get("is_error"):
                raise ProviderError(str(data.get("result") or data.get("subtype") or "오류")[:300])
            return data

    def oneshot(self, prompt):
        return self._call(prompt, None, plain=True).get("result") or ""

    def _reply(self, prompt, turn):
        with self._lock:
            if turn.cancelled.is_set():         # 잠금을 기다리는 사이에 중지됨 → 아무것도 보내지 않음
                raise Cancelled()
            for _ in range(6):
                try:
                    return self._stream_turn(prompt, turn)
                except ProviderError:
                    raise                       # 한도 초과·로그인 필요 등: 세션은 멀쩡하니 그대로 두고 바로 알림
                except SessionLost as e:
                    self._kill()
                    if turn.cancelled.is_set():
                        raise Cancelled()
                    low = str(e).lower()
                    if _drop_flag(self._caps(self._launch()), str(e)):
                        continue                # 옛 버전 CLI: 모르는 옵션을 빼고 다시 시작
                    if self.session and "conversation" in low and ("no " in low or "not found" in low):
                        self.session = None     # 이어갈 대화 기록이 없어짐 → 새 대화로 다시 시작
                        continue
                    break
                except BaseException:
                    self._kill()                # 시간 초과·중지 등: 상태를 알 수 없으니 프로세스는 정리 (세션 id 는 유지)
                    raise
            # 여기까지 왔으면 상주 프로세스 자체가 죽은 것 → 이때만 단발 호출로 같은 질문을 다시
            try:
                data = self._call(prompt, self.session, turn=turn)
            except SessionLost:
                if not self.session:
                    raise
                self.session = None
                data = self._call(prompt, None, turn=turn)
            except ProviderError:
                self.session = None             # 이어가기 자체가 문제일 수도 있으니 다음엔 새 대화로
                raise
            self.session = data.get("session_id") or self.session
            return data.get("result") or ""


# ================================================================== Codex CLI
def _option_rejected(text, extras):
    """CLI 가 시작도 못 하고 끝났을 때의 오류 문구가 '우리가 붙인 추가 옵션(-c 이름=값)을 못 받아들임' 인지.
    Codex 가 실제로 쓰는 두 가지 꼴만 인정:
    - "error: unexpected argument '-c' found"                         : -c 옵션 자체를 모름
    - "unknown variant `live`, expected one of ... in `web_search`",
      "invalid type: string .., expected a boolean in `features`"     : 값·형식을 모름 (어느 설정인지 `이름` 이 같이 나옴)
    다른 이유로 죽은 것(파일 잠김, 손상된 상태 파일 ...)까지 옵션 탓으로 보면 명령 실행 도구가 켜진 채 다시 뜨게 되므로,
    'failed to load', 'invalid value', 'Usage:' 처럼 아무 오류에나 나오는 말만으로는 인정하지 않음"""
    low = (text or "").lower()
    if "argument '-c'" in low:
        return True
    keys = [x.split("=")[0].lower() for x in extras if "=" in x]                       # features.shell_tool, web_search ...
    names = {n for k in keys for n in (k.split(".")[0], k.rsplit(".", 1)[-1])}         # features, shell_tool, web_search ...
    return (any(s in low for s in ("unknown variant", "unknown field", "invalid type", "invalid value"))
            and any("`" + n in low for n in names))


_features_cache = {}


def _knows_feature(launch, env, name):
    """설치된 Codex 가 그 기능 이름을 아는지. `codex features list` (목록만 찍는 명령, 모델을 부르지 않음)로 확인하고
    실행 파일마다 한 번만 물어봄. 목록을 못 읽으면(이 명령이 없는 옛 버전 등) False"""
    key = tuple(launch)
    with _caps_lock:
        names = _features_cache.get(key)
        if names is None:
            text = _help_text(list(launch) + ["features", "list"], env)
            names = _features_cache[key] = set(re.findall(r"^\s*([a-z0-9_.-]+)\s.*\b(?:true|false)\s*$", text, re.M))
        return name in names


def _protocol_error(e):
    """app-server 가 요청의 형식 자체를 거절한 것인지 (Codex 가 바뀌어 항목 이름이 달라진 경우 등).
    로그인·한도 같은 '모델 쪽 오류' 와 달리, 이때는 exec 방식으로는 될 수 있음"""
    low = str(e).lower()
    return getattr(e, "code", None) in (-32600, -32601, -32602) or any(
        s in low for s in ("invalid request", "invalid params", "method not found", "unknown variant", "unknown field",
                           "missing field"))


def _join_messages(msgs, streamed=""):
    """한 턴에 나온 Codex 의 메시지들 [(단계, 글)] → 최종 답.
    웹 검색 같은 도구를 쓰면 답이 여러 메시지로 나뉘어 옴 (commentary = 진행 알림, partial_answer / final_answer = 답).
    단계를 알려주면 답 부분을 전부 이어 붙이고(마지막 것만 쓰면 답의 앞부분이 사라짐), 단계 표시가 전혀 없는
    옛 버전이면 예전처럼 마지막 메시지를 답으로 봄"""
    texts = [t for _, t in msgs if t]
    if not texts:
        return streamed
    if any(ph for ph, _ in msgs):
        answer = [t for ph, t in msgs if t and ph != "commentary"]
        return "\n\n".join(answer) if answer else texts[-1]
    return texts[-1]


class CodexCLI(CLIProvider):
    name = PROVIDERS["codex_cli"]
    _effort_ok = True       # 설치된 app-server 가 turn/start 의 effort 를 받는지 (거절당하면 False)
    _extras_ok = True       # 설치된 Codex 가 '명령 도구 끄기' 옵션을 받는지 (그 기능을 모르는 옛 버전이 그 때문에 시작을 못 하면 False)
    _search_ok = True       # 설치된 Codex 가 '웹 검색 방식' 옵션(CODEX_CHAT_SEARCH)을 받는지
    _server_ok = True       # app-server 방식이 통하는지 (요청 형식을 거절당하면 False → 그 뒤로는 exec 방식만)
    thread_id = None        # 지금 떠 있는 app-server 안의 대화 id (프로세스가 없으면 의미 없음)
    _turn_id = None
    _pending = None
    _booted = False         # 방금 띄운 app-server 가 첫 인사(initialize)에 답했는지

    def __init__(self, cfg):
        super().__init__(cfg)
        self._rid = 0

    @staticmethod
    def cmd(cfg):
        return find_cmd("codex", cfg["ai"].get("codex_cmd", ""))

    @staticmethod
    def env():
        env = node_env()        # 이 PC 의 다른 OpenAI / Codex 설정(API 키, 다른 주소, 다른 CODEX_HOME)은 이미 빠져 있음
        env["CODEX_HOME"] = str(CODEX_HOME)             # 로그인은 펫 전용 폴더의 것만
        try:
            CODEX_HOME.mkdir(parents=True, exist_ok=True)   # 이 폴더가 없으면 Codex 는 시작조차 하지 않음
        except OSError:
            pass
        return env

    @staticmethod
    def logged_in(cfg):
        c = CodexCLI.cmd(cfg)
        if not c:
            return False
        try:
            p = subprocess.run([c, "login", "status"], capture_output=True, text=True,
                               env=CodexCLI.env(), timeout=20, creationflags=NO_WINDOW)
            return p.returncode == 0
        except Exception:
            return False

    @staticmethod
    def status(cfg):
        if not CodexCLI.cmd(cfg):
            return False, "Codex CLI가 설치되어 있지 않아요"
        if not CodexCLI.logged_in(cfg):
            return False, "설치됨 · 로그인 필요"
        return True, "설치됨 · 로그인됨"

    @staticmethod
    def login(cfg):
        CODEX_HOME.mkdir(exist_ok=True)
        return BackgroundProc([CodexCLI.cmd(cfg), "login"], env=CodexCLI.env(), cwd=str(WORK_DIR), tie=False)

    @staticmethod
    def launch(cfg):
        """실행할 명령 (목록). 설치되어 있지 않으면 [""] (ClaudeCLI.launch 와 같음)"""
        c = CodexCLI.cmd(cfg)
        return node_launch(c, "@openai/codex", "bin/codex.js") or [c]

    def _launch(self):
        if not self.cmd(self.cfg):
            raise FileNotFoundError("codex")
        return self.launch(self.cfg)

    def reset(self):
        self.thread_id = None
        super().reset()

    # ---- 상주 세션: `codex app-server` (JSON-RPC over stdio) 로 프로세스 재사용 + 글자 단위 스트리밍
    def _send(self, method, params, want_id=False, patience=None):
        with self._state:
            self._rid += 1
            rid = self._rid
        msg = {"method": method, "params": params}
        if want_id:
            msg["id"] = rid
        self._write(msg, patience)
        return rid

    def _next(self, q, turn, clock):
        ev = self._event(q, turn, clock)
        # 서버 → 클라이언트 요청(승인 요청 등)은 거절로 응답해서 멈추지 않게
        if "id" in ev and "method" in ev:
            try:
                self._write({"id": ev["id"], "error": {"code": -32000, "message": "not supported"}})
            except Exception:
                pass
            return None
        return ev

    def _req(self, method, params, turn=None, timeout=60):
        q = self._events
        rid = self._send(method, params, want_id=True)
        clock = _Clock(timeout)
        while True:
            ev = self._next(q, turn, clock)
            if ev is None:
                continue
            if ev.get("id") == rid and "method" not in ev:
                if "error" in ev:
                    err = ev["error"]
                    e = ProviderError(str((err.get("message") if isinstance(err, dict) else None) or err)[:200])
                    e.code = err.get("code") if isinstance(err, dict) else None
                    raise e
                return ev.get("result") or {}
            if "method" in ev:
                self._pending.append(ev)      # 요청 중에 도착한 알림은 보관
            # 그 밖(다른 요청에 대한 늦은 응답)은 버림

    @staticmethod
    def _chat_extras():
        """대화용 추가 옵션: 명령 실행 도구 끄기 (+ 웹 검색 방식을 정해뒀으면 그것). 설치된 버전이 못 받는 것은 뺌"""
        return ((CODEX_NO_SHELL if CodexCLI._extras_ok else []) +
                (["-c", f"web_search={CODEX_CHAT_SEARCH}"] if CODEX_CHAT_SEARCH and CodexCLI._search_ok else []))

    def _fewer_extras(self, launch, extras, err):
        """추가 옵션 때문에 시작을 못 한 것이면 → 줄여서 다시 띄워볼 옵션 목록. 옵션 탓이 아니면 None (다시 띄우지 않음).
        '명령 도구 끄기' 는 설치된 Codex 가 그 기능 이름을 아예 모를 때만 뺌: 아는 버전이 그 옵션 때문에 죽을 수는 없으므로,
        다른 이유로 한 번 죽은 것 때문에 도구가 켜진 채 다시 뜨는 일이 없음 (그럴 때는 나머지 옵션만 뺌)"""
        if not extras or not _option_rejected(err, extras):
            return None
        keep = CODEX_NO_SHELL if CODEX_NO_SHELL[1] in extras and _knows_feature(launch, self.env(), "shell_tool") else []
        return None if keep == extras else list(keep)

    @staticmethod
    def _keep_extras(kept):
        """줄인 옵션으로는 시작됨 → 이 버전이 받는 것만 기억해두고 다음부터는 처음부터 그렇게 띄움"""
        CodexCLI._extras_ok, CodexCLI._search_ok = CODEX_NO_SHELL[1] in kept, False

    def _start(self):
        self._kill()
        self.thread_id = self._turn_id = None
        if not CodexCLI._server_ok:
            raise SessionLost("app-server 를 쓸 수 없는 버전")     # → 부른 쪽이 exec 방식으로 대신함
        epoch = self._epoch if self._start_epoch is None else self._start_epoch
        launch = self._launch()
        write_workspace(self.cfg)               # 성격은 작업 폴더의 AGENTS.md 로 전달
        extras = self._chat_extras()
        try:
            tid = self._open(launch, extras)
        except SessionLost:
            t = self._turn
            # 추가 옵션 때문에 시작을 못 한 경우에만 (첫 인사 전에 끝났고, 오류가 그 옵션을 못 받는다는 내용) 줄여서 한 번 더.
            # 닫는 중이거나 중지된 경우, 다른 이유로 죽은 경우에는 다시 띄우지 않음
            if not extras or self._booted or self._epoch != epoch or (t is not None and t.cancelled.is_set()):
                raise
            time.sleep(0.05)                    # 표준 오류를 읽는 스레드가 마지막 줄까지 담을 틈
            fewer = self._fewer_extras(launch, extras, "\n".join(list(self._errlines or [])))
            if fewer is None:
                raise
            tid = self._open(launch, fewer)
            self._keep_extras(fewer)
        self.thread_id = self.session = tid

    def _open(self, launch, extras):
        """app-server 를 띄우고 인사한 뒤 대화를 엶 (이어가기 또는 새로). 반환: 대화 id"""
        self._booted = False
        self._pending = []
        self._errlines = None                   # 앞선 프로세스가 남긴 오류 줄을 이번 시작의 것으로 읽지 않게
        self._spawn(launch + extras + ["app-server"], WORK_DIR, self.env())
        try:
            self._req("initialize", {"clientInfo": {"name": "mochi_pet", "title": "Mochi Pet", "version": "1.0.0"}})
            self._booted = True
            self._send("initialized", {})
            # ChatGPT 계정은 Codex 기본 모델만 받음 (API용 모델명을 넘기면 거절됨) → 모델은 지정하지 않음
            base = {"cwd": str(WORK_DIR), "approvalPolicy": "never", "sandbox": "read-only"}
            res = None
            if self.session:                    # 전에 하던 대화가 있으면 이어서 (기록이 없어졌으면 새로)
                try:
                    res = self._req("thread/resume", dict(base, threadId=self.session, excludeTurns=True))
                except ProviderError:
                    res = None
            if res is None:
                res = self._req("thread/start", base)
            tid = (res.get("thread") or {}).get("id")
            if not tid:
                raise SessionLost("thread/start 실패")
            return tid
        except ProviderError as e:
            self._kill()
            if not _protocol_error(e):
                raise                           # 로그인 필요 같은 진짜 오류: 그대로 알림
            # 요청 형식 자체를 거절당함 (Codex 가 바뀜) → 모델 오류가 아니므로 exec 방식으로 대신하게 하고, 다음부터는 바로 그쪽으로
            CodexCLI._server_ok = False
            raise SessionLost(f"app-server 준비 실패: {e}")
        except BaseException:
            self._kill()                        # 준비가 덜 된 프로세스를 남겨두면 다음 질문이 거기로 감
            raise

    def _ensure(self):
        if self._alive() and self.thread_id and not self._drain():
            return
        self._start()

    def _abort(self):
        tid, turn_id = self.thread_id, self._turn_id
        if self._alive() and tid and turn_id:
            with self._state:
                ones = list(self._oneprocs)
            for p in ones:
                _end(p, stdin=False)
            try:        # 프로세스와 대화는 살려둔 채 이번 답만 중단. 화면 스레드에서 불리므로 쓰기가 막히면 기다리지 않고 끝냄
                self._send("turn/interrupt", {"threadId": tid, "turnId": turn_id}, want_id=True, patience=0.5)
            except Exception:
                self._kill()
            q = self._events
            if q is not None:
                q.put(_WAKE)
        else:
            super()._abort()

    def _settle(self, q, turn_id):
        """중지 요청 뒤: 서버가 그 턴을 정리했다고 알릴 때까지 잠깐 기다림. 반환: 정리됐는지"""
        end = time.monotonic() + 1.0
        while q is not None and self._alive():
            try:
                ev = q.get(timeout=max(0.01, end - time.monotonic()))
            except queue.Empty:
                break
            if ev is None:
                break
            if ev.get("method") == "turn/completed" and ((ev.get("params") or {}).get("turn") or {}).get("id") == turn_id:
                return True
            if time.monotonic() >= end:
                break
        return False

    def _stream_turn(self, prompt, turn):
        q = turn_id = None
        settled = False
        try:
            self._ensure()
            if turn.cancelled.is_set():         # 띄우는 사이에 중지됨 → 질문을 보내지 않음
                raise Cancelled()
            q = self._events
            del self._pending[:]
            params = {"threadId": self.thread_id, "input": [{"type": "text", "text": prompt}]}
            effort = CODEX_EFFORT[self.speed] if CodexCLI._effort_ok else None
            if effort:
                params["effort"] = effort
            try:
                res = self._req("turn/start", params, turn)
            except ProviderError:
                if not effort:
                    raise
                params.pop("effort")            # 이 버전은 effort 를 안 받는 것일 수 있음 → 빼고 한 번 더
                res = self._req("turn/start", params, turn)
                CodexCLI._effort_ok = False
            turn_id = self._turn_id = (res.get("turn") or {}).get("id")
            parts, msgs, last_item, clock = [], [], None, _Clock()
            while True:
                ev = self._pending.pop(0) if self._pending else self._next(q, turn, clock)
                if ev is None:
                    continue
                m, p = ev.get("method", ""), ev.get("params") or {}
                if turn_id and p.get("turnId") not in (None, turn_id):
                    continue                    # 예전 턴의 뒤늦은 알림
                if m == "item/agentMessage/delta":
                    d = p.get("delta") or p.get("text") or ""
                    if d:
                        item_id = p.get("itemId")
                        if item_id and last_item and item_id != last_item:
                            parts.append("\n\n")        # 다른 메시지가 시작됨 → 앞 메시지와 붙어 보이지 않게 띄움
                            turn.delta("\n\n")
                        last_item = item_id or last_item
                        parts.append(d)
                        turn.delta(d)
                elif m == "item/started":
                    item = p.get("item") or {}
                    kind = str(item.get("type", "")).lower().replace("_", "")
                    if kind == "websearch":
                        act = item.get("action") if isinstance(item.get("action"), dict) else {}
                        turn.status(STATUS_FETCH if "page" in str(act.get("type", "")).lower() else STATUS_SEARCH)
                    elif kind == "reasoning":
                        turn.status(STATUS_THINK)
                elif m == "item/completed":
                    item = p.get("item") or {}
                    if str(item.get("type", "")).lower().replace("_", "") == "agentmessage" and item.get("text"):
                        msgs.append((item.get("phase"), item["text"]))
                elif m == "turn/completed":
                    t = p.get("turn") or {}
                    if turn_id and t.get("id") not in (None, turn_id):
                        continue
                    if t.get("status") == "failed":
                        raise ProviderError(str((t.get("error") or {}).get("message") or "turn failed")[:200])
                    if t.get("status") == "interrupted":
                        if turn.cancelled.is_set():
                            settled = True      # 서버가 이 턴을 정리함 → 프로세스와 대화는 그대로 씀
                            raise Cancelled()
                        raise ProviderError("답이 중간에 끊겼어")
                    return _join_messages(msgs, "".join(parts))
                elif m == "error":
                    if p.get("willRetry"):
                        continue
                    err = p.get("error") if isinstance(p.get("error"), dict) else p
                    raise ProviderError(str(err.get("message") or err)[:200])
        except Cancelled:
            # 프로세스를 살려둘 수 있는 건 서버가 그 턴을 정리했다고 알려준 경우뿐 (아니면 끝내고 다음에 다시 시작)
            if not settled and not (turn_id and self._settle(q, turn_id)):
                self._kill()
            raise
        finally:
            self._turn_id = None

    def _exec_caps(self, launch):
        return _caps(launch, ["exec", "--help"], _CODEX_EXEC_OPTIONAL, self.env(), "--json")

    def _call(self, prompt, resume, plain=False, turn=None, extras=None):
        """`codex exec` 로 한 번 실행. 질문은 표준 입력으로 넘김 (긴 글·한글도 안전). 반환 (대화 id, 답).
        extras: 붙일 추가 옵션 (None = 기본값. 설치된 버전이 못 받아서 줄여 다시 부를 때만 직접 넘김)"""
        launch = self._launch()
        caps = self._exec_caps(launch)
        args = launch + ["exec", "--json"]
        if "--skip-git-repo-check" in caps:
            args.append("--skip-git-repo-check")
        if plain:
            if "--ephemeral" in caps:
                args.append("--ephemeral")          # 대화 기록 파일을 남기지 않음
            if extras is None:      # 생각은 얕게, 웹 검색과 명령 실행 도구는 끔
                extras = ["-c", "model_reasoning_effort=low", "-c", "web_search=disabled"] + CODEX_NO_SHELL
        else:
            write_workspace(self.cfg)
            if extras is None:      # 대화의 대비책도 상주 세션과 같은 조건으로: 명령 실행 도구 없음, 웹 검색은 그대로
                extras = self._chat_extras()
        args += extras
        if resume and not plain:
            args += ["resume", resume]
        args.append("-")
        rc, out, err = self._run_once(args, prompt, PLAIN_DIR if plain else WORK_DIR, self.env(),
                                      ONESHOT_LIMIT if plain else TURN_LIMIT, turn, background=plain)
        thread, msgs, started, completed = None, [], False, False
        for line in out.splitlines():
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if not isinstance(ev, dict):
                continue
            started = True
            if ev.get("type") == "thread.started":
                thread = ev.get("thread_id")
            elif ev.get("type") == "item.completed":
                item = ev.get("item") or {}
                if item.get("type") == "agent_message" and item.get("text"):
                    msgs.append((item.get("phase"), item["text"]))
            elif ev.get("type") == "turn.completed":
                completed = True
            elif ev.get("type") in ("error", "turn.failed"):
                err_obj = ev.get("error")
                msg = ev.get("message") or (err_obj.get("message") if isinstance(err_obj, dict) else err_obj) or ev
                raise ProviderError(str(msg)[:300])
        text = _join_messages(msgs)
        if text or completed:
            # 턴이 정상으로 끝났으면 빈 답도 답 ('뽑을 사실이 없으면 아무것도 출력하지 마' 를 그대로 따른 결과).
            # 이걸 실패로 보면 같은 글에 턴을 두 번 쓰고(두 번째는 도구까지 켜진 채), 호출한 쪽은 그 글을 계속 다시 보내게 됨
            return thread, text
        fewer = None if started else self._fewer_extras(launch, extras, err or out)
        if fewer is not None:
            # 아무 이벤트도 없이 '그 옵션을 모른다' 며 끝남 = 추가 옵션을 이 버전이 못 받아들인 것 → 줄여서 한 번 더.
            # 대화용 옵션이었고 줄이니까 됐으면 기억해둠 (다음부터는 처음부터 그렇게 띄움)
            res = self._call(prompt, resume, plain, turn, extras=fewer)
            if not plain:
                self._keep_extras(fewer)
            return res
        raise SessionLost((err or out or "응답 없음").strip()[-300:])

    def oneshot(self, prompt):
        return self._call(prompt, None, plain=True)[1]

    def _reply(self, prompt, turn):
        with self._lock:
            if turn.cancelled.is_set():         # 잠금을 기다리는 사이에 중지됨 → 아무것도 보내지 않음
                raise Cancelled()
            try:
                return self._stream_turn(prompt, turn)
            except ProviderError:
                raise                           # 한도 초과·로그인 필요 등: 바로 알림 (프로세스는 그대로)
            except SessionLost:
                self._kill()
                if turn.cancelled.is_set():
                    raise Cancelled()
            except Cancelled:
                raise                           # _stream_turn 이 이미 정리함
            except BaseException:
                self._kill()
                raise
            # 상주 프로세스 자체가 죽었을 때만: 단발 exec 로 같은 질문을 다시
            try:
                thread, text = self._call(prompt, self.session, turn=turn)
            except SessionLost:
                if not self.session:
                    raise
                self.session = None
                thread, text = self._call(prompt, None, turn=turn)
            except ProviderError:
                self.session = None
                raise
            self.session = thread or self.session
            return text


# ================================================================== API 방식 공통
class APIProvider(Provider):
    MAX_TURNS = 12
    _client_obj = None
    _live = None            # 지금 받고 있는 스트림 (중지할 때 닫음)

    def __init__(self, cfg):
        super().__init__(cfg)
        self._client_lock = threading.Lock()

    def _push(self, role, text):
        self.history.append((role, text))
        self.history = self.history[-self.MAX_TURNS * 2:]

    def _remember(self, said, answer):
        """질문과 답을 이력에 넣음. 글자 없는 답(생각만 하다 끝난 경우 등)은 넣지 않음:
        빈 메시지가 이력에 들어가면 그 뒤의 요청이 전부 거절돼서, 새 대화를 시작할 때까지 대화가 막힘"""
        if (answer or "").strip():
            self._push("user", said)
            self._push("assistant", answer)

    def _make_client(self):
        raise NotImplementedError

    def _client(self):
        """클라이언트는 한 번만 만들어 계속 씀 (연결 재사용). SDK 를 불러오는 데 1~3초 걸려서 warm() 으로 미리 해둠"""
        with self._client_lock:
            if self._client_obj is None:
                self._client_obj = self._make_client()
            return self._client_obj

    def warm(self):
        def run():
            try:
                self._client()
            except Exception:
                pass
        try:
            threading.Thread(target=run, daemon=True).start()
        except Exception:
            pass

    def _abort(self):
        s = self._live
        if s is not None:
            try:
                s.close()
            except Exception:
                pass

    def close(self):
        """API 방식은 상주 프로세스가 없음. 답하는 중이면 그 턴만 중지"""
        with self._state:
            turn = self._turn
            if turn is not None and not turn.finished:
                turn.cancelled.set()
        self._abort()


class ClaudeAPI(APIProvider):
    name = PROVIDERS["claude_api"]

    @staticmethod
    def status(cfg):
        return (True, "키 입력됨") if cfg["ai"].get("claude_api_key") else (False, "API 키를 입력하세요")

    def __init__(self, cfg):
        super().__init__(cfg)
        self._off = set()       # 이 모델/SDK 가 못 받는다고 알려준 선택 기능: "fallbacks", "effort", "search"
        self._oneshot_effort = True     # 단발 작업용 모델이 생각 깊이 옵션을 받는지 (거절당하면 False)

    def _make_client(self):
        import anthropic
        # 키와 주소를 직접 정해줌: 환경 변수에 다른 주소(ANTHROPIC_BASE_URL)나 토큰·추가 헤더가 있어도 따르지 않음
        with _vendor_env_hidden():
            return anthropic.Anthropic(api_key=self.ai["claude_api_key"], base_url=CLAUDE_API_URL, timeout=180.0)

    def _model(self):
        """(모델, 생각 깊이). 설정에 모델을 직접 적었으면 그 모델, 아니면 속도 설정에 맞춰서"""
        model, effort = CLAUDE_API_SPEED[self.speed]
        return (self.ai.get("claude_model") or model), effort

    def _stream(self, client, anthropic, model, effort, msgs, turn):
        """요청 한 번을 스트리밍으로 받아 최종 메시지를 돌려줌.
        모델이 못 받는 선택 기능(거절 시 자동 대체 모델, 생각 깊이, 새 웹 검색 도구)은 400 오류 문구를 보고 하나씩 빼고 다시 보냄"""
        while True:
            search = "web_search_20250305" if "search" in self._off else "web_search_20260209"
            kw = dict(model=model, max_tokens=16000, messages=msgs,
                      system=[{"type": "text", "text": self.system, "cache_control": {"type": "ephemeral"}}],
                      tools=[{"type": search, "name": "web_search", "max_uses": 3}])
            if "effort" not in self._off:
                kw["output_config"] = {"effort": effort}
            # 안전 분류기가 거절하면 서버가 다른 모델로 자동 대체 (Haiku 는 지원하지 않음)
            beta = "haiku" not in model and "fallbacks" not in self._off
            before = turn.streamed
            try:
                if beta:
                    cm = client.beta.messages.stream(betas=[FALLBACK_BETA], fallbacks="default", **kw)
                else:
                    cm = client.messages.stream(**kw)
                with cm as s:
                    self._live = s
                    try:
                        for ev in s:
                            if turn.cancelled.is_set():
                                raise Cancelled()
                            et = getattr(ev, "type", "")
                            if et == "text":
                                turn.delta(ev.text)
                            elif et == "content_block_start":   # 글자가 안 나오는 구간 → 뭘 하는 중인지 알림
                                cb = ev.content_block
                                bt = str(getattr(cb, "type", ""))
                                if bt == "server_tool_use":
                                    turn.status(_tool_status(getattr(cb, "name", "")))
                                elif "thinking" in bt:
                                    turn.status(STATUS_THINK)
                        return s.get_final_message()
                    finally:
                        self._live = None
            except TypeError:
                if turn.cancelled.is_set():
                    raise Cancelled()
                if not beta or turn.streamed != before:
                    raise
                self._off.add("fallbacks")      # 설치된 SDK 가 이 인자를 모름
            except anthropic.BadRequestError as e:
                if turn.cancelled.is_set():
                    raise Cancelled()
                low = str(e).lower()
                if "fallback" in low:
                    opt = "fallbacks"
                elif "effort" in low or "output_config" in low:
                    opt = "effort"
                elif "web_search" in low:
                    opt = "search"
                else:
                    opt = None      # 선택 기능과 무관한 400 (잔액 부족, 너무 긴 글 등): 아무것도 끄지 않고 그대로 알림
                if opt is None or opt in self._off or turn.streamed != before:
                    raise
                self._off.add(opt)

    def _reply(self, prompt, turn):
        client = self._client()
        import anthropic
        model, effort = self._model()
        # 이력에는 사용자의 말만 (그때그때의 [상황] 은 최신 메시지에만 붙임 → 예전 [상황] 이 쌓여 매번 다시 올라가지 않음)
        msgs = [{"role": r, "content": t} for r, t in self.history] + [{"role": "user", "content": prompt}]
        texts, res = [], None
        for _ in range(1 + MAX_CONTINUE):
            res = self._stream(client, anthropic, model, effort, msgs, turn)
            texts.append("".join(b.text for b in res.content if b.type == "text"))
            if res.stop_reason != "pause_turn":
                break
            # 서버 쪽 웹 검색이 길어져 잠시 멈춤 → 받은 내용을 그대로 붙여 다시 보내면 서버가 이어서 진행
            msgs = msgs + [{"role": "assistant", "content": res.content}]
        if turn.cancelled.is_set():
            raise Cancelled()
        if res.stop_reason == "refusal":
            return "그건 대답하기 어려워 ㅠㅠ"
        text = "".join(texts)
        self._remember(turn.text or _bare(prompt), text)
        return text

    def oneshot(self, prompt):
        """대화 이력과 무관한 별도 요청: 도구 없음, 한 줄짜리 시스템 프롬프트, 가장 싼 모델"""
        client = self._client()
        import anthropic
        model, effort = ONESHOT_CLAUDE_API
        kw = dict(model=model, max_tokens=8000, system=ONESHOT_SYSTEM, messages=[{"role": "user", "content": prompt}])
        # 생각 깊이 옵션: 대화 쪽에서 같은 모델이 이미 거절했으면 처음부터 뺌
        if self._oneshot_effort and not ("effort" in self._off and self._model()[0] == model):
            kw["output_config"] = {"effort": effort}
        try:
            res = client.messages.create(**kw)
        except anthropic.BadRequestError as e:
            low = str(e).lower()
            if "output_config" not in kw or not ("effort" in low or "output_config" in low):
                raise
            self._oneshot_effort = False        # 이 모델은 그 옵션을 안 받음 → 빼고 한 번 더, 다음부터는 처음부터 뺌
            del kw["output_config"]
            res = client.messages.create(**kw)
        if res.stop_reason == "refusal":
            return ""
        return "".join(b.text for b in res.content if b.type == "text")


class OpenAIAPI(APIProvider):
    name = PROVIDERS["openai_api"]

    @staticmethod
    def status(cfg):
        return (True, "키 입력됨") if cfg["ai"].get("openai_api_key") else (False, "API 키를 입력하세요")

    _effort_off = False     # 이 모델이 생각 깊이 옵션을 못 받는다고 알려줬는지

    def _make_client(self):
        from openai import OpenAI
        # 키와 주소를 직접 정해줌: 환경 변수의 다른 주소(OPENAI_BASE_URL)·조직·프로젝트 값을 따르지 않음
        with _vendor_env_hidden():
            return OpenAI(api_key=self.ai["openai_api_key"], base_url=OPENAI_API_URL, timeout=180.0)

    def _model(self):
        return self.ai.get("openai_model") or "gpt-5.5"

    def _open_stream(self, client, msgs):
        """대화 요청을 보냄. 속도 설정이 '빠르게 / 똑똑하게' 면 생각 깊이를 같이 보내고, 모델이 그 옵션을 못 받으면
        (400 오류에 reasoning 이 언급됨) 빼고 한 번 더 보낸 뒤 기억해둠. '균형' 은 모델 기본값 그대로라 아무것도 안 붙임"""
        kw = dict(model=self._model(), instructions=self.system, input=msgs, tools=[{"type": "web_search"}], stream=True)
        effort = None if self._effort_off else OPENAI_EFFORT[self.speed]
        if not effort:
            return client.responses.create(**kw)
        try:
            return client.responses.create(reasoning={"effort": effort}, **kw)
        except Exception as e:
            if getattr(e, "status_code", None) != 400 or "reasoning" not in str(e).lower():
                raise
            self._effort_off = True
            return client.responses.create(**kw)

    def _reply(self, prompt, turn):
        client = self._client()
        msgs = [{"role": r, "content": t} for r, t in self.history] + [{"role": "user", "content": prompt}]
        stream = self._open_stream(client, msgs)
        self._live = stream
        text, parts = None, []
        try:
            for ev in stream:
                if turn.cancelled.is_set():
                    raise Cancelled()
                et = getattr(ev, "type", "")
                if et == "response.output_text.delta":
                    parts.append(ev.delta)
                    turn.delta(ev.delta)
                elif et.startswith("response.web_search_call."):
                    turn.status(STATUS_SEARCH)
                elif et.startswith("response.reasoning"):
                    turn.status(STATUS_THINK)
                elif et == "response.completed":
                    text = ev.response.output_text
                elif et == "response.failed":
                    err = getattr(ev.response, "error", None)
                    raise ProviderError(str(getattr(err, "message", None) or err or "응답 실패")[:300])
                elif et == "error":
                    raise ProviderError(str(getattr(ev, "message", None) or "오류")[:300])
        finally:
            self._live = None
        if turn.cancelled.is_set():
            raise Cancelled()
        if text is None:
            text = "".join(parts)
        self._remember(turn.text or _bare(prompt), text)
        return text

    def oneshot(self, prompt):
        """대화 이력과 무관한 별도 요청: 도구 없음, 한 줄짜리 지시문"""
        res = self._client().responses.create(model=self._model(), instructions=ONESHOT_SYSTEM, input=prompt)
        return res.output_text or ""


CLASSES = {"claude_cli": ClaudeCLI, "claude_api": ClaudeAPI,
           "codex_cli": CodexCLI, "openai_api": OpenAIAPI}


def make(cfg):
    cls = CLASSES.get(cfg["ai"].get("provider"))
    return cls(cfg) if cls else None


def prune_sessions(days=14):
    """펫 전용 CLI 폴더에 쌓이는 오래된 대화 기록(*.jsonl)을 지움. 예외 없음. 반환: 지운 파일 수.
    건드리는 곳은 CLAUDE_HOME/projects 와 CODEX_HOME/sessions 뿐 (사용자가 직접 쓰는 ~/.claude, ~/.codex 는 아님)"""
    n = 0
    try:
        cut = time.time() - max(1, days) * 86400      # 하루 안쪽은 절대 안 지움 (지금 이어가는 대화 보호)
        for root in _session_roots():
            if not root.is_dir():
                continue
            for p in root.rglob("*.jsonl"):
                try:
                    if p.is_file() and not p.is_symlink() and p.stat().st_mtime < cut:
                        p.unlink()
                        n += 1
                except OSError:
                    pass
    except Exception:
        pass
    return n


def _session_roots():
    """펫 전용 CLI 가 대화 기록을 쌓는 두 곳 (호출할 때의 값을 씀)"""
    return (CLAUDE_HOME / "projects", CODEX_HOME / "sessions")


def _is_link(path):
    """바로가기(심볼릭 링크·Windows 연결 폴더)인지. 링크는 따라 들어가지 않고 링크 자체만 지움 → 두 폴더 밖은 건드리지 않음"""
    try:
        return os.path.islink(path) or bool(getattr(os.path, "isjunction", lambda p: False)(path))
    except OSError:
        return True


def _wipe_tree(folder):
    """folder 안의 것을 전부 지움 (folder 자체는 둠). 반환 (지운 파일 수, 못 지운 수)"""
    n = left = 0
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return 0, 1
    for e in entries:
        try:
            if _is_link(e.path):
                for rm in (os.unlink, os.rmdir):        # 링크만 지움 (가리키는 곳은 그대로)
                    try:
                        rm(e.path)
                        break
                    except OSError:
                        pass
            elif e.is_dir(follow_symlinks=False):
                a, b = _wipe_tree(e.path)
                n, left = n + a, left + b
                try:
                    os.rmdir(e.path)                    # 못 지운 파일이 남아 있으면 폴더는 그대로 둠
                except OSError:
                    pass
            else:
                os.unlink(e.path)
                n += 1
        except OSError:
            left += 1
    return n, left


def _wipe_state_files():
    """두 폴더 밖에 있지만 대화 내용이 들어 있는 파일을 지움: Codex 가 CODEX_HOME 바로 아래에 두는 상태 DB
    (thread_history·state·memories·logs … *.sqlite 와 그 -wal/-shm), 그리고 두 CLI 의 입력 기록(history.jsonl).
    로그인(auth.json)·설정·캐시·플러그인은 건드리지 않음. 지워진 DB 는 CLI 가 다음에 뜰 때 새로 만듦.
    DB 는 딸린 파일(-wal, -shm)부터 지우고, 그게 안 지워지면(CLI 가 아직 쓰는 중) 본체도 그대로 둠
    (본체만 지우면 남은 -wal 이 새로 생긴 DB 에 덮어씌워질 수 있음). 반환 (지운 파일 수, 못 지운 수)"""
    n = left = 0
    for home, with_db in ((CODEX_HOME, True), (CLAUDE_HOME, False)):
        try:
            if _is_link(home) or not home.is_dir():
                continue
            targets = [[home / "history.jsonl"]]
            if with_db:
                targets += [[Path(str(db) + "-wal"), Path(str(db) + "-shm"), db] for db in home.glob("*.sqlite")]
            for group in targets:
                for p in group:
                    try:
                        if _is_link(p) or not p.is_file():
                            continue
                        os.unlink(p)
                        n += 1
                    except OSError:
                        left += 1
                        break                               # 이 DB 의 나머지 파일은 다음 기회에
        except OSError:
            left += 1
    return n, left


def _wipe_sessions():
    """반환 (지운 파일 수, 못 지운 수). 예외 없음"""
    n = left = 0
    try:
        for root in _session_roots():
            if not _is_link(root) and root.is_dir():
                a, b = _wipe_tree(root)
                n, left = n + a, left + b
        a, b = _wipe_state_files()
        n, left = n + a, left + b
    except Exception:
        pass
    return n, left


def clear_sessions():
    """펫 전용 CLI 폴더에 쌓인 대화 기록을 날짜와 상관없이 전부 지움 ('기억 전부 지우기'용). 예외 없음. 반환: 지운 파일 수.
    건드리는 곳: prune_sessions 와 같은 두 폴더(CLAUDE_HOME/projects, CODEX_HOME/sessions)의 안쪽, 그리고 대화 내용이 든
    상태 파일(_wipe_state_files 설명 참고). 로그인 정보는 그대로.
    brain.reset() 다음에 부를 것: 방금 끝낸 CLI 가 파일을 아직 쥐고 있어 못 지운 게 있으면, 기다리지 않고
    2초 뒤에 뒤에서 한 번 더 지움 (화면 스레드에서 불러도 멈추지 않음)"""
    n, left = _wipe_sessions()
    if left:
        try:
            t = threading.Timer(2.0, _wipe_sessions)
            t.daemon = True
            t.start()
        except Exception:
            pass
    return n
