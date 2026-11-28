# -*- coding: utf-8 -*-
"""AI 두뇌: Claude / ChatGPT 를 구독 로그인(CLI) 또는 API 키로 연결"""
import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

import characters
from settings import DATA_DIR, WORK_DIR, PROVIDERS, resource

CLAUDE_HOME = DATA_DIR / "claude"     # 개인 Claude 로그인 정보 (다른 계정과 분리)
CODEX_HOME = DATA_DIR / "codex"       # 개인 ChatGPT 로그인 정보
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
NPM_PKG = {"claude": "@anthropic-ai/claude-code", "codex": "@openai/codex"}

_npm_prefix = None


def npm_prefix():
    global _npm_prefix
    if _npm_prefix is None:
        _npm_prefix = ""
        try:
            p = subprocess.run(["npm.cmd", "prefix", "-g"], capture_output=True, text=True,
                               timeout=20, creationflags=NO_WINDOW)
            if p.returncode == 0:
                _npm_prefix = p.stdout.strip()
        except Exception:
            pass
    return _npm_prefix


def find_cmd(name, override=""):
    """CLI 실행 파일 찾기 (설정값 → PATH → npm 전역 폴더)"""
    if override and Path(override).exists():
        return override
    for n in (name + ".cmd", name + ".exe", name):
        p = shutil.which(n)
        if p:
            return p
    cands = [Path.home() / ".local" / "bin" / f"{name}.exe",          # 네이티브 설치기 (Node 불필요)
             PORTABLE_NODE / f"{name}.cmd",                            # 포터블 Node로 설치한 것
             Path(os.environ.get("APPDATA", "")) / "npm" / f"{name}.cmd"]
    if npm_prefix():
        cands.append(Path(npm_prefix()) / f"{name}.cmd")
    for c in cands:
        if c.exists():
            return str(c)
    return ""


PORTABLE_NODE = DATA_DIR / "node"     # 관리자 권한 없이 설치되는 포터블 Node.js


def portable_npm():
    p = PORTABLE_NODE / "npm.cmd"
    return str(p) if p.exists() and (PORTABLE_NODE / "node.exe").exists() else ""


def has_node():
    return bool(shutil.which("npm.cmd") or shutil.which("npm") or portable_npm())


def npm_cmd():
    return shutil.which("npm.cmd") or shutil.which("npm") or portable_npm()


def node_env():
    """포터블 Node가 있으면 PATH 앞에 붙여줌"""
    env = dict(os.environ)
    if portable_npm():
        env["PATH"] = str(PORTABLE_NODE) + os.pathsep + env.get("PATH", "")
    return env


class BackgroundProc:
    """창 없이 실행되는 CLI 작업 (로그인/설치). 출력은 줄 단위로 모으고 URL은 따로 기억"""

    def __init__(self, args, env=None, cwd=None):
        e = dict(os.environ)
        e.update(env or {})
        self.lines = []
        self.url = None
        self.proc = subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=e, cwd=cwd, text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=NO_WINDOW)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self.proc.stdout:
                line = line.rstrip()
                if line:
                    self.lines.append(line)
                m = re.search(r"https?://\S+", line)
                if m and not self.url:
                    self.url = m.group(0).rstrip(".,)")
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
        try:
            subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
                           capture_output=True, creationflags=NO_WINDOW)
        except Exception:
            pass

    def tail(self, n=6):
        return "\n".join(self.lines[-n:])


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
        import io
        import zipfile
        import requests
        try:
            if not portable_npm():
                self._log("Node.js 최신 LTS 버전 확인 중...")
                idx = requests.get("https://nodejs.org/dist/index.json", timeout=30).json()
                ver = next(e["version"] for e in idx if e.get("lts"))
                url = f"https://nodejs.org/dist/{ver}/node-{ver}-win-x64.zip"
                self._log(f"Node.js {ver} 내려받는 중... 0%")
                r = requests.get(url, stream=True, timeout=60)
                r.raise_for_status()
                total = int(r.headers.get("content-length") or 0)
                buf, got = io.BytesIO(), 0
                for chunk in r.iter_content(1 << 16):
                    buf.write(chunk)
                    got += len(chunk)
                    if total:
                        self.status = f"Node.js {ver} 내려받는 중... {got * 100 // total}%"
                self._log("압축 푸는 중...")
                tmp = DATA_DIR / "node_tmp"
                shutil.rmtree(tmp, ignore_errors=True)
                with zipfile.ZipFile(buf) as z:
                    z.extractall(tmp)
                inner = next(p for p in tmp.iterdir() if p.is_dir())
                shutil.rmtree(PORTABLE_NODE, ignore_errors=True)
                shutil.move(str(inner), str(PORTABLE_NODE))
                shutil.rmtree(tmp, ignore_errors=True)
                if not portable_npm():
                    raise RuntimeError("Node.js 압축 해제 결과가 이상해요")
            self._log(f"{NPM_PKG[self.name]} 설치 중... (1~2분)")
            p = subprocess.run([npm_cmd(), "install", "-g", NPM_PKG[self.name]], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", env=node_env(),
                               timeout=600, creationflags=NO_WINDOW)
            if p.returncode != 0:
                self.lines += (p.stderr or p.stdout).strip().splitlines()[-8:]
                raise RuntimeError("npm 설치 실패")
            self._log("설치 완료")
            self.returncode = 0
        except Exception as e:
            self._log(f"실패: {str(e)[:200]}")
            self.returncode = 1


