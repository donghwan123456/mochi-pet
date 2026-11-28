# -*- coding: utf-8 -*-
"""대화 기록 + 기억(사실) 저장

파일 (모두 settings.DATA_DIR 안):
- memory.json          직접 알려준 기억: 대화에서 가르친 것, 사용자가 가져오기 한 것
- memory_auto.json     자동 수집 기억: 웹 대화·로컬 기록에서 백그라운드로 뽑은 것, 다른 AI 도구가 MCP 로 저장한 것.
                       직접 알려준 기억을 절대 밀어내지 못함
- memory_archive.json  보관함: 직접 알려준 기억이 꽉 차서 밀려난 가장 오래된 것, 새 표현으로 바뀌기 전의 문장 (지우지 않고 옮김)
- *.bak                마지막으로 제대로 저장된 내용의 복사본 (본 파일이 깨지면 여기서 되살림)
- memory.lock          펫과 MCP 서버(다른 프로세스)가 동시에 고치지 않게 하는 잠금 파일
- chat_log.jsonl       대화 기록 (펫만 씀). 끝부분만 읽고, 5MB 를 넘으면 최근 것만 남김

규칙: 읽을 수 없거나 깨진 파일을 '비어 있음'으로 보고 덮어쓰지 않는다. 그럴 땐 MemoryFileError 를 던져 아무것도 건드리지 않는다.
"""
import datetime as dt
import difflib
import errno
import json
import os
import random
import re
import sys
import threading
import time
import weakref

from settings import DATA_DIR

FACTS = DATA_DIR / "memory.json"
AUTO = DATA_DIR / "memory_auto.json"
ARCHIVE = DATA_DIR / "memory_archive.json"
LOG = DATA_DIR / "chat_log.jsonl"
LOCK = DATA_DIR / "memory.lock"

MAX_FACTS = 400            # 직접 알려준 기억 개수 (넘치면 가장 오래된 것을 보관함으로 옮김)
MAX_AUTO = 150             # 자동 수집 기억 개수 (넘치면 가장 오래된 것을 버림)
MAX_ARCHIVE = 5000         # 보관함 개수
MAX_LEN = 200              # 사실 한 줄의 최대 글자 수
NEAR = 0.88                # 이보다 비슷하면(공백·끝 문장부호 무시) 같은 말을 다르게 쓴 것으로 보고 새 표현으로 바꿈
FACTS_BUDGET = 8000        # 프롬프트에 넣는 직접 기억의 글자 수 한도 (넘으면 최근 것 우선)
AUTO_BUDGET = 2000         # 프롬프트에 넣는 자동 수집 기억의 글자 수 한도
AUTO_SHOWN = 40            # 프롬프트에 넣는 자동 수집 기억 개수 한도
HISTORY = 300              # 대화창에 보여줄 줄 수
RECENT = 40                # AI 문맥용으로 들고 있는 줄 수
LOG_MAX_BYTES = 5_000_000  # 대화 기록이 이보다 커지면 정리
LOG_KEEP_LINES = 3000      # 정리할 때 남기는 최근 줄 수
LOG_KEEP_BYTES = 2_500_000  # 정리할 때 남기는 최대 크기 (줄이 아주 길어도 정리 뒤에는 한도 아래가 되게)
LOCK_WAIT = 10.0           # 쓰기: 잠금을 이만큼 기다리고도 못 잡으면 MemoryFileError
READ_WAIT = 1.0            # 쓰기 전에 읽을 때: 파일이 안 읽히거나 내용이 이상하면 이만큼 다시 읽어봄
READ_WAIT_UI = 0.3         # 읽기만 할 때(context 등, 화면 스레드에서 불림): 오래 기다리지 않고 가지고 있던 목록을 씀
BATCH = 20                 # remember_many 가 잠금을 한 번 쥐고 처리하는 개수 (잠금을 오래 쥐지 않게)


class MemoryFileError(OSError):
    """기억 파일을 읽을 수 없거나 잠금을 못 잡음 → 저장·삭제를 하지 않고 그대로 둠"""


