# -*- coding: utf-8 -*-
"""웹 대화 가져오기 (실험 기능): 펫 전용 브라우저 프로필로 chatgpt.com / claude.ai 를 '보이지 않게' 열어 화면의 대화를 읽어옴 (CDP)

- 처음 한 번 login_window() 로 보이는 창을 띄워 로그인 → 이후 sync_once() 는 화면 밖 창으로 조용히
- 사이트 내부 API 호출 없음. 그냥 페이지를 열고 화면의 글을 읽음. 사이트가 사람인지 확인을 요청하면 'blocked' 로 알리고 멈춤
  (검문을 피하거나 통과하려는 장치는 넣지 않음)
- 정직하게: 메시지를 하나라도 읽은 대화만 '읽음'으로 표시하고, 로그인 풀림 / 검문 / 화면 구조 변경을 구분해서 알려줌
- 가볍게: 원격 제어 포트는 매번 임의 번호(이 PC 안에서만), 브라우저는 낮은 우선순위로 띄워 펫이 끝나면 같이 끝나게 묶고,
  끝날 때는 정상 종료(쿠키 저장)를 기다린 뒤 캐시를 정리함
  동기화 때는 확장 프로그램도 끔 (로그인 창에서 사용자가 깐 것이 자리를 비운 사이에 돌지 않게)
- 사이트 화면 구조가 바뀌면 DATA_DIR/websync_selectors.json 으로 '어떤 요소를 읽을지'만 바꿀 수 있음 (새 exe 불필요).
  값은 CSS 선택자(와 대화 주소 모양)뿐이고 스크립트는 적을 수 없음 — 이 파일로 로그인된 사이트 안에서 코드를 돌릴 수 없게:
    {"chatgpt": {"user": "<내 말 선택자>", "assistant": "<AI 답 선택자>", "links": "<대화 링크 선택자>",
                 "path": "<대화 주소 정규식>", "logged_out": "<로그아웃 화면에만 있는 요소 선택자>"}, "claude": {...}}
- 숨은 창 방식은 Windows 에서만 통함. 다른 OS 에서는 sync_once / login_window / cleanup_leftover 가 바로 거절함 (WIN_ONLY_MSG)
"""
import importlib
import json
import os
import re
import select
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import settings
from settings import DATA_DIR

try:
    import proc
except Exception:           # 도우미 모듈을 못 불러와도 이 모듈은 쓸 수 있게
    proc = None

PROFILE = settings.local_path("browser-profile")
SEEN_FILE = DATA_DIR / "websync_seen.json"
SELECTORS_FILE = DATA_DIR / "websync_selectors.json"
NAMES = {"chatgpt": "ChatGPT", "claude": "Claude"}

START_TIMEOUT = 30          # 브라우저가 뜰 때까지 기다리는 시간(초)
READ_TIMEOUT = 20           # 대화 하나가 그려질 때까지 기다리는 시간(초)
CLOSE_WAIT = 10             # 정상 종료를 기다리는 시간(초). 넘으면 강제 종료
MAX_MARKS = 2000            # '읽음' 표시를 기억하는 대화 수
SKIP_AFTER = 3              # 다른 대화는 읽히는데 이 대화만 계속 안 읽히면 그만 열어 봄 (위로 올라오면 다시 시도)
CACHE_LIMIT = 48 * 2 ** 20  # 프로필 안 캐시 폴더 합계가 이보다 크면 지움
CACHE_DIRS = ("Default/Cache", "Default/Code Cache", "Default/GPUCache", "Default/DawnGraphiteCache",
              "Default/DawnWebGPUCache", "GrShaderCache", "ShaderCache", "GraphiteDawnCache", "GPUPersistentCache",
              "component_crx_cache")          # 지워도 로그인·쿠키에 영향 없는 순수 캐시
LEGACY_PORT = 47322         # 예전 버전이 동기화 브라우저에 쓰던 고정 포트. 그 버전이 남긴 숨은 브라우저를 찾아 닫는 데만 씀
# (닫을 수 없는 숨은 브라우저가 프로필을 잡고 있는 드문 경우에는 닫을 창이 안 보임 → 그때 할 수 있는 일도 같이 알려줌)
IN_USE_MSG = "펫 전용 브라우저가 이미 열려 있어요. 그 창을 닫고 다시 시도해주세요 (창이 안 보이면 PC를 다시 시작하면 풀려요)"
WIN_ONLY_MSG = "웹 대화 자동 가져오기는 지금은 Windows 에서만 쓸 수 있어요"

_lock = threading.Lock()            # 동기화는 한 번에 하나
_state_lock = threading.Lock()      # 읽음 표시 캐시
_abort = threading.Event()          # abort() 가 켬 → 돌고 있는 동기화가 바로 멈춤
_current = None                     # 지금 동기화 중인 Browser
_login = None                       # login_window() 가 띄운 창의 프로세스
_seen_cache = None