def can_install(name):
    return True     # Node가 없어도 포터블로 받아서 설치 가능


def install_cli(name):
    """시스템/포터블 npm이 있으면 그걸로, 없으면 포터블 Node를 내려받아 설치 (전부 입력 없이 자동)"""
    if has_node():
        return BackgroundProc([npm_cmd(), "install", "-g", NPM_PKG[name]], env=node_env())
    return InstallJob(name)


def system_prompt(cfg):
    pet = cfg["pet"]
    c = characters.get(pet.get("character", "mochi"))
    text = resource("prompts/system.md").read_text(encoding="utf-8")
    for k, v in (("{name}", pet.get("name") or c["name"]), ("{story}", c.get("story", "")),
                 ("{traits}", c.get("traits", "") or "없음"), ("{voice}", c.get("voice", ""))):
        text = text.replace(k, v)
    return text.replace("{{", "{").replace("}}", "}")


def write_workspace(cfg):
    """CLI 에이전트가 읽는 성격 파일"""
    text = system_prompt(cfg)
    for fn in ("CLAUDE.md", "AGENTS.md"):
        (WORK_DIR / fn).write_text(text, encoding="utf-8")


# ================================================================== base
class Provider:
    name = ""
    needs = ""      # 설정 화면 안내

    def __init__(self, cfg):
        self.cfg = cfg
        self.ai = cfg["ai"]
        self.pet_name = cfg["pet"]["name"]
        self.system = system_prompt(cfg)
        self.busy = False
        self.history = []   # API 방식: [(role, text)]
        self.session = None  # CLI 방식: 세션 id

    def reset(self):
        self.history = []
        self.session = None

    def _reply(self, prompt):
        raise NotImplementedError

    def ask(self, text, context, done):
        """done(answer, is_error) 는 백그라운드 스레드에서 호출됨"""
        if self.busy:
            return False
        self.busy = True

        def run():
            prompt = f"[상황]\n{context}\n\n[사용자]\n{text}"
            try:
                done(self._reply(prompt).strip() or "...?", False)
            except Exception as e:
                done(self.friendly(e), True)
            finally:
                self.busy = False

        threading.Thread(target=run, daemon=True).start()
        return True

    def friendly(self, e):
        msg = str(e)
        low = msg.lower()
        if isinstance(e, subprocess.TimeoutExpired):
            return "너무 오래 걸려서 포기했어 ㅠㅠ"
        if isinstance(e, FileNotFoundError):
            return "AI 프로그램을 못 찾겠어. 설정에서 다시 연결해줘!"
        if any(s in low for s in ("login", "auth", "api key", "api_key", "credential", "401", "unauthorized")):
            return "로그인이 필요해! 설정 화면에서 연결해줘"
        if "429" in low or "rate" in low:
            return "지금 너무 바빠... 잠깐 뒤에 다시 물어봐"
        return f"머리가 아파... ({msg[:120]})"

    def test(self):
        """(성공 여부, 메시지)"""
        try:
            saved = (self.history, self.session)
            self.history, self.session = [], None
            ans = self._reply("[상황]\n연결 테스트 중\n\n[사용자]\n한 단어로 인사해줘")
            self.history, self.session = saved
            return True, ans.strip()[:60]
        except Exception as e:
            return False, str(e)[:300]

    @staticmethod
    def status(cfg):
        """(ok, 설명)"""
        return True, ""


# ================================================================== Claude CLI
class ClaudeCLI(Provider):
    name = PROVIDERS["claude_cli"]

    @staticmethod
    def cmd(cfg):
        return find_cmd("claude", cfg["ai"].get("claude_cmd", ""))

    @staticmethod
    def env():
        env = node_env()
        env["CLAUDE_CONFIG_DIR"] = str(CLAUDE_HOME)
        for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE",
                  "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT"):
            env.pop(k, None)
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
                              cwd=str(WORK_DIR))

    def _call(self, prompt, resume):
        args = [self.cmd(self.cfg), "-p", "--output-format", "json",
                "--allowedTools", "WebSearch,WebFetch"]
        if self.ai.get("claude_model"):
            args += ["--model", self.ai["claude_model"]]
        if resume:
            args += ["--resume", resume]
        p = subprocess.run(args, input=prompt, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", cwd=str(WORK_DIR),
                           env=self.env(), timeout=300, creationflags=NO_WINDOW)
        try:
            data = json.loads(p.stdout.strip().splitlines()[-1])
        except Exception:
            raise RuntimeError((p.stderr or p.stdout or "응답 없음").strip()[:300])
        if data.get("is_error"):
            raise RuntimeError(data.get("result") or "오류")
        return data

    def _reply(self, prompt):
        write_workspace(self.cfg)
        try:
            data = self._call(prompt, self.session)
        except RuntimeError:
            if not self.session:
                raise
            self.session = None
            data = self._call(prompt, None)
        self.session = data.get("session_id") or self.session
        return data.get("result") or ""