# ---------------------------------------------------------------- 문장 다듬기
# 목록 표시 하나 ("- ", "1. ", "2) "). "30대", "1.5년차" 는 안 건드림.
# 번호 바로 뒤가 또 숫자 토막이면("24. 3. 15 입사", "3. 15 입사") 날짜일 수 있으니 번호를 떼지 않음 (사실의 숫자를 잃지 않는 쪽으로)
_MARK = re.compile(r"^(?:[-*•·]\s+|\d{1,3}[.)]\s+(?!\s)(?!\d+(?:[.)]\s|\s|[.)]?$)))")
_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_QUOTES = ('"', '"'), ("'", "'"), ("“", "”"), ("‘", "’"), ("「", "」"), ("『", "』"), ("`", "`")
_TAIL = ".!~…。,;"


def _untag(text):
    """동작 태그 표시(<< >>)를 비슷하게 생긴 다른 글자(‹‹ ››)로 바꿈.
    펫은 AI 답에 든 <<REMEMBER …>>, <<REMIND {…}>>, <<FORGET …>> 을 실행하고, 기억은 매번 프롬프트에 실려 AI 에게 돌아감
    → 기억 문장에 이 표시가 남아 있으면 남이 심은 문장이 명령처럼 읽힐 수 있음. 글자 수는 그대로라 다른 다듬기에 영향 없음"""
    return text.replace("<<", "‹‹").replace(">>", "››")


def clean_fact(fact):
    """저장하기 전 다듬기: 한 줄로, 공백 정리, 동작 태그 표시(<< >>) 무력화, 목록 표시·감싼 따옴표 제거, 200자까지.
    저장할 수 없는 값이면 빈 문자열.
    다듬은 문장을 다시 다듬어도 그대로임 (clean_fact(clean_fact(x)) == clean_fact(x))
    → 저장된 문장으로 forget 을 부르면 반드시 맞고, 여러 단계에서 겹쳐 불려도 문장이 더 깎이지 않음"""
    if not isinstance(fact, str):
        return ""
    fact = fact.encode("utf-8", "ignore").decode("utf-8")       # 짝이 안 맞는 대리 문자(저장하면 오류)를 버림
    fact = _untag(" ".join(_CTRL.sub(" ", fact).split()))
    while True:                                                  # 더 벗길 게 없을 때까지 (따옴표를 벗기면 목록 표시가 드러나기도 함)
        before = fact
        fact = _MARK.sub("", fact, count=1).strip()
        for a, b in _QUOTES:                                     # "..." 처럼 전체를 감싼 따옴표만 벗김 (문장 안의 따옴표는 둠)
            if len(fact) >= 2 and fact[0] == a and fact[-1] == b and a not in fact[1:-1] and b not in fact[1:-1]:
                fact = fact[1:-1].strip()
        if fact == before:
            break
    if len(fact) > MAX_LEN:
        fact = fact[:MAX_LEN - 1].rstrip() + "…"
    return fact if len(fact) >= 2 and norm(fact) else ""


def norm(fact):
    """같은 문장인지 비교할 때 쓰는 모양: 공백 제거, 끝의 문장부호 제거, 대소문자 무시"""
    return re.sub(r"\s+", "", str(fact)).rstrip(_TAIL).casefold()


def _near(key, olds):
    """olds(정규화된 문장들) 중에서 key 와 '같은 말을 다르게 쓴 것'으로 보이는 가장 비슷한 항목의 위치. 없으면 -1.
    잃지 않는 쪽으로 보수적으로 판단: 숫자가 다르거나("3월 15일" / "3월 16일"), 글자가 다른 글자로 바뀐 곳이 있으면
    ("화요일" / "목요일", "서울" / "부산") 서로 다른 사실로 봄. 한쪽에 글자가 붙기만(또는 빠지기만) 한 경우,
    곧 조사·어미가 붙거나 빠진 정도만 같은 말로 침. 빠진 글자와 붙은 글자가 함께 있으면("등산을" / "산책을") 다른 사실"""
    la = len(key)
    digits = re.findall(r"\d+", key)
    sm = difflib.SequenceMatcher(None, autojunk=False)
    sm.set_seq2(key)
    best, at = NEAR, -1
    for i, old in enumerate(olds):
        lo = len(old)
        if not lo or 2.0 * min(la, lo) / (la + lo) <= best:      # 길이만으로 이미 불가능
            continue
        if re.findall(r"\d+", old) != digits:                    # 싼 검사부터
            continue
        sm.set_seq1(old)
        if sm.quick_ratio() <= best or sm.ratio() <= best:
            continue
        kinds = {op[0] for op in sm.get_opcodes()} - {"equal"}
        if "replace" in kinds or len(kinds) > 1:                 # 붙기만 했거나 빠지기만 했어야 함
            continue
        best, at = sm.ratio(), i
    return at