SITES = {
    "chatgpt": {
        "url": "https://chatgpt.com/",
        "links": 'a[href*="/c/"]', "path": r"^(/g/[^/]+)?/c/[\w-]+$",     # websync_selectors.json 으로 목록 읽기를 바꿀 때의 기본값
        "list": r"""(() => { const s=new Set(), out=[];
            document.querySelectorAll('a[href*="/c/"]').forEach(a => { const h=a.pathname||'';
              if(a.origin!==location.origin || !/^(\/g\/[^\/]+)?\/c\/[\w-]+$/.test(h) || s.has(h)) return;
              s.add(h); out.push({id:h, title:(a.innerText||'').trim().slice(0,80)}); });
            return JSON.stringify(out.slice(0,40)); })()""",
        "collect": r"""(() => { const out=[];
            const push=(role, el) => { const t=(el.innerText||'').trim(); if(t) out.push({role:role, text:t.slice(0,4000)}); };
            const els=document.querySelectorAll('[data-message-author-role]');
            if(els.length) els.forEach(el => push(el.getAttribute('data-message-author-role')==='user'?'user':'assistant', el));
            else document.querySelectorAll('[data-testid^="conversation-turn"]').forEach(el => { const who=el.getAttribute('data-turn')||'';
              push((who==='user' || (!who && el.querySelector('[data-user-message-bubble], .user-message-bubble-color')))?'user':'assistant', el); });
            return JSON.stringify(out.slice(-500)); })()""",
        "logged_out": r"""(() => { if (document.querySelector('a[href^="/c/"]')) return false;
            const b = (document.body ? document.body.innerText : '').slice(0, 600);
            return /\/auth|\/login/.test(location.pathname) || !!document.querySelector('[data-testid="login-button"], a[href*="/auth/login"]')
                   || /무료로 회원가입|Sign up for free|Log in/.test(b); })()""",
    },
    "claude": {
        "url": "https://claude.ai/",
        "links": 'a[href*="/chat/"]', "path": r"^/chat/[\w-]+$",
        "list": r"""(() => { const s=new Set(), out=[];
            document.querySelectorAll('a[href*="/chat/"]').forEach(a => { const h=a.pathname||'';
              if(a.origin!==location.origin || !/^\/chat\/[\w-]+$/.test(h) || s.has(h)) return;
              s.add(h); out.push({id:h, title:(a.innerText||'').trim().slice(0,80)}); });
            return JSON.stringify(out.slice(0,40)); })()""",
        "collect": r"""(() => { const out=[], taken=[];
            document.querySelectorAll('[data-testid="user-message"], .font-claude-message, .font-claude-response, [data-testid="assistant-message"]').forEach(el => {
              if(taken.some(t => t.contains(el))) return; taken.push(el);
              const t=(el.innerText||'').trim(); if(t) out.push({role: el.getAttribute('data-testid')==='user-message'?'user':'assistant', text:t.slice(0,4000)}); });
            return JSON.stringify(out.slice(-500)); })()""",
        "logged_out": r"""(() => /\/login/.test(location.pathname) || !!document.querySelector('a[href^="/login"]'))()""",
    },
}
# 봇 검문 화면인지: 페이지 '제목'만 봄 (본문에는 대화 제목이 들어 있어서 'Cloudflare 설정' 같은 대화를 검문으로 착각함)
CHALLENGE_JS = r"""(() => /^\s*(just a moment|잠시만 기다리십시오|attention required)[\s.…!|]*(cloudflare)?[\s.…]*$/i.test(document.title))()"""
# 알려진 방법으로 메시지를 하나도 못 찾았을 때(화면 구조가 바뀜): 본문 영역의 글을 문단 단위로. 누가 한 말인지는 모름
FALLBACK_JS = r"""(() => { const el=document.querySelector('main')||document.body; if(!el) return '[]';
    const s=new Set(), out=[];
    for (const p of (el.innerText||'').split(/\n\s*\n/)) { const t=p.trim();
      if(t.length<4 || s.has(t)) continue; s.add(t);
      for (let i=0; i<t.length && out.length<200; i+=2000) out.push({role:'unknown', text:t.slice(i,i+2000)});
      if(out.length>=200) break; }
    return JSON.stringify(out); })()"""
# websync_selectors.json 으로 선택자를 바꿨을 때 쓰는 틀. %s 자리에는 json.dumps 한 글자열만 들어감 (= 스크립트가 아니라 값)
_LIST_TMPL = r"""(() => { const s=new Set(), out=[], re=new RegExp(%s);
    document.querySelectorAll(%s).forEach(a => { const h=a.pathname||'';
      if(a.origin!==location.origin || !re.test(h) || s.has(h)) return;
      s.add(h); out.push({id:h, title:(a.innerText||'').trim().slice(0,80)}); });
    return JSON.stringify(out.slice(0,40)); })()"""
_COLLECT_TMPL = r"""(() => { const U=%s, A=%s, out=[], taken=[];
    document.querySelectorAll([U,A].filter(Boolean).join(',')).forEach(el => {
      if(taken.some(t => t.contains(el))) return; taken.push(el);
      const t=(el.innerText||'').trim(); if(t) out.push({role:(U && el.matches(U))?'user':'assistant', text:t.slice(0,4000)}); });
    return JSON.stringify(out.slice(-500)); })()"""
_LOGGED_OUT_TMPL = r"""(() => !!document.querySelector(%s))()"""


class _Stop(Exception):
    """사용자가 돌아왔거나(cancel) 펫이 꺼지는 중(abort) → 하던 동기화를 바로 접음"""


# ---------------------------------------------------------------- 읽음 표시
def _load_seen():
    """{대화 id: 읽은 시각, "_order_사이트": [목록 순서], "_stale_사이트": [다시 읽을 대화], "_ok_사이트": 1, ...}"""
    global _seen_cache
    with _state_lock:
        if _seen_cache is None:
            try:
                d = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
                if not (isinstance(d, dict) and d.get("_v") == 2):
                    d = {}          # 예전 형식은 버림: 그때는 못 읽은 대화도 읽은 걸로 표시했음 (다시 읽어도 중복은 수신함이 걸러냄)
            except Exception:
                d = {}
            d["_v"] = 2
            _seen_cache = d
        return _seen_cache


def _replace(tmp, path):
    """임시 파일을 제자리로 바꿔치기. 백신·색인 프로그램이 방금 쓴 파일을 잠깐 잡고 있으면 조금 뒤 다시 시도"""
    for i in range(6):
        try:
            return os.replace(tmp, path)
        except PermissionError:
            if i == 5:
                raise
            time.sleep(0.04)


