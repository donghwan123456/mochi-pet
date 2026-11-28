# -*- coding: utf-8 -*-
"""로컬 AI 툴 기록에서 기억 추출: Claude Code 세션/자동 메모리, Codex 세션 (전부 이 PC의 파일)

- 지난번에 읽은 곳 '다음부터'만 읽음: 파일마다 읽은 위치(바이트)를 상태 파일에 적어 두고, 새로 덧붙은 줄만 한 줄씩 읽음
  (수백 MB 짜리 기록도 통째로 메모리에 올리지 않음)
- 최근에 쓴 파일부터, 한 번에 MAX_CHARS 글자까지만. 밀린 기록은 버리지 않고 여러 번에 나눠 읽음
- 사람이 직접 친 말만: 하위 에이전트에게 준 지시, 요약(압축) 기록, 시스템이 끼워 넣은 글은 뺌
- collect() 는 읽기만 하고, 기억 저장이 끝난 뒤 mark_done(token) 을 불러야 읽은 위치가 저장됨
- 내주는 글은 비밀번호·API 키·토큰을 "[가림]"으로 바꾼 것 (작업하다 붙여 넣은 비밀값이 AI 로 넘어가 '기억'이 되지 않게)
"""
import json
import os
import re
import threading
import time

import settings
from bridge import mask_secrets
from integrations import USER_CLAUDE_DIR, USER_CODEX_DIR

STATE = settings.DATA_DIR / "local_import_state.json"
MAX_CHARS = 14000             # 한 번에 AI 로 보내는 글자 수
LINE_CUT = 400                # 발화 하나를 자르는 길이
MEMO_CUT = 1500               # 메모(.md) 파일 하나에서 가져오는 길이
MAX_LINE_BYTES = 200_000      # 이보다 긴 줄(붙여 넣은 파일, 도구 결과 등)은 읽지 않고 건너뜀
MAX_SCAN_BYTES = 64 * 2 ** 20 # 한 번에 훑는 양. 넘으면 다음 번에 이어서
MAX_AGE_DAYS = 90             # 처음 보는 파일은 최근 이 기간 안에 쓴 것만 (몇 년 치 옛 기록까지 AI 로 보내지 않음). 0 이면 제한 없음
STALE_TAIL_SEC = 60           # 줄바꿈 없이 끝난 마지막 줄: 이 시간 넘게 그대로면 '쓰다 만 줄'로 보고 넘김

_lock = threading.Lock()       # 상태 파일을 읽고 쓰는 짧은 구간만 보호 (파일을 훑는 동안에는 잡지 않음)
_backlog = None               # 마지막으로 훑었을 때 못 읽고 남긴 게 있었는지 (None = 아직 모름 → 상태 파일을 봄)
_gen = 0                      # reset_state() 가 올림 → 그 전에 받아 둔 token 은 무효

# 사람이 친 말이 아닌 것들 (툴이 사용자 발화 자리에 끼워 넣는 글)
_SKIP_PREFIX = ("<", "[Request interrupted", "Caveat: The messages below", "This session is being continued",
                "# AGENTS.md instructions", "Base directory for this skill")
# 툴이 쓰는 묶음 태그: 이름에 '-' 나 '_' 가 들어감 (system-reminder, ide_opened_file, command-name, environment_context ...)
_TAG_OPEN = re.compile(r"<([a-z][a-z0-9]*(?:[-_][a-z0-9]+)+)>")
_TAG_CLOSE = re.compile(r"</([a-z][a-z0-9]*(?:[-_][a-z0-9]+)+)>$")


# ---------------------------------------------------------------- 상태
def _state():
    try:
        st = json.loads(STATE.read_text(encoding="utf-8"))
        if isinstance(st, dict) and isinstance(st.get("files"), dict):
            st.setdefault("memos", {})
            return st
    except Exception:
        pass
    return {"files": {}, "memos": {}}       # 예전 형식({"last": 시각})은 버림: 그때는 일부만 읽고 전부 읽은 걸로 표시했음