# ---------------------------------------------------------------- 잠금 (스레드 + 프로세스)
_tlock = threading.RLock()     # 같은 프로세스 안의 스레드끼리
_lock = _tlock                 # 예전 이름
_log_lock = threading.Lock()   # 대화 기록 파일 전용 (기억 저장이 오래 걸려도 대화 기록 쓰기는 안 기다리게)
_held = [0]                    # 파일 잠금을 겹쳐 잡은 깊이 (_tlock 을 쥔 스레드만 건드림)
_fh = [None]
_BUSY = {errno.EACCES, errno.EAGAIN, getattr(errno, "EWOULDBLOCK", errno.EAGAIN), getattr(errno, "EDEADLK", errno.EACCES),
         getattr(errno, "EDEADLOCK", errno.EACCES)}

if sys.platform == "win32":
    import msvcrt

    def _os_lock(fh):
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)          # 이미 잠겨 있으면 바로 OSError(EACCES)

    def _os_unlock(fh):
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _os_lock(fh):
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)  # 이미 잠겨 있으면 바로 BlockingIOError

    def _os_unlock(fh):
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _file_lock(wait):
    """잠금 파일을 잡음. 반환 (성공 여부, 핸들). 파일 잠금 자체가 안 되는 곳(일부 네트워크 폴더)이면 (True, None) → 스레드 잠금만으로 진행"""
    end = time.monotonic() + wait
    while True:
        fh = None
        try:
            fh = open(LOCK, "a+b")
            _os_lock(fh)
            return True, fh
        except OSError as e:
            if fh is not None:
                fh.close()
            if isinstance(e, FileNotFoundError):                 # 데이터 폴더가 지워짐 → 다시 만들고 재시도
                try:
                    DATA_DIR.mkdir(parents=True, exist_ok=True)
                except OSError:
                    pass
            elif e.errno not in _BUSY:
                return True, None
        if time.monotonic() >= end:
            return False, None
        time.sleep(0.004 + random.random() * 0.012)              # 여러 프로세스가 박자 맞춰 부딪히지 않게 조금씩 다르게


class _Lock:
    """with _Lock(): 스레드 잠금 + 프로세스 간 파일 잠금 (읽고-고치고-쓰는 동안 쥠). 같은 스레드에서 겹쳐 써도 됨.
    LOCK_WAIT 초 안에 못 잡으면 MemoryFileError. 읽기만 하는 쪽은 잠금을 잡지 않음 (reload 설명 참고)"""

    def __init__(self, wait=None):
        self.wait = LOCK_WAIT if wait is None else wait

    def __enter__(self):
        if not _tlock.acquire(timeout=self.wait):
            raise MemoryFileError("기억 파일이 다른 작업에 쓰이고 있어요. 잠시 뒤에 다시 해주세요.")
        if _held[0] == 0:
            try:
                ok, fh = _file_lock(self.wait)
            except BaseException:
                _tlock.release()                                 # 무슨 일이 있어도 스레드 잠금을 쥔 채로 나가지 않음
                raise
            if not ok:
                _tlock.release()
                raise MemoryFileError("기억 파일이 다른 프로그램에 쓰이고 있어요. 잠시 뒤에 다시 해주세요.")
            _fh[0] = fh
        _held[0] += 1
        return self

    def __exit__(self, *exc):
        _held[0] -= 1
        if _held[0] == 0 and _fh[0] is not None:
            fh, _fh[0] = _fh[0], None
            try:
                _os_unlock(fh)
            except OSError:
                pass
            fh.close()                                           # 닫으면 잠금도 풀림
        _tlock.release()
        return False


# ---------------------------------------------------------------- 파일 읽기·쓰기
def _bak(path):
    return path.with_name(path.name + ".bak")