def _save_seen():
    with _state_lock:
        d = _seen_cache
        if d is None:
            return
        marks = [k for k in d if not k.startswith("_")]
        if len(marks) > MAX_MARKS:
            for k in sorted(marks, key=lambda k: d[k] if isinstance(d[k], (int, float)) else 0)[:len(marks) - MAX_MARKS]:
                del d[k]
        tmp = SEEN_FILE.with_name(SEEN_FILE.name + ".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        _replace(tmp, SEEN_FILE)            # 임시 파일로 쓰고 바꿔치기 → 쓰다 꺼져도 표시가 통째로 날아가지 않음


def ever_ok(site):
    """그 사이트에 로그인된 상태로 대화 목록을 본 적이 있는지"""
    return bool(_load_seen().get("_ok_" + site))


def _sites():
    """읽는 방법 표. websync_selectors.json 이 있으면 알려진 사이트의 '어떤 요소를 읽을지'만 바꿈.
    받는 값은 CSS 선택자(links · user · assistant · logged_out)와 대화 주소 정규식(path), 같은 사이트 안의 시작 주소(url)뿐.
    전부 따옴표로 감싼 글자열로 틀에 끼워 넣으므로, 이 파일에 무엇을 적어도 로그인된 사이트 안에서 스크립트로 실행되지 않음
    (예전 형식의 "list" / "collect" 스크립트 항목은 받지 않음)"""
    table = {k: dict(v) for k, v in SITES.items()}
    try:
        over = json.loads(SELECTORS_FILE.read_text(encoding="utf-8-sig"))
    except Exception:
        return table
    if isinstance(over, dict):
        for site, spec in over.items():
            if site not in table or not isinstance(spec, dict):
                continue
            t = table[site]
            o = {k: v.strip() for k, v in spec.items() if isinstance(v, str) and v.strip() and len(v) <= 500}
            if o.get("url", "").startswith(SITES[site]["url"]):
                t["url"] = o["url"]
            if "links" in o or "path" in o:
                t["list"] = _LIST_TMPL % (json.dumps(o.get("path", t["path"])), json.dumps(o.get("links", t["links"])))
            if "user" in o or "assistant" in o:
                t["collect"] = _COLLECT_TMPL % (json.dumps(o.get("user", "")), json.dumps(o.get("assistant", "")))
            if "logged_out" in o:
                t["logged_out"] = _LOGGED_OUT_TMPL % json.dumps(o["logged_out"])
    return table


# ---------------------------------------------------------------- 브라우저 찾기 · 프로필
def supported():
    """이 OS 에서 쓸 수 있는지. 창을 '화면 밖 + 최소화'로 숨기는 방식이 Windows 에서만 통함
    (macOS 는 창을 화면 밖에 둘 수 없어 동기화 창이 그대로 보이고, 펫이 강제 종료될 때 브라우저를 같이 끝내는 장치도 없음)"""
    return sys.platform == "win32"


def find_browser():
    cands = []
    if sys.platform == "win32":
        chrome, edge = "Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"
        for var, rel in (("PROGRAMFILES", chrome), ("PROGRAMFILES(X86)", chrome), ("LOCALAPPDATA", chrome),
                         ("PROGRAMFILES(X86)", edge), ("PROGRAMFILES", edge)):
            if os.environ.get(var):
                cands.append(Path(os.environ[var]) / rel)
    elif sys.platform == "darwin":
        roots = (Path("/Applications"), Path.home() / "Applications")
        cands += [r / "Google Chrome.app/Contents/MacOS/Google Chrome" for r in roots]
        cands += [r / "Microsoft Edge.app/Contents/MacOS/Microsoft Edge" for r in roots]
    else:
        for n in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"):
            if shutil.which(n):
                return shutil.which(n)
    for c in cands:
        if c.exists():
            return str(c)
    return None


def _browser_exe():
    """프로필을 만든 브라우저를 계속 씀 (엣지로 만든 프로필을 나중에 설치한 크롬으로 열면 로그인이 풀릴 수 있음)"""
    try:
        exe = (PROFILE / "mochi-browser.txt").read_text(encoding="utf-8").strip()
        if exe and os.path.exists(exe):
            return exe
    except OSError:
        pass
    return find_browser()


def _base_args(exe):
    return [exe, f"--user-data-dir={PROFILE}", "--no-first-run", "--no-default-browser-check",
            "--disable-sync", "--lang=ko-KR", "--window-size=1280,900",
            "--disk-cache-size=33554432", "--media-cache-size=1048576",     # 캐시 상한 (32 MB / 1 MB)
            "--disable-component-update"]                                    # 부가 구성 요소를 내려받아 프로필이 커지는 것 방지


def _profile_in_use(profile):
    """그 프로필로 브라우저가 떠 있는지 (프로세스를 뒤지지 않고 크롬 자신의 잠금 표시로 확인)"""
    try:
        if sys.platform == "win32":
            # 크롬은 실행 중 'lockfile' 을 남이 지울 수 없게 열어 둠 → 지워 보면 알 수 있음 (잡혀 있으면 PermissionError).
            # 파일이 '있는지'만 보면 안 됨: 정전·블루스크린 때는 이 파일이 남아서, 그 뒤로 영영 '열려 있음'으로 착각하게 됨.
            # 지워진다 = 아무도 안 잡고 있는 찌꺼기 (크롬도 다음에 뜰 때 그냥 새로 만듦)
            try:
                os.remove(profile / "lockfile")
            except FileNotFoundError:
                pass
            return False
        pid = int(os.readlink(profile / "SingletonLock").rsplit("-", 1)[1])     # "컴퓨터이름-프로세스번호"
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except (OSError, ValueError, IndexError):
        return False


def _endpoint(profile):
    """브라우저가 프로필 폴더에 적어 둔 원격 제어 주소 → (포트, 경로) 또는 None"""
    try:
        parts = (profile / "DevToolsActivePort").read_text(encoding="utf-8", errors="replace").split()
        port = int(parts[0])
        if 0 < port < 65536 and parts[1].startswith("/devtools/browser/"):
            return port, parts[1]
    except (OSError, ValueError, IndexError):
        pass
    return None


def _has_profile_arg(cmdline, profile):
    """브라우저 실행 명령에 '이 프로필 폴더로 띄움'(--user-data-dir=...)이 들어 있는지"""
    def norm(x):
        return x.replace('"', "").replace("\\\\", "\\").replace("\\", "/").lower()
    line, want = norm(cmdline), "--user-data-dir=" + norm(str(profile)).rstrip("/")
    i = line.find(want)
    return i >= 0 and line[i + len(want):i + len(want) + 1] in ("", " ", "/")


def _legacy_leftover(profile):
    """고정 포트(LEGACY_PORT)를 쓰던 예전 버전이 남긴 숨은 동기화 브라우저에 연결 → CDP 또는 None.
    (고정 포트로 띄운 크롬은 프로필 폴더에 DevToolsActivePort 를 남기지 않아서 _endpoint 로는 못 찾음)
    그 포트에서 답하는 것이 '이 프로필'로 뜬 브라우저임을 실행 명령으로 확인했을 때만 돌려줌 → 다른 프로그램은 건드리지 않음"""
    c = None
    try:
        import http.client                      # urllib 과 달리 프록시 설정을 타지 않고 바로 연결함
        h = http.client.HTTPConnection("127.0.0.1", LEGACY_PORT, timeout=0.5)
        try:
            h.request("GET", "/json/version")
            info = json.loads(h.getresponse().read(65536))
        finally:
            h.close()
        path = "/" + str(info.get("webSocketDebuggerUrl") or "").split("/", 3)[3]
        if not path.startswith("/devtools/browser/"):
            return None
        c = CDP(LEGACY_PORT, path, timeout=1.0)
        line = c.call("SystemInfo.getInfo", timeout=5).get("commandLine")
        if isinstance(line, str) and _has_profile_arg(line, profile):
            return c
    except Exception:
        pass
    if c is not None:
        c.close()
    return None


def _close_leftover(profile, wait=8.0):
    """예전 펫이 남긴 숨은 동기화 브라우저를 정상 종료시킴 → 프로필이 풀렸으면 True.
    프로필 폴더에 적힌 주소(그 브라우저만의 임의 ID 포함)로 접속하고, 그게 없으면 예전 버전의 고정 포트를 확인함
    (이 프로필로 뜬 브라우저일 때만) → 다른 프로그램을 건드리지 않음.
    보이는 로그인 창은 원격 제어 포트가 없어서 여기서 닫히지 않음(False)"""
    c = None
    ep = _endpoint(profile)
    if ep is not None:
        try:
            c = CDP(ep[0], ep[1], timeout=1.0)
        except Exception:
            c = None
    if c is None:
        c = _legacy_leftover(profile)
    if c is None:
        return False
    try:
        c.call("Browser.close", timeout=3)
    except Exception:
        pass
    c.close()
    end = time.time() + wait
    while time.time() < end:
        if not _profile_in_use(profile):
            return True
        time.sleep(0.1)
    return False


def cleanup_leftover(wait=8.0):
    """예전 펫 실행이 남긴 숨은 동기화 브라우저가 있으면 정상 종료시킴 (펫 시작 때 작업 스레드에서 한 번 부르면 됨).
    아무것도 없으면 파일 하나 확인하고 바로 돌아옴. 보이는 로그인 창과 지금 도는 동기화는 건드리지 않음. 반환: 닫았으면 True"""
    try:
        if not supported() or busy() or login_open() or not _profile_in_use(PROFILE):
            return False
        return _close_leftover(PROFILE, wait)
    except Exception:
        return False


def _prune_caches(profile, limit=CACHE_LIMIT):
    """로그인과 무관한 캐시 폴더가 합쳐서 limit 을 넘으면 지움 (브라우저가 꺼져 있을 때만). 반환: 비운 바이트 수"""
    try:
        if _profile_in_use(profile):
            return 0
        total = 0
        for d in CACHE_DIRS:
            for root, _, files in os.walk(profile / d):
                for f in files:
                    try:
                        total += os.path.getsize(os.path.join(root, f))
                    except OSError:
                        pass
        if total <= limit:
            return 0
        for d in CACHE_DIRS:
            shutil.rmtree(profile / d, ignore_errors=True)
        return total
    except Exception:
        return 0


def _sweep_trash():
    """지우다 만 프로필 폴더(browser-profile.del-*)를 백그라운드에서 마저 지움"""
    def work():
        for base in {PROFILE.parent, settings.LOCAL_DIR, DATA_DIR}:
            try:
                for d in base.glob("browser-profile.del-*"):
                    shutil.rmtree(d, ignore_errors=True)
            except OSError:
                pass
    threading.Thread(target=work, daemon=True).start()


# ---------------------------------------------------------------- 로그인 창 (보이는 창)
def login_window():
    """보이는 창으로 로그인 (처음 한 번). 사용자가 닫으면 끝. 프로필 폴더는 여기서만 만들어짐"""
    global _login
    if not supported():
        raise RuntimeError(WIN_ONLY_MSG)
    exe = _browser_exe()
    if not exe:
        raise RuntimeError("크롬이나 엣지를 찾지 못했어요")
    if busy():
        raise RuntimeError("지금 동기화하는 중이에요. 끝난 뒤 다시 눌러주세요")
    args = _base_args(exe) + ["https://chatgpt.com/", "https://claude.ai/"]
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if login_open():                    # 이미 열려 있음 → 같은 프로필로 한 번 더 실행하면 그 창이 앞으로 나옴
        subprocess.Popen(args, **quiet)
        return _login
    PROFILE.mkdir(parents=True, exist_ok=True)
    if _profile_in_use(PROFILE):
        _close_leftover(PROFILE, wait=4.0)      # 숨은 브라우저가 남아 있으면 로그인 창이 그 안에서(안 보이게) 열려 버림
    try:
        marker = PROFILE / "mochi-browser.txt"
        if not marker.exists():
            marker.write_text(exe, encoding="utf-8")
    except OSError:
        pass
    _login = subprocess.Popen(args, **quiet)    # 사용자가 쓰는 창이라 펫 수명에 묶지 않음
    return _login


def login_open():
    """login_window() 로 띄운 창이 아직 열려 있는지"""
    p = _login
    return p is not None and p.poll() is None


# ---------------------------------------------------------------- CDP (크롬 원격 제어)
class CDP:
    """원격 제어 연결 하나. 항상 127.0.0.1 로 직접 연결함 (시스템·환경 변수의 프록시 설정을 타지 않게 소켓을 직접 엶)"""

    def __init__(self, port, path, timeout=10, stop=None):
        import websocket
        sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        try:
            self.ws = websocket.create_connection(f"ws://127.0.0.1:{port}{path}", timeout=timeout,
                                                  suppress_origin=True, socket=sock)
        except Exception:
            sock.close()
            raise
        self.n = 0
        self.stop = stop

    def call(self, method, params=None, timeout=30):
        self.n += 1
        rid = self.n
        self.ws.send(json.dumps({"id": rid, "method": method, "params": params or {}}))
        end = time.time() + timeout
        while True:
            left = end - time.time()
            if left <= 0:
                raise RuntimeError("브라우저가 응답하지 않아요")
            if self.stop is not None and self.stop():
                raise _Stop()
            sock = self.ws.sock
            if sock is None:
                raise RuntimeError("브라우저와 연결이 끊겼어요")
            if not select.select([sock], [], [], min(0.3, left))[0]:
                continue                                    # 기다리는 동안에도 0.3초마다 중단 요청을 확인
            self.ws.settimeout(max(2.0, left))
            msg = json.loads(self.ws.recv())
            if msg.get("id") == rid:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"].get("message", "cdp error"))[:120])
                return msg.get("result") or {}

    def eval(self, js, timeout=30):
        r = self.call("Runtime.evaluate", {"expression": js, "returnByValue": True, "awaitPromise": True}, timeout)
        if r.get("exceptionDetails"):
            raise RuntimeError("페이지 스크립트 오류")
        return (r.get("result") or {}).get("value")

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


class Browser:
    """동기화용 브라우저: '화면 밖 + 최소화' 창 (headless 는 사이트가 사람 확인을 요구해서 쓰지 않음).
    (macOS 는 창을 화면 밖에 둘 수 없어 다른 방법이 필요함 — 지금은 Windows 기준)"""

    def __init__(self, stop=None):
        self.profile = PROFILE
        self.stop = stop or (lambda: False)
        self.proc = self.browser = self.port = self.path = None
        exe = _browser_exe()
        if not exe:
            raise RuntimeError("크롬이나 엣지를 찾지 못했어요")
        if not self.profile.exists():
            raise RuntimeError("먼저 로그인 창을 열어 로그인해주세요")
        try:
            importlib.import_module("websocket")    # 없으면 브라우저를 띄워 놓고 30초를 기다리게 되므로 먼저 확인
        except Exception:
            raise RuntimeError("브라우저 제어 모듈(websocket-client)을 불러오지 못했어요")
        if _profile_in_use(self.profile) and not _close_leftover(self.profile):
            raise RuntimeError(IN_USE_MSG)
        try:
            (self.profile / "DevToolsActivePort").unlink()      # 지난번 주소가 남아 있으면 헷갈리므로 지우고 시작
        except OSError:
            pass
        args = _base_args(exe) + ["--remote-debugging-port=0",   # 0 = 빈 포트를 알아서 고름 (고정 포트를 열어 두지 않음)
                                  "--disable-extensions",        # 로그인 창에서 깐 확장 프로그램이 자리 비운 사이에 돌지 않게 (로그인 창은 그대로)
                                  "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                                  "--disable-backgrounding-occluded-windows",
                                  "--window-position=-32000,-32000", "--start-minimized", "about:blank"]
        flags = (proc.NO_WINDOW | proc.BELOW_NORMAL) if proc is not None else getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(args, creationflags=flags, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if proc is not None:
            proc.tie(self.proc)                                 # 펫이 어떤 이유로든 끝나면 이 브라우저도 같이 끝남
        try:
            self._connect()
        except BaseException:
            self.close()
            raise

    def _connect(self):
        end = time.time() + START_TIMEOUT
        gone = None
        while time.time() < end:
            if self.stop():
                raise _Stop()
            ep = _endpoint(self.profile)
            if ep is not None:
                try:
                    self.browser = CDP(ep[0], ep[1], timeout=5)
                    self.port, self.path = ep
                    return
                except Exception:
                    pass
            if self.proc.poll() is not None:
                # 포트를 열지 않고 바로 끝남 = 같은 프로필의 다른 브라우저(로그인 창 등)에게 일을 넘기고 나간 것
                gone = gone or time.time()
                if time.time() - gone > 1.5:
                    if self.proc.returncode == 0:
                        raise RuntimeError(IN_USE_MSG)
                    raise RuntimeError(f"브라우저가 시작하다가 꺼졌어요 (코드 {self.proc.returncode})")
            time.sleep(0.1)
        raise RuntimeError("브라우저를 시작하지 못했어요")

    def page(self, url):
        t = self.browser.call("Target.createTarget", {"url": url})
        tid = t["targetId"]
        for _ in range(25):
            try:
                page = CDP(self.port, f"/devtools/page/{tid}", stop=self.stop)
                page.tid = tid
                return page
            except Exception:
                if self.stop():
                    raise _Stop()
                time.sleep(0.2)
        raise RuntimeError("페이지 연결 실패")

    def close_page(self, page):
        try:
            self.browser.call("Target.closeTarget", {"targetId": page.tid}, timeout=5)
        except Exception:
            pass
        page.close()

    def request_close(self):
        """다른 스레드에서 부르는 종료 요청: 별도 연결로 보내므로 동기화 스레드의 연결과 섞이지 않음"""
        if self.port is None:
            return
        try:
            c = CDP(self.port, self.path, timeout=1.0)
            try:
                c.call("Browser.close", timeout=2)
            finally:
                c.close()
        except Exception:
            pass

    def close(self):
        """정상 종료를 요청하고 끝날 때까지 기다림 (쿠키·로그인 정보가 저장되도록). 너무 오래 걸리면 강제 종료"""
        p, asked = self.proc, False
        if self.browser is not None:
            asked = True                                        # 연결된 적이 있으면 기다려 줌 (이미 닫히는 중일 수도 있음)
            self.browser.stop = None
            try:
                self.browser.call("Browser.close", timeout=5)
            except Exception:
                pass
            self.browser.close()
            self.browser = None
        if p is not None:
            try:
                p.wait(timeout=CLOSE_WAIT if asked else 0.1)
            except Exception:
                try:
                    p.kill()
                    p.wait(timeout=5)
                except Exception:
                    pass
            end = time.time() + 3
            while time.time() < end and _profile_in_use(self.profile):      # 딸린 프로세스까지 다 끝나길 잠깐 기다림
                time.sleep(0.1)
        try:
            (self.profile / "DevToolsActivePort").unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- 상태 · 중단 · 초기화
def busy():
    """동기화가 돌고 있는지"""
    return _lock.locked()


def abort(wait=2.0):
    """돌고 있는 동기화를 바로 멈추고 그 브라우저를 닫음 (펫을 끌 때 부름). 읽음 표시가 저장되도록 최대 wait 초 기다림.
    돌고 있지 않으면 아무것도 하지 않고 바로 돌아옴"""
    if not busy():
        return
    _abort.set()
    br = _current
    if br is not None:
        br.request_close()
    end = time.time() + wait
    while time.time() < end and busy():
        time.sleep(0.05)


def reset_state(profile=False):
    """읽음 표시(websync_seen.json)를 지움. profile=True 면 펫 전용 브라우저 프로필도 통째로 지움(= 웹 로그인 해제).
    반환: 요청한 것을 다 지웠으면 True (브라우저 창이 열려 있어 프로필을 못 지우면 False)"""
    global _seen_cache
    if busy():
        abort(wait=5.0)
    with _state_lock:
        _seen_cache = {"_v": 2}
        for p in (SEEN_FILE, SEEN_FILE.with_name(SEEN_FILE.name + ".tmp")):
            try:
                p.unlink()
            except OSError:
                pass
    ok = not busy()
    if profile:
        p = _login
        if p is not None and p.poll() is None:              # 우리가 띄운 로그인 창이 열려 있으면 닫음
            try:
                p.terminate()
                p.wait(timeout=5)
            except Exception:
                pass
        for d in {PROFILE, settings.LOCAL_DIR / "browser-profile", DATA_DIR / "browser-profile"}:
            if not d.exists():
                continue
            if _profile_in_use(d):
                _close_leftover(d, wait=4.0)
            trash = d.with_name(f"{d.name}.del-{int(time.time() * 1000)}")
            moved = False
            for _ in range(15):                             # 방금 닫힌 브라우저가 파일을 놓을 때까지 잠깐 재시도
                try:
                    os.rename(d, trash)                     # 이름만 바꾸면 즉시 끝남. 실제 삭제는 뒤에서
                    moved = True
                    break
                except OSError:
                    time.sleep(0.2)
            ok = ok and moved
        _sweep_trash()
    return ok


# ---------------------------------------------------------------- 동기화
def _sleep(sec, stop):
    end = time.time() + sec
    while True:
        if stop():
            raise _Stop()
        left = end - time.time()
        if left <= 0:
            return
        time.sleep(min(0.2, left))


def _try_eval(page, js):
    """페이지가 이동 중이면 스크립트가 실패할 수 있음 → (성공 여부, 값)"""
    try:
        return True, page.eval(js)
    except _Stop:
        raise
    except Exception:
        return False, None


def _wait(page, js, timeout, stop, want=True):
    end = time.time() + timeout
    while time.time() < end:
        ok, v = _try_eval(page, js)
        if ok and bool(v) == want:
            return v
        _sleep(0.5, stop)
    return None


def _plain(s):
    """반쪽만 남은 이모지(짝 없는 서로게이트)를 뺌: 페이지 스크립트가 글을 길이로 자를 때 이모지가 반으로 잘릴 수 있고,
    그대로 두면 파일에 쓸 때 오류가 남"""
    try:
        s.encode("utf-8")
        return s
    except UnicodeError:
        return s.encode("utf-8", "ignore").decode("utf-8", "ignore")


def _parse(raw, kind):
    """페이지가 돌려준 JSON 을 믿지 않고 모양을 확인해서 정리"""
    try:
        data = json.loads(raw) if isinstance(raw, str) else []
    except ValueError:
        data = []
    out = []
    for x in data[:1000] if isinstance(data, list) else []:
        if not isinstance(x, dict):
            continue
        if kind == "list":
            cid = x.get("id")
            if isinstance(cid, str) and re.fullmatch(r"/[A-Za-z0-9_\-/]{1,200}", cid) and all(c["id"] != cid for c in out):
                out.append({"id": cid, "title": _plain(str(x.get("title") or ""))[:80]})
        else:
            text = _plain(x["text"]) if isinstance(x.get("text"), str) else None
            if text and text.strip():
                out.append({"role": x.get("role") if x.get("role") in ("user", "assistant", "unknown") else "assistant",
                            "text": text[:4000]})
    return out[:40] if kind == "list" else out[-500:]


def _read_conversation(page, spec, conv, stop):
    """대화 하나를 열어 메시지를 읽음 → (messages, how).
    how: 'ok' | 'fallback'(구조가 달라 본문 글로 읽음) | 'blocked'(검문 화면) | 'away'(다른 주소로 넘어감) | 'fail'"""
    origin = spec["url"].rstrip("/")
    page.call("Page.navigate", {"url": origin + conv["id"]})
    here = "location.pathname.replace(/\\/+$/, '') === " + json.dumps(conv["id"].rstrip("/"))
    msgs, last = [], None
    end = time.time() + READ_TIMEOUT
    while time.time() < end:
        _sleep(1.2, stop)
        ok, at = _try_eval(page, here)
        cur = []
        if ok and at:                               # 주소가 그 대화일 때만 (이동 전 화면이나 다른 곳으로 튕긴 화면을 읽지 않게)
            ok, raw = _try_eval(page, spec["collect"])
            cur = _parse(raw, "msgs") if ok else []
        sig = (len(cur), sum(len(m["text"]) for m in cur))
        if cur:
            msgs = cur
        if cur and sig == last:                     # 두 번 연속 개수·길이가 같음 = 다 그려졌고 답변 생성도 끝남
            return msgs, "ok"
        last = sig
    if msgs:
        return msgs, "ok"                           # 시간 안에 안정되진 않았지만 읽힌 만큼은 가져감
    ok, v = _try_eval(page, CHALLENGE_JS)
    if ok and v:
        return [], "blocked"
    ok, at = _try_eval(page, here)
    if ok and not at:
        return [], "away"                           # 다른 주소로 넘어감 (로그인 화면 등)
    ok, at = _try_eval(page, here + " && document.readyState === 'complete'")
    if ok and at:                                   # 대화 화면은 맞는데 알려진 방법으로는 안 읽힘 → 본문 글이라도
        ok, raw = _try_eval(page, FALLBACK_JS)
        cur = _parse(raw, "msgs") if ok else []
        if sum(len(m["text"]) for m in cur) >= 200:
            return cur, "fallback"
    return [], "fail"


def _sync_site(br, site, spec, rep, seen, ingest, limit, stop, say):
    name = NAMES.get(site, site)
    origin = spec["url"].rstrip("/")
    say(f"{name} 여는 중...")
    page = br.page(spec["url"])
    try:
        _wait(page, "location.href !== 'about:blank' && document.readyState === 'complete'", 20, stop)
        _sleep(2.5, stop)
        ok, v = _try_eval(page, CHALLENGE_JS)
        if ok and v:
            rep["status"] = "blocked"               # 사람인지 확인 화면 → 건드리지 않고 멈춤
            return
        convs, logged_out, read_ok = [], False, False
        end = time.time() + 15
        while True:
            ok, href = _try_eval(page, "location.href")
            href = href if ok and isinstance(href, str) else ""
            if href.startswith("chrome-error:") or (href.startswith("about:") and time.time() >= end):
                raise RuntimeError("사이트를 열지 못했어요 (인터넷 연결을 확인해주세요)")
            ok, raw = _try_eval(page, spec["list"]) if href.startswith("http") else (False, None)
            if ok:
                read_ok = True
                convs = _parse(raw, "list")
            if len(convs) > 2:
                break
            if not convs and href.startswith("http"):
                ok, v = _try_eval(page, spec["logged_out"])
                logged_out = (ok and bool(v)) or not href.startswith(origin + "/")      # 로그인 주소로 넘어간 것도 포함
            if logged_out or time.time() >= end:
                break
            _sleep(0.6, stop)
        if not read_ok:
            raise RuntimeError("페이지를 읽지 못했어요")
        if convs:                                   # 목록이 아직 채워지는 중일 수 있으니 잠깐 뒤 한 번 더 읽어 긴 쪽을 씀
            _sleep(1.0, stop)
            ok, raw = _try_eval(page, spec["list"])
            again = _parse(raw, "list") if ok else []
            if len(again) >= len(convs):
                convs = again
        if not convs:
            # 로그인 화면이라는 확실한 근거가 있거나, 전에는 목록이 보였는데 지금 없으면 → 로그인 풀림
            rep["status"] = "login" if (logged_out or seen.get("_ok_" + site)) else "empty"
            return
        seen["_ok_" + site] = 1
        rep["_listed"] = True

        # 무엇을 읽을지: 안 읽은 대화 + 지난번보다 목록 위로 올라온 대화(새 메시지가 생김) + 맨 위 대화(순서로는 알 수 없음)
        ids = [c["id"] for c in convs]
        prev = {x: i for i, x in enumerate(seen.get("_order_" + site) or [])}
        stale = set(seen.get("_stale_" + site) or [])
        skip = seen.get("_skip_" + site)
        skip = skip if isinstance(skip, dict) else {}
        for i, cid in enumerate(ids):
            pi = prev.get(cid)
            if pi is not None and any(prev.get(y, 10 ** 9) < pi for y in ids[i + 1:]):
                stale.add(cid)
                skip.pop(cid, None)                 # 위로 올라왔으면 안 읽히던 대화도 다시 시도
        stale.add(ids[0])
        stale &= set(ids)
        skip = {k: v for k, v in skip.items() if k in ids}

        def need(cid):
            return (cid not in seen or cid in stale) and skip.get(cid, 0) < SKIP_AFTER

        def remember():
            seen["_order_" + site], seen["_stale_" + site], seen["_skip_" + site] = ids, sorted(stale), skip
            rep["remaining"] = sum(1 for cid in ids if need(cid))

        remember()
        queue = [c for c in convs if need(c["id"])][:max(1, int(limit))]
        total, tried, good, failed_ids, store_err = len(queue), set(), 0, [], None
        while queue:
            if stop():
                raise _Stop()
            c = queue.pop(0)
            say(f"{name} 대화 읽는 중 ({rep['checked'] + 1}/{max(total, rep['checked'] + 1)})")
            msgs, how = _read_conversation(page, spec, c, stop)
            rep["checked"] += 1
            tried.add(c["id"])
            if how == "blocked":
                rep["status"] = "blocked"
                break
            added = 0
            if msgs:
                try:
                    added = int(ingest({"source": site, "title": c["title"], "messages": msgs}) or 0)
                except _Stop:
                    raise
                except Exception as e:
                    # 읽기는 했는데 저장을 못 함(디스크 등): '읽음'으로 표시하지 않고 다음 대화로 넘어감.
                    # 여기서 사이트 전체를 접으면, 이 대화가 매번 맨 앞에서 걸려 그 아래 대화들이 영영 안 읽힘
                    store_err, msgs = e, []
            if msgs:
                rep["new"] += added
                seen[c["id"]] = int(time.time())    # 메시지를 실제로 읽은(그리고 저장한) 대화만 '읽음'
                stale.discard(c["id"])
                skip.pop(c["id"], None)
                good += 1
                if how == "fallback":
                    rep["fallback"] = rep.get("fallback", 0) + 1
                remember()
                continue
            rep["failed"] += 1
            failed_ids.append(c["id"])
            if how == "away":
                ok, v = _try_eval(page, spec["logged_out"])
                if ok and v:
                    rep["status"] = "login"         # 읽는 도중 로그인이 풀려 로그인 화면으로 넘어감
                    break
            if good == 0 and rep["failed"] >= 2:
                break                               # 연달아 못 읽음 → 화면 구조가 바뀐 것. 더 열어 보지 않음
            if not queue and good == 0:             # 하나만 열어 봤는데 실패 → 그 대화만 이상한지 다른 대화로 한 번 더 확인
                extra = next((x for x in convs if x["id"] not in tried), None)
                if extra is not None:
                    queue.append(extra)
        if rep["status"] == "ok" and good == 0 and store_err is not None:
            # 화면은 읽혔는데 저장이 안 된 것 → '화면 구조가 바뀜'(unreadable)이 아니라 오류로 알림
            rep["status"], rep["error"] = "error", f"읽어온 대화를 저장하지 못했어요 ({type(store_err).__name__})"
        elif rep["status"] == "ok" and good == 0 and rep["failed"] and (rep["failed"] >= 2 or len(convs) == 1):
            rep["status"] = "unreadable"            # 열었지만 하나도 못 읽음 (아무것도 '읽음'으로 표시하지 않았음)
        elif good:
            for cid in failed_ids:                  # 다른 대화는 읽히는데 이것만 안 읽힘 → 횟수를 세어 두고 몇 번 뒤엔 건너뜀
                skip[cid] = skip.get(cid, 0) + 1
        remember()
    finally:
        br.close_page(page)


def _msg(e):
    """예외 → 사용자에게 보여줄 짧은 이유. 브라우저와의 연결 문제가 아닌 것을 '연결이 끊겼다'고 하지 않음"""
    if isinstance(e, RuntimeError) and str(e):
        return str(e)[:120]
    lost = isinstance(e, (OSError, EOFError)) or type(e).__module__.split(".")[0] == "websocket"
    return ("브라우저와 연결이 끊겼어요" if lost else "동기화하다가 오류가 났어요") + f" ({type(e).__name__})"


def sync_once(ingest, limit=10, sites=("chatgpt", "claude"), status=None, cancel=None):
    """새 메시지를 ingest({"source", "title", "messages"}) 로 넘김 (작업 스레드에서 부를 것).
    cancel: threading.Event 또는 True/False 를 돌려주는 함수 — 켜지면 하던 대화에서 바로 멈추고 정리함.
    반환: {사이트: {"status": "ok"|"login"|"blocked"|"empty"|"unreadable"|"error", "checked", "new", "failed", "remaining",
                    "error"(있을 때만), "fallback"(본문 글로 읽은 대화 수, 있을 때만), "cancelled"(중간에 멈췄을 때만)},
           "error": 사이트를 하나도 못 연 경우의 이유}"""
    global _current
    if not supported():
        return {"error": WIN_ONLY_MSG}
    if not PROFILE.exists():
        return {"error": "먼저 로그인 창을 열어 로그인해주세요"}
    if login_open():
        return {"error": "로그인 창이 아직 열려 있어요. 창을 닫은 뒤 다시 눌러주세요"}
    if not _lock.acquire(blocking=False):
        return {"error": "이미 동기화하는 중이에요"}
    report = {}
    try:
        _abort.clear()

        def stop():
            if _abort.is_set():
                return True
            try:
                return bool(cancel.is_set() if hasattr(cancel, "is_set") else cancel()) if cancel is not None else False
            except Exception:
                return False

        def say(s):
            try:
                if status:
                    status(s)
            except Exception:
                pass

        table = _sites()
        todo = [s for s in (sites or ()) if s in table]
        if not todo:
            return {"error": "동기화할 사이트가 없어요"}
        seen = _load_seen()
        br = None
        try:
            br = Browser(stop)
            _current = br
            say("브라우저 준비됨")
            for site in todo:
                if stop():
                    break
                rep = report[site] = {"status": "ok", "checked": 0, "new": 0, "failed": 0, "remaining": 0}
                try:
                    _sync_site(br, site, table[site], rep, seen, ingest, limit, stop, say)
                except Exception as e:              # 한 사이트의 실패가 다른 사이트를 막지 않게
                    if isinstance(e, _Stop) or stop():
                        if rep.pop("_listed", None):
                            rep["cancelled"] = True     # 읽던 중에 멈춤 (읽은 데까지는 저장됨)
                        else:
                            del report[site]            # 로그인 상태도 확인하기 전에 멈춤 → 결과 없음
                        break
                    rep["status"], rep["error"] = "error", _msg(e)
                rep.pop("_listed", None)
        except _Stop:
            pass
        except Exception as e:
            if not report:
                report["error"] = _msg(e)
        finally:
            try:
                _save_seen()                        # 어떤 식으로 끝나든 읽은 데까지의 표시는 남김
            except Exception:
                pass
            _current = None
            if br is not None:
                br.close()
            _prune_caches(PROFILE)
            _sweep_trash()
        if not report:
            report["error"] = "동기화를 중간에 멈췄어요"
    finally:
        _lock.release()
    return report
