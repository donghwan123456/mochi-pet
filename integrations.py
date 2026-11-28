# -*- coding: utf-8 -*-
"""다른 AI 툴에 펫 기억(MCP 서버)을 등록/해제 + 로컬 AI 툴 기록 위치

- Claude 데스크톱 앱: 설정 파일(claude_desktop_config.json)에 항목 하나를 넣고 뺌.
  남의 설정 파일이므로: 못 읽는 파일은 절대 덮어쓰지 않고, 처음 고치기 전에 백업(.mochi-bak)을 남기고, 임시 파일로 쓴 뒤 바꿔치기함
- Claude Code / Codex: 각자의 CLI(`mcp add` / `mcp remove`)로 등록. CLI 를 띄우는 건 느리므로(수 초)
  등록해 둔 명령을 integrations.json 에 적어 두고, 그대로면 아무것도 실행하지 않음. exe 를 옮겨 명령이 달라졌으면 지우고 다시 등록
- 등록하는 실행 파일 (배포판, Windows): 펫 본체(Mochi.exe --mcp)가 아니라 기억 도구만 든 작은 exe.
  본체 안에 들어 있는 것을 %LOCALAPPDATA%\\Mochi\\mcp\\MochiMemory.exe 로 꺼내 두고 그 경로를 등록함 (install_helper)
  → 다른 AI 앱이 대화마다 띄울 때 빠르고, 사용자가 Mochi.exe 를 옮기거나 지워도 등록이 깨지지 않음
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import settings

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
HOME = Path.home()
if sys.platform == "win32":
    _CFG_ROOT = Path(os.environ.get("APPDATA") or HOME / "AppData" / "Roaming")
elif sys.platform == "darwin":
    _CFG_ROOT = HOME / "Library" / "Application Support"
else:
    _CFG_ROOT = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")
CLAUDE_DESKTOP_CFG = _CFG_ROOT / "Claude" / "claude_desktop_config.json"
USER_CLAUDE_DIR = HOME / ".claude"          # 사용자가 직접 쓰는 Claude Code (펫 전용 폴더와 다름)
USER_CODEX_DIR = HOME / ".codex"
SERVER_NAME = "mochi-memory"
STATE = settings.DATA_DIR / "integrations.json"     # {"claude_code": [등록한 명령...], "codex": [...], "fail": {...}}
RETRY_AFTER = 24 * 3600                     # 등록에 실패한 CLI 는 하루 뒤에 다시 시도 (시작할 때마다 띄우지 않게)

HELPER_NAME = "MochiMemory.exe"             # 기억 도구만 든 작은 exe (build.cmd 가 본체 안 mcp/ 에 넣어 둠)
HELPER_RETRY = 600                          # 꺼내 둔 파일을 새것으로 못 바꿨을 때 다시 시도하기까지 (초)

_lock = threading.Lock()                    # 등록과 해제가 동시에 돌지 않게
# 꺼내 둔 exe 를 다루는 구간 전용. _lock 과 따로 둠: _lock 은 CLI 를 띄우는 동안(길면 몇 분) 잡혀 있고 그 안에서 server_command 를 부름
_helper_lock = threading.Lock()
_helper_ok = None                           # 내용이 같다고 확인한 ((본체 안 파일 크기, 수정 시각), (꺼내 둔 파일 크기, 수정 시각))
_helper_wait = 0.0                          # 꺼내 둔 파일을 못 바꿨을 때: 이 시각까지는 예전 것을 그대로 씀
_sha_memo = {}                              # {(경로, 크기, 수정 시각): 해시} — 같은 파일을 두 번 읽지 않게


def server_command():
    """MCP 서버 실행 명령 [exe, args...].
    배포판(Windows): 꺼내 둔 작은 exe 하나. 그걸 쓸 수 없으면(본체에 안 들어 있음, 폴더에 못 씀) 예전처럼 본체 --mcp.
    등록할 때마다 '적어 둔 명령과 같은지' 보려고 불리므로 평소에는 파일 두 개의 크기·시각만 확인함"""
    if settings.FROZEN:
        helper = install_helper()
        if helper is not None:
            return [str(helper)]
        return [sys.executable, "--mcp"]
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe":
        py = py.with_name("python.exe")
    return [str(py), str(settings.APP_DIR / "mochi.pyw"), "--mcp"]


def _replace(tmp, path):
    """임시 파일을 제자리로 바꿔치기. 백신·색인 프로그램이 방금 쓴 파일을 잠깐 잡고 있으면 조금 뒤 다시 시도"""
    for i in range(6):
        try:
            return os.replace(tmp, path)
        except PermissionError:
            if i == 5:
                raise
            time.sleep(0.04)


# ---------------------------------------------------------------- 기억 도구 exe 꺼내 두기
def helper_path():
    """기억 도구 exe 를 꺼내 두는 자리. 본체를 옮기거나 새 버전으로 바꿔도 변하지 않는 경로"""
    return settings.LOCAL_DIR / "mcp" / HELPER_NAME


def _sig(path):
    """(크기, 수정 시각) — 파일이 없거나 볼 수 없으면 None. 파일을 열지 않음"""
    try:
        st = os.stat(path)
        return st.st_size, st.st_mtime_ns
    except OSError:
        return None


def _sha(path, sig):
    key = (str(path),) + sig
    if key not in _sha_memo:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        _sha_memo[key] = h.digest()
    return _sha_memo[key]


def _sweep_helper_dir(folder):
    """비켜 둔 예전 exe(이제 아무도 안 쓰는 것)와 쓰다 만 임시 파일을 지움. 아직 실행 중이면 못 지우므로 그대로 두고 다음에"""
    try:
        for p in folder.iterdir():
            old = p.name.startswith("MochiMemory.old-")
            stale = p.name.endswith(".tmp") and time.time() - p.stat().st_mtime > 600
            if old or stale:
                try:
                    p.unlink()
                except OSError:
                    pass
    except OSError:
        pass


def install_helper():
    """본체 안의 기억 도구 exe 를 helper_path() 에 꺼내 둠 → 그 경로, 쓸 수 있는 파일을 마련하지 못하면 None. 예외를 내지 않음.
    배포판 + Windows 에서만 (소스로 돌릴 때와 다른 OS 는 None → server_command 가 예전 방식으로).
    - 이미 같은 파일이 있으면 그대로 둠: 크기 → 내용(SHA-256) 순으로 비교하고, 확인한 결과는 프로세스 안에서 기억
      → 그다음부터는 두 파일의 크기·시각만 봄
    - 다르면 임시 파일에 복사한 뒤 바꿔치기 (복사하다 꺼져도 반쪽짜리 exe 가 제자리에 남지 않음)
    - 다른 AI 앱이 예전 exe 를 실행 중이면 덮어쓸 수 없음 → 이름을 바꿔 비켜 두고(실행 중에도 됨) 새것을 놓음.
      비켜 둔 것은 다음에 아무도 안 쓸 때 지움. 비켜 둘 수도 없거나 꺼내 둔 파일을 읽어 볼 수조차 없으면(다른 프로그램이 잡고 있음)
      있는 것을 계속 쓰고 나중에 다시 시도 (등록해 둔 명령이 본체 --mcp 로 되돌아갔다가 다시 바뀌는 일이 없게)"""
    global _helper_ok, _helper_wait
    if not (settings.FROZEN and sys.platform == "win32"):
        return None
    try:
        src, dst = Path(settings.resource("mcp/" + HELPER_NAME)), helper_path()
        if settings.RES_DIR not in src.parents:
            return None         # 본체 '안'에 든 것만 씀. 실행 파일 옆(다운로드 폴더일 수 있음)에 놓인 같은 이름의 파일은 믿지 않음
        with _helper_lock:
            s, d = _sig(src), _sig(dst)
            if s is None:
                return None                                 # 이 빌드에는 작은 exe 가 들어 있지 않음
            if d is not None:
                if _helper_ok == (s, d):
                    return dst                              # 평소: 여기서 끝 (파일을 열지 않음)
                if time.time() < _helper_wait:
                    return dst                              # 조금 전에 확인하거나 바꾸지 못함 → 있는 것을 계속 씀
                try:
                    same = d[0] == s[0] and _sha(src, s) == _sha(dst, d)
                except OSError:                             # 다른 프로그램(백신 등)이 잡고 있어 지금은 읽을 수 없음
                    _helper_wait = time.time() + HELPER_RETRY       # → 있는 것을 그대로 쓰고 나중에 다시 확인 (등록 명령을 바꾸지 않음)
                    return dst
                if same:
                    _helper_ok = (s, d)
                    _sweep_helper_dir(dst.parent)           # 프로세스마다 한 번: 지난번에 비켜 둔 것 정리
                    return dst
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(f"{HELPER_NAME}.{os.getpid()}-{time.time_ns()}.tmp")
            try:
                shutil.copyfile(src, tmp)
                t = _sig(tmp)
                if t is None or t[0] != s[0] or _sha(tmp, t) != _sha(src, s):
                    raise OSError("복사한 파일이 원본과 다름")
                try:
                    _replace(tmp, dst)
                except OSError:
                    if d is None:
                        raise
                    aside = dst.with_name(f"MochiMemory.old-{time.time_ns()}.exe")
                    os.rename(dst, aside)                   # 실행 중인 exe: 덮어쓰기는 안 돼도 이름 바꾸기는 됨
                    try:
                        _replace(tmp, dst)
                    except OSError:
                        os.rename(aside, dst)               # 제자리를 비워 두지 않음 (등록된 경로가 가리키는 곳)
                        raise
            except OSError:
                try:
                    tmp.unlink()
                except OSError:
                    pass
                if _sig(dst) is None:
                    return None
                _helper_wait = time.time() + HELPER_RETRY   # 예전 것도 동작은 함 → 그걸 쓰고, 매번 복사를 되풀이하지 않음
                return dst
            _sha_memo.clear()
            _helper_ok = (s, _sig(dst))
            _sweep_helper_dir(dst.parent)
            return dst
    except Exception:
        return None


def remove_helper():
    """'모찌 제거'용: 꺼내 둔 기억 도구 폴더를 지움 → 다 지웠으면(또는 원래 없으면) True.
    다른 AI 앱이 지금 실행 중인 exe 는 지울 수 없음 → 남기고 False (그 앱을 끈 뒤에 지울 수 있음).
    '기억 공유'를 끄는 것만으로는 부르지 않음 (unregister_all 은 등록만 해제)"""
    global _helper_ok, _helper_wait
    try:
        folder = helper_path().parent
        with _helper_lock:
            _helper_ok, _helper_wait = None, 0.0
            _sha_memo.clear()
            shutil.rmtree(folder, ignore_errors=True)
            return not folder.exists()
    except Exception:
        return False


# ---------------------------------------------------------------- Claude 데스크톱 앱
def _desktop_configs():
    """설치된 Claude 데스크톱 앱의 설정 파일 위치들 (일반 설치 + Microsoft Store 설치)"""
    out = []
    if CLAUDE_DESKTOP_CFG.parent.exists():
        out.append(CLAUDE_DESKTOP_CFG)
    if sys.platform == "win32":
        try:        # Store 판은 %APPDATA%\Claude 대신 패키지 전용 폴더를 씀
            pk = Path(os.environ.get("LOCALAPPDATA") or HOME / "AppData" / "Local") / "Packages"
            for d in pk.glob("Claude_*/LocalCache/Roaming/Claude"):
                if d.is_dir() and d / CLAUDE_DESKTOP_CFG.name not in out:
                    out.append(d / CLAUDE_DESKTOP_CFG.name)
        except OSError:
            pass
    return out


def claude_desktop_installed():
    return bool(_desktop_configs())


def _desktop_edit(path, entry):
    """설정 파일 하나에 항목을 넣거나(entry) 뺌(None). 반환 'added'|'already'|'removed'|'none'|'error'"""
    existed = path.exists()
    cfg = {}
    if existed:
        try:
            raw = path.read_text(encoding="utf-8-sig")      # 메모장·PowerShell 이 붙이는 BOM 허용
            if raw.strip():
                cfg = json.loads(raw)
        except Exception:
            return "error"              # 못 읽는 파일(오타, 다른 인코딩)은 건드리지 않음 — 사용자의 다른 MCP 설정이 들어 있음
        if not isinstance(cfg, dict):
            return "error"
    servers = cfg.get("mcpServers")
    if servers is None:
        servers = {}
    elif not isinstance(servers, dict):
        return "error"
    if entry is None:
        if SERVER_NAME not in servers:
            return "none"
        del servers[SERVER_NAME]
    else:
        if servers.get(SERVER_NAME) == entry:
            return "already"
        servers[SERVER_NAME] = entry
    cfg["mcpServers"] = servers
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        bak = path.with_name(path.name + ".mochi-bak")
        if existed and not bak.exists():
            shutil.copy2(path, bak)     # 처음 고치기 전 한 번만 원본을 남김
        tmp = path.with_name(path.name + ".mochi-tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        _replace(tmp, path)
    except Exception:
        return "error"
    return "removed" if entry is None else "added"


def _merge(results, order):
    for s in order:
        if s in results:
            return s
    return "none"


def register_claude_desktop():
    """반환: 'added' | 'already' | 'none'(앱 없음) | 'error'(설정 파일을 읽거나 쓸 수 없음 — 파일은 그대로 둠)"""
    cmd = server_command()
    entry = {"command": cmd[0], "args": cmd[1:]}
    return _merge([_desktop_edit(p, entry) for p in _desktop_configs()], ("added", "error", "already"))


def unregister_claude_desktop():
    """반환: 'removed' | 'none' | 'error'"""
    return _merge([_desktop_edit(p, None) for p in _desktop_configs()], ("error", "removed"))


# ---------------------------------------------------------------- Claude Code / Codex (사용자 본인 것)
def _load_state():
    try:
        st = json.loads(STATE.read_text(encoding="utf-8"))
        return st if isinstance(st, dict) else {}
    except Exception:
        return {}


def _save_state(st):
    try:
        tmp = STATE.with_name(STATE.name + ".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
        _replace(tmp, STATE)
    except Exception:
        pass


def _run(args, env=None, timeout=60):
    """CLI 한 번 실행 → (종료 코드, 출력). 창 없이, 입력 없이, 펫이 끝나면 같이 끝나게"""
    p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW, env=env)
    try:
        import proc
        proc.tie(p)
    except Exception:
        pass
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        try:
            p.communicate(timeout=5)
        except Exception:
            pass
        raise
    return p.returncode, out or ""


def _find(name):
    import providers
    return providers.find_cmd(name)


def _norm(s):
    return s.replace("\\\\", "\\").replace("\\", "/").lower()


def _same_command(shown, cmd):
    """`mcp get` 출력에 지금의 실행 명령이 그대로 들어 있는지 (이름만 같고 경로가 옛것이면 False)"""
    shown = _norm(shown)
    return all(_norm(part) in shown for part in cmd)


# CLI 별 차이: (실행 파일 이름, 펫 전용 설정을 가리키는 환경 변수, 범위 옵션)
_CLIS = {
    "claude_code": ("claude", "CLAUDE_CONFIG_DIR", ["-s", "user"]),
    "codex": ("codex", "CODEX_HOME", []),
}


def _user_dir(key):
    return USER_CLAUDE_DIR if key == "claude_code" else USER_CODEX_DIR


def _user_env(var):
    env = dict(os.environ)
    env.pop(var, None)                  # 펫 전용 설정이 아니라 사용자 본인의 설정에 등록
    if sys.platform != "win32":
        # macOS 에서 화면으로 실행한 앱의 PATH 는 /usr/bin:/bin 정도뿐 → npm 으로 깐 CLI('env node' 로 시작하는 스크립트)가
        # node 를 못 찾아 등록이 실패함. 펫이 AI 를 부를 때 쓰는 것과 같은 PATH(흔한 설치 폴더 포함)를 넘김
        try:
            import providers
            env["PATH"] = providers.node_env().get("PATH") or env.get("PATH", "")
        except Exception:
            pass
    return env


def _register_cli(key, force=False):
    name, var, scope = _CLIS[key]
    if not _user_dir(key).exists():
        return "none"
    cmd = server_command()
    st = _load_state()
    if not force:
        if st.get(key) == cmd:
            return "already"            # 등록해 둔 명령 그대로 → CLI 를 띄우지 않음
        fail = (st.get("fail") or {}).get(key) or {}
        if fail.get("cmd") == cmd and time.time() - float(fail.get("at") or 0) < RETRY_AFTER:
            return "error"              # 얼마 전에 같은 명령으로 실패함 → 매번 다시 띄우지 않음
    c = _find(name)
    if not c:
        return "none"
    env = _user_env(var)
    result = "error"
    try:
        rc, out = _run([c, "mcp", "get", SERVER_NAME], env)
        if rc == 0 and _same_command(out, cmd):
            result = "already"
        else:
            removed = False
            if rc == 0:                 # 이름은 있는데 명령이 다름(exe 를 옮김) → 지우고 다시
                _run([c, "mcp", "remove"] + scope + [SERVER_NAME], env)
                removed = True
            add = [c, "mcp", "add"] + scope + [SERVER_NAME, "--"] + cmd
            rc, out = _run(add, env)
            if rc != 0 and not removed:  # 'get' 은 못 찾았는데 이미 있다고 하는 경우
                _run([c, "mcp", "remove"] + scope + [SERVER_NAME], env)
                rc, out = _run(add, env)
            if rc == 0:
                result = "added"
    except Exception:
        result = "error"
    st = _load_state()
    fails = st.get("fail") if isinstance(st.get("fail"), dict) else {}
    if result == "error":
        fails[key] = {"cmd": cmd, "at": time.time()}
    else:
        st[key] = cmd
        fails.pop(key, None)
    st["fail"] = fails
    _save_state(st)
    return result


def _unregister_cli(key):
    name, var, scope = _CLIS[key]
    c = _find(name) if _user_dir(key).exists() else ""
    result = "none"
    if c:
        env = _user_env(var)
        try:
            rc, _ = _run([c, "mcp", "remove"] + scope + [SERVER_NAME], env)
            if rc == 0:
                result = "removed"
            else:
                rc, _ = _run([c, "mcp", "get", SERVER_NAME], env)
                if rc == 0:
                    return "error"      # 아직 남아 있음 → 기록도 그대로 둠
        except Exception:
            return "error"
    st = _load_state()
    st.pop(key, None)
    if isinstance(st.get("fail"), dict):
        st["fail"].pop(key, None)
    _save_state(st)
    return result


def register_claude_code(force=False):
    """사용자 본인의 Claude Code(기본 ~/.claude)에 user 범위로 등록. 반환 'added'|'already'|'none'|'error'"""
    return _register_cli("claude_code", force)


def register_codex(force=False):
    return _register_cli("codex", force)


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception:
        return "error"


def register_all(force=False):
    """세 곳에 등록 → {"claude_desktop": s, "claude_code": s, "codex": s}, s = 'added'|'already'|'none'|'error'.
    CLI 를 띄울 수 있으니 작업 스레드에서 부를 것. force=True 면 적어 둔 기록을 믿지 않고 실제로 확인"""
    with _lock:
        return {"claude_desktop": _safe(register_claude_desktop),
                "claude_code": _safe(_register_cli, "claude_code", force),
                "codex": _safe(_register_cli, "codex", force)}


def unregister_all():
    """세 곳에서 해제 → 같은 키, 값은 'removed'|'none'|'error'. 작업 스레드에서 부를 것"""
    with _lock:
        return {"claude_desktop": _safe(unregister_claude_desktop),
                "claude_code": _safe(_unregister_cli, "claude_code"),
                "codex": _safe(_unregister_cli, "codex")}