def _save(st):
    """임시 파일에 쓰고 바꿔치기 (백신 등이 잠깐 잡고 있으면 조금 뒤 다시 시도)"""
    tmp = STATE.with_name(STATE.name + ".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    for i in range(6):
        try:
            return os.replace(tmp, STATE)
        except PermissionError:
            if i == 5:
                raise
            time.sleep(0.04)


def available():
    return USER_CLAUDE_DIR.exists() or USER_CODEX_DIR.exists()


def has_backlog():
    """지난번에 다 못 읽고 남긴 기록이 있는지 (폴더를 다시 훑지 않는 가벼운 확인)"""
    if _backlog is not None:
        return _backlog
    return bool(_state().get("backlog"))


def reset_state():
    """읽은 위치를 모두 지움 ('기억 모두 지우기'용). 다음에는 최근 기록부터 다시 읽음"""
    global _backlog, _gen
    with _lock:
        _gen += 1
        _backlog = False
        for p in (STATE, STATE.with_name(STATE.name + ".tmp")):
            try:
                p.unlink()
            except OSError:
                pass


# ---------------------------------------------------------------- 줄 고르기
def _typed(t):
    """글 한 덩어리에서 사람이 친 부분만 남김 (없으면 "").
    툴이 앞뒤에 붙이는 <태그>…</태그> 묶음(IDE 가 알려주는 열린 파일·선택 영역, system-reminder 등)은 떼어내고,
    그러고도 툴이 끼워 넣은 글로 시작하면 통째로 버림"""
    t = t.strip() if isinstance(t, str) else ""
    for _ in range(20):                                 # 앞에 붙은 묶음
        m = _TAG_OPEN.match(t) if t.startswith("<") else None
        end = t.find(f"</{m.group(1)}>", m.end()) if m else -1
        if end < 0:
            break
        t = t[end + len(m.group(1)) + 3:].lstrip()
    for _ in range(20):                                 # 뒤에 붙은 묶음
        m = _TAG_CLOSE.search(t[-80:]) if t.endswith(">") else None
        start = t.rfind(f"<{m.group(1)}>") if m else -1
        if start < 0:
            break
        t = t[:start].rstrip()
    if t.startswith(_SKIP_PREFIX):
        return ""          # 도구 결과, 시스템 삽입문, 요약 기록 제외
    return t


def _text_of(content):
    """메시지 내용 → 사람이 친 글. 여러 덩어리로 된 메시지는 덩어리마다 따로 거름
    (VS Code 등 IDE 에서 친 말은 '<ide_opened_file>…' 덩어리 뒤에 진짜 말이 오고, 진짜 말 뒤에 안내문 덩어리가 붙기도 함)"""
    if isinstance(content, str):
        return _typed(content)
    out = []
    for c in content or []:
        if isinstance(c, dict) and c.get("type") in ("text", "input_text"):
            t = _typed(c.get("text"))
            if t:
                out.append(t)
    return "\n".join(out)


def _whole_words(t):
    """길이로 자른 글에서 끝에 걸린 낱말을 버림: 반만 남은 키는 모양이 깨져서 가려지지 않고,
    앞의 줄들이 통째로 빠지면(비밀값뿐인 줄) 그 반쪽이 앞으로 당겨져 AI 로 넘어갈 수 있음"""
    return t[:max(t.rfind(" "), t.rfind("\n"), t.rfind("\t")) + 1]


def _clean(t):
    """사람이 친 글 → 비밀값을 가리고 길이를 자른 것. 가리기를 먼저 함 (잘려서 모양이 깨진 키가 남지 않게).
    아주 긴 글은 앞부분만 넉넉히 떼어 가림 (가리면 글이 짧아지므로 넉넉히)"""
    t = _typed(t)
    if len(t) > LINE_CUT * 8:
        t = _whole_words(t[:LINE_CUT * 8])
    t = mask_secrets(t).strip()
    return "" if len(t) < 4 else t[:LINE_CUT]


def _claude_line(d):
    """Claude Code 기록 한 줄 → 사용자가 친 말 (아니면 "")"""
    if d.get("type") != "user" or d.get("isSidechain") or d.get("isMeta") or d.get("isCompactSummary"):
        return ""          # 하위 에이전트 대화, 툴이 만든 줄, 대화 요약
    if str(d.get("entrypoint") or "").startswith("sdk"):
        return ""          # 다른 프로그램이 자동으로 돌린 세션
    m = d.get("message")
    if not isinstance(m, dict) or m.get("role") != "user":
        return ""
    return _clean(_text_of(m.get("content")))


def _codex_line(d):
    """Codex 기록 한 줄 → 사용자가 친 말 (아니면 "")"""
    p = d.get("payload")
    if not isinstance(p, dict):
        return ""
    if d.get("type") == "response_item" and p.get("type") == "message" and p.get("role") == "user":
        return _clean(_text_of(p.get("content")))
    if d.get("type") == "event_msg" and p.get("type") == "user_message":
        return _clean(p.get("message"))
    return ""


def _read_new(path, offset, pick, room, scan_room, taken, mtime):
    """offset 부터 새 줄을 읽어 사용자 발화를 모음 → (발화 목록, 새 offset, 읽은 바이트, 끝까지 읽었는지).
    room(남은 글자 수)이나 scan_room(남은 훑기 양)이 바닥나면 거기서 멈추고 그 위치를 돌려줌"""
    out, used, start = [], 0, offset
    with open(path, "rb") as f:
        f.seek(offset)
        while True:
            pos = f.tell()
            if pos - start >= scan_room:
                return out, pos, pos - start, False
            raw = f.readline(MAX_LINE_BYTES)
            if not raw:
                return out, pos, pos - start, True
            if not raw.endswith(b"\n"):
                if len(raw) >= MAX_LINE_BYTES:                 # 너무 긴 줄: 메모리에 올리지 않고 끝까지 흘려보냄
                    while True:
                        more = f.readline(MAX_LINE_BYTES)
                        if not more or more.endswith(b"\n"):
                            break
                    continue
                if time.time() - mtime < STALE_TAIL_SEC:       # 지금 쓰는 중인 마지막 줄 → 다음에 읽음
                    return out, pos, pos - start, True
            if b'"user' not in raw:                            # 사용자 발화가 아닌 줄은 해석하지 않음 (대부분의 줄)
                continue
            try:
                d = json.loads(raw)
            except Exception:
                continue
            t = pick(d) if isinstance(d, dict) else ""
            if not t or t in taken:                            # 같은 말 반복, Codex 가 한 턴을 두 번 적는 것 제외
                continue
            if used + len(t) + 1 > room:                       # 한도 → 이 줄부터는 다음 차례
                return out, pos, pos - start, False
            taken.add(t)
            out.append(t)
            used += len(t) + 1


# ---------------------------------------------------------------- 모으기
def _pet_dirs():
    out = []
    for d in (settings.DATA_DIR, getattr(settings, "LOCAL_DIR", None)):
        if d is not None:
            try:
                out.append(os.path.normcase(os.path.abspath(d)) + os.sep)
            except Exception:
                pass
    return out


def _candidates():
    """([(mtime, kind, path, size)], 목록을 끝까지 만들었는지) — kind: 'claude' | 'memo' | 'codex'.
    펫 자신의 폴더·하위 에이전트 기록은 제외"""
    pet = _pet_dirs()
    # Claude Code 는 작업 폴더 경로의 글자를 '-' 로 바꿔 프로젝트 폴더 이름으로 씀 → 펫 작업 폴더에서 돌린 세션도 제외
    pet_proj = re.sub(r"[^A-Za-z0-9]", "-", str(settings.DATA_DIR)).lower()
    out, complete = [], True

    def add(kind, p):
        try:
            if any((os.path.normcase(os.path.abspath(p)) + os.sep).startswith(d) for d in pet):
                return
            s = p.stat()
            out.append((s.st_mtime, kind, str(p), s.st_size))
        except OSError:
            pass

    try:
        if USER_CLAUDE_DIR.exists():
            for proj in (USER_CLAUDE_DIR / "projects").iterdir():
                if not proj.is_dir() or proj.name.lower().startswith(pet_proj):
                    continue
                for p in proj.glob("*.jsonl"):
                    if not p.name.startswith("agent-"):          # 하위 에이전트 기록
                        add("claude", p)
                for p in proj.glob("memory/*.md"):
                    add("memo", p)
    except FileNotFoundError:
        pass                                             # projects 폴더가 아직 없음
    except OSError:
        complete = False
    try:
        if USER_CODEX_DIR.exists():
            for p in (USER_CODEX_DIR / "sessions").rglob("*.jsonl"):
                add("codex", p)
    except FileNotFoundError:
        pass
    except OSError:
        complete = False
    return out, complete


def collect():
    """새로 생긴 사용자 발화/메모를 모음 → (text, files, sources, token).
    files = 실제로 글을 가져온 파일 수. token 은 이번에 읽은 위치: 기억 저장이 끝난 뒤 mark_done(token) 으로 넘겨야 저장됨
    (넘기지 않으면 다음 collect() 가 같은 부분을 다시 줌). 파일을 읽으므로 작업 스레드에서 부를 것"""
    global _backlog
    with _lock:
        st, gen = _state(), _gen
    known, memos = st["files"], st["memos"]
    horizon = time.time() - MAX_AGE_DAYS * 86400 if MAX_AGE_DAYS else 0
    cands, complete = _candidates()
    cands.sort(reverse=True)                             # 최근에 쓴 파일부터
    token = {"gen": gen, "files": {}, "memos": {}, "backlog": False,
             "listed": [c[2] for c in cands] if complete else None}    # 지금 있는 파일 목록 (없어진 파일의 기록을 치우는 데 씀)
    pieces, files, sources, taken = [], 0, set(), set()
    room, scan_room = MAX_CHARS, MAX_SCAN_BYTES
    for mtime, kind, path, size in cands:
        if kind == "memo":
            sig = f"{int(mtime)}:{size}"
            if memos.get(path) == sig or (path not in memos and mtime < horizon):
                continue
            if room < 200:
                token["backlog"] = True                  # 이번엔 자리가 없음. 다음에
                continue
            try:
                with open(path, "rb") as f:
                    raw = f.read(MEMO_CUT * 4 + 1)
                t = raw[:MEMO_CUT * 4].decode("utf-8", "replace")
                if len(raw) > MEMO_CUT * 4:
                    t = _whole_words(t)                  # 파일이 더 김 → 끝에 걸린 낱말(반쪽 키일 수 있음)은 버림
                t = mask_secrets(t).strip()[:min(MEMO_CUT, room - 1)]
            except OSError:
                continue
            token["memos"][path] = sig
            if t and t not in taken:
                taken.add(t)
                pieces.append(t)
                room -= len(t) + 1
                files += 1
                sources.add("Claude Code 메모리")
            continue
        off = known.get(path)
        if off is None:
            if mtime < horizon:
                continue                                 # 처음 보는 오래된 파일은 읽지 않음
            off = 0
        elif not isinstance(off, int) or off > size:
            off = 0                                      # 파일이 새로 쓰여 짧아짐 → 처음부터
        if off >= size:
            continue
        if room <= 0 or scan_room <= 0:
            token["backlog"] = True                      # 이번엔 여기까지. 남은 건 다음에
            continue
        try:
            lines, new_off, scanned, done = _read_new(path, off, _claude_line if kind == "claude" else _codex_line,
                                                      room, scan_room, taken, mtime)
        except OSError:
            continue
        scan_room -= scanned
        if new_off != off:
            token["files"][path] = new_off
        if lines:
            pieces += lines
            room -= sum(len(t) + 1 for t in lines)
            files += 1
            sources.add("Claude Code" if kind == "claude" else "Codex")
        if not done:
            token["backlog"] = True
            if scan_room > 0:
                room = 0                                 # 글자 한도가 차서 멈춘 것 → 다른 파일도 다음에
    text = "\n".join(pieces)
    _backlog = bool(text) or token["backlog"]            # 방금 꺼낸 것도 저장 전까지는 '남은 것'
    return text, files, sorted(sources), token


def mark_done(token):
    """collect() 가 준 token 의 읽은 위치를 저장 (기억 저장까지 끝난 뒤에 부를 것)"""
    global _backlog
    if not isinstance(token, dict):
        return
    with _lock:
        if token.get("gen") != _gen:
            return                                       # 그 사이에 '모두 지우기'를 함
        st = _state()
        st["files"].update(token.get("files") or {})
        st["memos"].update(token.get("memos") or {})
        listed = token.get("listed")
        if listed is not None:                           # 지워진 기록 파일의 항목은 치움 (상태 파일이 끝없이 커지지 않게)
            keep = set(listed)
            roots = tuple(str(d) for d in (USER_CLAUDE_DIR, USER_CODEX_DIR) if d.exists())     # 폴더째 안 보이면 그대로 둠
            for part in ("files", "memos"):
                st[part] = {k: v for k, v in st[part].items() if k in keep or not k.startswith(roots)}
        st["backlog"] = bool(token.get("backlog"))
        st["last"] = time.time()
        _save(st)
        _backlog = st["backlog"]