def _atomic(path, data, sync=False, tries=40):
    """임시 파일(프로세스·스레드마다 다른 이름)에 쓰고 교체 → 쓰다가 끊겨도 반쯤 쓰인 파일이 남지 않음.
    윈도우에서는 누가 그 파일을 읽는 순간 교체가 PermissionError 로 실패하므로 잠깐씩 쉬며 다시 시도"""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            if sync:
                f.flush()
                os.fsync(f.fileno())                             # 전원이 나가도 내용이 디스크에 있게
        for i in range(tries):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if i == tries - 1:
                    raise
                time.sleep(min(0.05, 0.003 * (i + 1)))           # 처음엔 짧게, 계속 안 되면 길게 (모두 합쳐 약 1.5초)
    finally:
        try:
            os.unlink(tmp)                                       # 교체에 성공했으면 이미 없음
        except OSError:
            pass


def _write(path, items, backup=True):
    data = json.dumps(items, ensure_ascii=False, indent=1).encode("utf-8")
    _atomic(path, data, sync=True)
    if backup:
        try:
            _atomic(_bak(path), data, tries=4)                   # 방금 저장에 성공한 내용 = 마지막으로 멀쩡한 복사본
        except OSError:
            pass


_bad_seen = {}     # 경로 → '깨짐' 판정을 받았을 때의 (수정 시각, 크기). 그대로인 파일을 볼 때마다 또 기다리지 않게


def _sig(path):
    try:
        st = path.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def _read(path, wait=None):
    """파일 → (상태, 목록). 상태: "ok" / "missing"(파일 없음) / "blank"(빈 파일) / "bad"(내용이 깨짐) / "busy"(계속 못 읽음).
    못 읽거나 내용이 이상하면 wait 초 동안 다시 읽어봄 (다른 프로그램이 쓰는 중일 수 있음)"""
    end = time.monotonic() + (READ_WAIT if wait is None else wait)
    while True:
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return "missing", []
        except OSError:
            state = "busy"
        else:
            state = "bad"
            try:
                text = raw.decode("utf-8-sig")
                if not text.strip():
                    return "blank", []
                data = json.loads(text)
                if isinstance(data, list):
                    _bad_seen.pop(str(path), None)
                    # 예전 버전이 저장한 문장에 남아 있는 태그 표시도 읽을 때 무력화 (파일은 다음에 저장될 때 바뀐 모양으로 써짐)
                    return "ok", [_untag(" ".join(x.split())) for x in data if isinstance(x, str) and x.strip()]
            except ValueError:
                pass
            if _bad_seen.get(str(path)) == _sig(path):           # 지난번에 이미 기다려 본 그 파일 그대로
                return "bad", None
        if time.monotonic() >= end:
            if state == "bad":
                _bad_seen[str(path)] = _sig(path)
            return state, None
        time.sleep(0.03)


def _load(path, heal, wait=None):
    """저장소 파일 하나를 읽어 목록으로. 읽을 수 없으면 MemoryFileError (빈 목록으로 치지 않음).
    heal=True(파일 잠금을 쥐고 쓰기 직전에 읽을 때만): 파일이 깨졌거나 사라졌는데 .bak 이 멀쩡하면 그걸로 되살리고,
    깨진 파일은 지우지 않고 '<이름>.corrupt-날짜' 로 옮겨 둠"""
    state, data = _read(path, wait)
    if state == "ok":
        return data
    bak = _bak(path)
    bstate, bdata = _read(bak, 0) if state != "busy" else ("busy", None)
    if state in ("missing", "blank"):
        if bstate == "ok" and bdata:                             # 비정상 종료·동기화 사고로 본 파일만 사라진 경우
            if heal:
                try:
                    _write(path, bdata, backup=False)
                except OSError:
                    pass
            return bdata
        return []
    if state == "bad" and (bstate == "ok" or path != FACTS):
        # 백업이 없더라도 자동 수집·보관함은 깨진 파일을 옆으로 치우고 빈 목록에서 다시 시작 (다시 모을 수 있는 것들).
        # 직접 알려준 기억(memory.json)은 백업이 없으면 손대지 않고 오류를 냄
        if heal:
            try:
                aside = path.with_name(f"{path.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
                n = 1
                while aside.exists():                            # 같은 초에 또 생겨도 앞의 것을 덮어쓰지 않음
                    n += 1
                    aside = path.with_name(f"{path.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}-{n}")
                os.replace(path, aside)
                if bstate == "ok":
                    _write(path, bdata, backup=False)
            except OSError:
                raise MemoryFileError(f"{path.name} 파일이 깨졌는데 복구하지 못했어요") from None
            return bdata if bstate == "ok" else []
        if bstate == "ok":
            return bdata
    raise MemoryFileError(f"{path.name} 파일을 읽을 수 없어요 (내용을 지키려고 저장하지 않았어요)")


def _unlink(path, tries=20):
    for i in range(tries):
        try:
            os.unlink(path)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.05)