# ================================================================== Codex CLI
class CodexCLI(Provider):
    name = PROVIDERS["codex_cli"]

    @staticmethod
    def cmd(cfg):
        return find_cmd("codex", cfg["ai"].get("codex_cmd", ""))

    @staticmethod
    def env():
        env = node_env()
        env["CODEX_HOME"] = str(CODEX_HOME)
        env.pop("OPENAI_API_KEY", None)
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
        return BackgroundProc([CodexCLI.cmd(cfg), "login"], env=CodexCLI.env(), cwd=str(WORK_DIR))

    def _call(self, prompt, resume):
        args = [self.cmd(self.cfg), "exec", "--json", "--skip-git-repo-check"]
        if resume:
            args += ["resume", resume]
        args.append(prompt)
        p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", cwd=str(WORK_DIR), env=self.env(),
                           timeout=300, creationflags=NO_WINDOW)
        thread, text = None, ""
        for line in p.stdout.splitlines():
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if ev.get("type") == "thread.started":
                thread = ev.get("thread_id")
            elif ev.get("type") == "item.completed":
                item = ev.get("item") or {}
                if item.get("type") == "agent_message":
                    text = item.get("text") or text
            elif ev.get("type") in ("error", "turn.failed"):
                raise RuntimeError(str(ev.get("message") or ev.get("error") or ev)[:300])
        if not text:
            raise RuntimeError((p.stderr or p.stdout or "응답 없음").strip()[-300:])
        return thread, text

    def _reply(self, prompt):
        write_workspace(self.cfg)
        try:
            thread, text = self._call(prompt, self.session)
        except RuntimeError:
            if not self.session:
                raise
            self.session = None
            thread, text = self._call(prompt, None)
        self.session = thread or self.session
        return text


# ================================================================== API 방식 공통
class APIProvider(Provider):
    MAX_TURNS = 12

    def _push(self, role, text):
        self.history.append((role, text))
        self.history = self.history[-self.MAX_TURNS * 2:]


class ClaudeAPI(APIProvider):
    name = PROVIDERS["claude_api"]

    @staticmethod
    def status(cfg):
        return (True, "키 입력됨") if cfg["ai"].get("claude_api_key") else (False, "API 키를 입력하세요")

    def _reply(self, prompt):
        import anthropic
        client = anthropic.Anthropic(api_key=self.ai["claude_api_key"], timeout=120.0)
        model = self.ai.get("claude_model") or "claude-opus-5-5"
        msgs = [{"role": r, "content": t} for r, t in self.history] + \
               [{"role": "user", "content": prompt}]
        kwargs = dict(model=model, max_tokens=2048, system=self.system, messages=msgs,
                      output_config={"effort": "low"})
        try:
            # 안전 분류기가 거절하면 서버가 다른 모델로 자동 대체
            res = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"],
                                              fallbacks="default", **kwargs)
        except (TypeError, anthropic.BadRequestError):
            res = client.messages.create(**kwargs)
        if res.stop_reason == "refusal":
            return "그건 대답하기 어려워 ㅠㅠ"
        text = "".join(b.text for b in res.content if b.type == "text")
        self._push("user", prompt)
        self._push("assistant", text)
        return text


class OpenAIAPI(APIProvider):
    name = PROVIDERS["openai_api"]

    @staticmethod
    def status(cfg):
        return (True, "키 입력됨") if cfg["ai"].get("openai_api_key") else (False, "API 키를 입력하세요")

    def _reply(self, prompt):
        from openai import OpenAI
        client = OpenAI(api_key=self.ai["openai_api_key"], timeout=120.0)
        model = self.ai.get("openai_model") or "gpt-5.5"
        msgs = [{"role": r, "content": t} for r, t in self.history] + \
               [{"role": "user", "content": prompt}]
        res = client.responses.create(model=model, instructions=self.system, input=msgs)
        text = res.output_text
        self._push("user", prompt)
        self._push("assistant", text)
        return text


CLASSES = {"claude_cli": ClaudeCLI, "claude_api": ClaudeAPI,
           "codex_cli": CodexCLI, "openai_api": OpenAIAPI}


def make(cfg):
    cls = CLASSES.get(cfg["ai"].get("provider"))
    return cls(cfg) if cls else None