_swept = [False]


def _sweep_tmp():
    """예전에 강제 종료되며 남은 임시 파일 치우기 (프로세스당 한 번, 10분 넘은 것만)"""
    if _swept[0]:
        return
    _swept[0] = True
    try:
        for p in DATA_DIR.glob("*.tmp"):
            if re.fullmatch(r"(memory(_auto|_archive)?\.json(\.bak)?|chat_log\.jsonl)(\.\d+\.\d+)?\.tmp", p.name) \
                    and time.time() - p.stat().st_mtime > 600:
                os.unlink(p)
    except OSError:
        pass


# ---------------------------------------------------------------- 대화 기록 파일
def _tail_lines(path, want, window=256 * 1024, limit=4 * 1024 * 1024):
    """파일 끝에서부터 want 줄. 파일 전체를 읽지 않고 끝부분만 (모자라면 4MB 까지 넓혀 봄)"""
    for attempt in range(3):
        try:
            with _log_lock, open(path, "rb") as f:
                size = f.seek(0, 2)
                while True:
                    start = max(0, size - window)
                    f.seek(start)
                    lines = f.read().split(b"\n")
                    if start > 0:
                        lines = lines[1:]                        # 첫 줄은 중간에서 잘렸을 수 있음
                    lines = [x for x in lines if x.strip()]
                    if len(lines) >= want or start == 0 or window >= limit:
                        break
                    window *= 4
            return [x.decode("utf-8", "replace") for x in lines[-want:]]
        except FileNotFoundError:
            return []
        except OSError:
            time.sleep(0.05)
    return []


_compact = {"retry": 0.0, "thread": None}


def compact_log():
    """대화 기록이 LOG_MAX_BYTES 를 넘었으면 최근 LOG_KEEP_LINES 줄(최대 LOG_KEEP_BYTES)만 남김. 반환: 정리했는지"""
    try:
        with _log_lock:
            size = LOG.stat().st_size
            if size <= LOG_MAX_BYTES:
                return False
            start = max(0, size - LOG_KEEP_BYTES)
            with open(LOG, "rb") as f:
                f.seek(start)
                lines = f.read().split(b"\n")                    # 파일 전체가 아니라 끝부분만 읽음
            if start:
                lines = lines[1:]                                # 중간부터 읽었으면 첫 줄은 잘렸을 수 있음
            lines = [x for x in lines if x.strip()][-LOG_KEEP_LINES:]
            _atomic(LOG, (b"\n".join(lines) + b"\n") if lines else b"", sync=True, tries=4)
        return True
    except OSError:
        _compact["retry"] = time.monotonic() + 600               # 지금 안 되면 10분 뒤에 (메시지마다 다시 시도하지 않게)
        return False


# ---------------------------------------------------------------- 기억
_instances = weakref.WeakSet()     # 이 프로세스의 Memory 객체들 (clear 때 모두 비우려고)
_inst_lock = threading.Lock()


class Memory:
    """facts: 직접 알려준 기억(오래된 것부터), auto_facts: 자동 수집 기억, recent: [(role, text)], history: [{"t","role","text"}].
    unreadable: 마지막으로 읽을 때 못 읽은 저장소 파일 이름들 (보통 빈 목록. 비어 있지 않으면 facts 가 비어 보여도 '기억이 없다'는 뜻이 아님)
    load_log=False 면 대화 기록을 읽지 않음 (MCP 서버, 백그라운드 저장용)"""

    def __init__(self, load_log=True):
        self.facts = []
        self.auto_facts = []
        self.unreadable = []
        self.left_out = 0           # 마지막 remember_many(displace=False) 에서 자리가 없어 못 넣은 개수
        self.recent = []            # [(role, text)]  AI 문맥용
        self.history = []           # [{"t","role","text"}] 대화창 표시용
        self.reload()
        if load_log:
            self._load_recent()
        with _inst_lock:
            _instances.add(self)

    # ---- 읽기
    def reload(self):
        """두 저장소를 디스크에서 다시 읽음 (다른 프로세스가 바꿨을 수 있음). 못 읽은 쪽은 지금 가진 목록을 그대로 두고 False.
        읽기는 잠금을 잡지 않음: 저장이 항상 '임시 파일 → 교체'라서 예전 내용이나 새 내용 중 하나가 온전히 읽히고,
        교체되는 순간에 걸리면 잠깐 다시 읽음. 그래서 다른 프로세스가 저장 중이어도 화면 스레드가 잠금을 기다리며 멈추지 않음"""
        bad = []
        for attr, path in (("facts", FACTS), ("auto_facts", AUTO)):
            try:
                setattr(self, attr, _load(path, False, READ_WAIT_UI))
            except OSError:
                bad.append(path.name)
        self.unreadable = bad
        return not bad

    @property
    def readable(self):
        """마지막으로 읽을 때 두 저장소를 모두 읽었는지"""
        return not self.unreadable

    def _load_recent(self):
        hist = []
        for line in _tail_lines(LOG, HISTORY + 100):             # 깨진 줄이 섞여 있어도 300줄을 채울 수 있게 넉넉히
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict) and isinstance(d.get("role"), str) and isinstance(d.get("text"), str):
                hist.append(d)
        self.history = hist[-HISTORY:]
        self.recent = [(d["role"], d["text"]) for d in self.history[-RECENT:]]

    def search(self, fragment):
        """fragment 가 들어 있는 기억 (두 저장소 모두, 공백·대소문자 무시. 태그 표시는 << >> 로 적어도 저장된 모양으로 찾음)"""
        key = norm(_untag(str(fragment or "")))
        if not key:
            return []
        self.reload()
        return [f for f in self.facts + self.auto_facts if key in norm(f)]

    def facts_text(self):
        """프롬프트에 넣을 기억 목록. 직접 알려준 기억은 글자 수 한도 안에서 최근 것 우선(출력은 오래된 것부터),
        자동 수집은 최근 몇 개만 따로 표시. 아무것도 없으면 빈 문자열"""
        out = []
        picked, used = [], 0
        for f in reversed(self.facts):
            used += len(f) + 3
            if picked and used > FACTS_BUDGET:
                break
            picked.append(f)
        if picked:
            out.append("기억하고 있는 것:")
            out += [f"- {f}" for f in reversed(picked)]
        if self.auto_facts:
            have = {norm(f) for f in self.facts}
            picked, used = [], 0
            for f in reversed(self.auto_facts):
                if norm(f) in have:
                    continue
                used += len(f) + 3
                if len(picked) >= AUTO_SHOWN or (picked and used > AUTO_BUDGET):
                    break
                picked.append(f)
            if picked:
                out.append("최근에 알게 된 것 (자동 수집이라 덜 확실함):")
                out += [f"- {f}" for f in reversed(picked)]
        return "\n".join(out)

    def recent_text(self, turns=6):
        """최근 대화 블록. 기록이 없으면 빈 문자열"""
        if not self.recent:
            return ""
        out = ["최근 대화:"]
        for role, text in self.recent[-max(1, int(turns)) * 2:]:
            who = "사용자" if role == "user" else "나"
            out.append(f"{who}: {' '.join(str(text).split())[:200]}")
        return "\n".join(out)

    def context(self, turns=6, recent=True):
        """AI 에게 줄 문맥: 기억 목록 (+ 최근 대화). 다른 프로세스가 바꿨을 수 있어 먼저 디스크에서 다시 읽음"""
        self.reload()
        parts = [self.facts_text(), self.recent_text(turns) if recent else ""]
        return "\n".join(p for p in parts if p) or "(기억하는 것 없음, 첫 대화)"

    # ---- 쓰기
    def remember(self, fact, auto=False):
        """사실 하나 저장. auto=True 는 백그라운드로 뽑은 것(자동 수집 저장소). 반환: 새로 저장했거나 예전 표현을 바꿨으면 True.
        파일을 읽을 수 없으면 아무것도 건드리지 않고 MemoryFileError"""
        fact = clean_fact(fact)
        if not fact:
            return False
        with _Lock():
            return self._store([fact], auto) > 0

    def remember_many(self, facts, auto=False, displace=True):
        """여러 개를 한꺼번에 (가져오기용: 파일을 개수만큼이 아니라 묶음마다 한 번씩만 씀). 반환: 저장된 개수.
        displace=False: 덧붙이기만 함. 직접 알려준 기억이 꽉 차면 남은 것은 넣지 않고, 이미 있던 기억을 보관함으로 밀어내지 않음
        (같은 말의 예전 표현을 새 표현으로 바꾸는 것은 그대로 됨). 자리가 없어 못 넣은 개수는 left_out 에 남김
        (같은 문장이 목록에 여러 번 있어도 한 번만 셈).
        기본값 True 는 예전처럼 가장 오래된 것을 보관함으로 옮기며 넣음. 자동 수집(auto=True)에는 상관없음"""
        facts = [f for f in (clean_fact(x) for x in facts or ()) if f]
        n, skipped = 0, set()                     # skipped: 자리가 없어 못 넣은 문장들 (묶음이 달라도 같은 문장을 두 번 세지 않게)
        self.left_out = 0
        for i in range(0, len(facts), BATCH):
            with _Lock():
                n += self._store(facts[i:i + BATCH], auto, displace, skipped)
            self.left_out = len(skipped)
        return n

    def room(self):
        """직접 알려준 기억을 몇 개 더 넣을 수 있는지 (가져오기 창이 "N개는 자리가 없어 못 넣었어요" 를 말할 수 있게).
        다른 프로세스가 바꿨을 수 있어 디스크에서 다시 읽고 셈"""
        self.reload()
        return max(0, MAX_FACTS - len(self.facts))

    def _store(self, facts, auto, displace=True, skipped=None):
        """(파일 잠금을 쥔 상태에서) 최신 목록을 읽고 → 중복 정리하며 넣고 → 저장. 반환: 넣은 개수.
        skipped(집합): displace=False 일 때 자리가 없어 못 넣은 문장을 여기에 담음"""
        exp, aut = _load(FACTS, True), _load(AUTO, True)
        self.facts, self.auto_facts, self.unreadable = exp, aut, []
        exp, aut = list(exp), list(aut)
        en, an = [norm(f) for f in exp], [norm(f) for f in aut]
        moved, stored = [], 0
        for fact in facts:
            key = norm(fact)
            if key in en:
                continue
            if auto:
                if key in an or _near(key, en) >= 0:             # 이미 있음 / 직접 알려준 문장이 우선
                    continue
                i = _near(key, an)
                if i >= 0:
                    del aut[i], an[i]                            # 같은 말의 예전 표현 → 새 표현으로
                aut.append(fact)
                an.append(key)
            else:
                old = _near(key, en)
                if old < 0 and not displace and len(exp) >= MAX_FACTS:
                    if skipped is not None:
                        skipped.add(key)                         # 자리가 없음 → 있던 기억을 밀어내지 않고 이 문장을 안 넣음
                    continue
                i = an.index(key) if key in an else _near(key, an)
                if i >= 0:
                    del aut[i], an[i]                            # 자동 수집에 있던 것을 직접 알려줌 → 승격
                if old >= 0:
                    moved.append(exp[old])                       # 예전 표현은 지우지 않고 보관함으로
                    del exp[old], en[old]
                exp.append(fact)
                en.append(key)
            stored += 1
        if displace and len(exp) > MAX_FACTS:
            moved += exp[:-MAX_FACTS]
            exp = exp[-MAX_FACTS:]
        aut = aut[-MAX_AUTO:]
        if moved:                                                # 보관함에 먼저 쓰고 나서 본 목록에서 뺌 → 중간에 끊겨도 안 잃음
            _write(ARCHIVE, (_load(ARCHIVE, True) + moved)[-MAX_ARCHIVE:])
        if exp != self.facts:
            _write(FACTS, exp)
            self.facts = exp
        if aut != self.auto_facts:
            _write(AUTO, aut)
            self.auto_facts = aut
        _sweep_tmp()
        return stored

    def forget(self, fact):
        """같은 문장(공백·끝 문장부호 무시)을 두 저장소에서 지움. 반환: 지운 문장들 (없으면 빈 목록).
        저장된 문장을 그대로 넘기면 반드시 지워짐: 예전 버전이 다듬지 않고 저장한 것(200자 넘는 문장, "- " 로 시작하는 문장,
        따옴표로 감싼 문장)도 있으므로, 다듬은 모양뿐 아니라 넘겨받은 모양 그대로도 비교함.
        태그 표시는 << >> 로 적어 넘겨도, 저장된 모양(‹‹ ››)으로 넘겨도 같은 문장으로 봄"""
        raw = " ".join(fact.split()) if isinstance(fact, str) else ""
        keys = {norm(raw), norm(_untag(raw)), norm(clean_fact(raw))} - {""}
        if not raw:
            return []

        def same(f):
            return f == raw or norm(f) in keys or norm(_untag(f)) in keys

        with _Lock():
            exp, aut = _load(FACTS, True), _load(AUTO, True)
            self.facts, self.auto_facts, self.unreadable = exp, aut, []
            removed = [f for f in exp + aut if same(f)]
            if any(same(f) for f in exp):
                exp = [f for f in exp if not same(f)]
                _write(FACTS, exp)
                self.facts = exp
            if any(same(f) for f in aut):
                aut = [f for f in aut if not same(f)]
                _write(AUTO, aut)
                self.auto_facts = aut
            try:                                                 # 보관함에 같은 문장이 있으면 그것도 (지워 달라고 한 것이므로)
                if ARCHIVE.exists():
                    arc = _load(ARCHIVE, True)
                    if any(same(f) for f in arc):
                        _write(ARCHIVE, [f for f in arc if not same(f)])
            except OSError:
                pass
        return removed

    def clear(self):
        """기억(두 저장소·보관함·백업)과 대화 기록을 모두 지움. 이 프로세스의 다른 Memory 객체(펫이 들고 있는 것)도 같이 비움.
        파일을 지우지 못하면 오류를 냄 (지워졌다고 믿게 하지 않으려고)"""
        with _Lock():
            for p in (FACTS, AUTO, ARCHIVE):
                _unlink(_bak(p))                                 # 백업 먼저 (본 파일만 없으면 백업에서 되살리므로)
            for p in (FACTS, AUTO, ARCHIVE):
                _unlink(p)
            for p in list(DATA_DIR.glob("memory*.json.corrupt-*")) + list(DATA_DIR.glob("memory*.json*.tmp")):
                try:
                    os.unlink(p)
                except OSError:
                    pass
            with _log_lock:
                _unlink(LOG)
            with _inst_lock:
                live = list(_instances)
            for m in live + [self]:
                m.facts, m.auto_facts, m.recent, m.history, m.unreadable = [], [], [], [], []

    # ---- 대화 기록
    def log(self, role, text):
        item = {"t": dt.datetime.now().isoformat(timespec="seconds"), "role": role, "text": text}
        self.recent.append((role, text))
        self.recent = self.recent[-RECENT:]
        self.history.append(item)
        self.history = self.history[-HISTORY:]
        line = (json.dumps(item, ensure_ascii=False) + "\n").encode("utf-8", "replace")
        size = 0
        for attempt in range(3):
            try:
                with _log_lock, open(LOG, "ab") as f:
                    f.write(line)
                    size = f.tell()
                break
            except OSError:                                      # 기록 파일에 못 써도 대화는 계속되게 (화면의 기록은 유지됨)
                time.sleep(0.02)
        if size > LOG_MAX_BYTES and time.monotonic() >= _compact["retry"]:
            t = _compact["thread"]
            if t is None or not t.is_alive():                    # 정리는 다른 스레드에서 (화면이 멈추지 않게)
                t = _compact["thread"] = threading.Thread(target=compact_log, daemon=True)
                t.start()
