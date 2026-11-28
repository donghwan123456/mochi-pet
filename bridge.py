# -*- coding: utf-8 -*-
"""웹 대화 수신함: 웹 동기화(websync)가 읽어온 대화를 받아 파일(web_inbox.jsonl)에 쌓고, 기억 추출이 차례로 꺼내 감

- Bridge.ingest(data): 프로세스 안에서 직접 부르는 입구 (웹 동기화가 사용). 중복은 걸러내고 새 메시지만 수신함 파일에 덧붙임
- inbox_next / inbox_commit: 수신함을 '끊겨도 이어지는 줄'로 씀. 읽은 위치(바이트)를 작은 상태 파일에 저장하고,
  기억 저장까지 끝난 뒤에만 위치를 옮김 → 펫을 꺼도, AI 호출이 실패해도 읽어온 대화가 사라지지 않음
- Bridge.start(): 개발용 브라우저 확장을 위한 로컬 HTTP 창구. 기본은 꺼져 있고 설정(bridge.http)을 켰을 때만 엶
  · 127.0.0.1 에서만 듣고, 웹페이지가 보낸 요청(Origin 이 chrome-extension:// 이 아닌 것)은 전부 거절
  · POST /ingest  {"source": "chatgpt", "title": "...", "messages": [{"role": "user"|"assistant", "text": "..."}]}
  · GET  /ping    → {"ok": true, "name": "모찌"}
- mask_secrets(text): AI 로 넘기는 글에서 비밀번호·API 키·토큰을 "[가림]"으로 바꿈 (local_import 도 이걸 씀).
  수신함 파일에는 원문 그대로 두고, 꺼내 줄 때(inbox_next) 가림
"""
import hashlib
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from settings import DATA_DIR

PORT = 47321
INBOX = DATA_DIR / "web_inbox.jsonl"          # 읽어온 대화 (한 줄에 메시지 하나)
SEEN = DATA_DIR / "web_seen.json"             # 이미 받은 메시지의 지문 목록 (받은 순서대로)
STATE = DATA_DIR / "web_inbox_state.json"     # 수신함을 어디까지 기억으로 정리했는지

MAX_MESSAGES = 500            # 한 번에 받는 메시지 수
MAX_TEXT = 2000               # 메시지 하나의 글자 수
MAX_BODY = 2_000_000          # HTTP 본문 크기 (2 MB)
MAX_SEEN, KEEP_SEEN = 12000, 9000                          # 지문 목록: 넘치면 오래된 것부터 버림
MAX_INBOX, KEEP_INBOX = 4 * 2 ** 20, 2 * 2 ** 20           # 수신함 파일: AI 가 오래 연결 안 돼 넘치면 오래된 줄부터 버림
USER_CUT, AI_CUT, OTHER_CUT = 600, 150, 300                # 기억 추출용 텍스트에서 메시지 하나를 자르는 길이
NAMES = {"chatgpt": "ChatGPT", "claude": "Claude"}

_lock = threading.RLock()     # 지문 목록 · 수신함 파일 · 상태 파일을 함께 보호 (동기화 스레드, HTTP 스레드, 기억 추출 스레드)
_seen = None                  # {지문: 1} — dict 라서 넣은 순서가 유지됨. 처음 쓸 때 파일에서 읽음
_epoch = 0                    # reset_store() 가 올림 → 그 전에 받아 둔 token 은 무효


# ---------------------------------------------------------------- 비밀값 가리기 (AI 로 보내기 전)
MASK = "[가림]"
# 1) 모양만 봐도 비밀값인 것: 서비스별 API 키·토큰, 로그인 증표(JWT)
_SHAPES = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"sk-(?=[A-Za-z0-9_-]{0,60}\d)[A-Za-z0-9_-]{16,}|sk-[A-Za-z0-9]{32,}"    # OpenAI / Anthropic (sk-ant-, sk-proj- 포함)
    r"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"               # GitHub
    r"|glpat-[A-Za-z0-9_-]{20,}|hf_[A-Za-z0-9]{30,}|npm_[A-Za-z0-9]{30,}"     # GitLab / Hugging Face / npm
    r"|[sr]k_(?:live|test)_[A-Za-z0-9]{16,}|whsec_[A-Za-z0-9]{16,}"           # Stripe
    r"|SG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"                            # SendGrid
    r"|A[KS]IA[0-9A-Z]{16}(?![0-9A-Z])"                                       # AWS 키 ID
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"                                          # Slack
    r"|AIza[0-9A-Za-z_-]{30,}"                                                # Google
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"            # JWT
    r"|[MNO][A-Za-z0-9_-]{23,25}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}"       # Discord 봇
    r"|\d{8,10}:AA[A-Za-z0-9_-]{32,}"                                         # Telegram 봇
    r")")
_PEM = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.S)
_BEARER = re.compile(r"(?i)(?<![A-Za-z0-9])(bearer\s+)([A-Za-z0-9._~+/=-]{16,})")
_URL_CRED = re.compile(r"(://[^\s/:@]*:)([^\s/@]+)(?=@)")                     # 주소에 든 비밀번호 (scheme://id:비번@host, id 없이 :비번@ 도)
_CLI_USER = re.compile(r"(?<![\w-])((?:-u|--user)[ =]+[^\s:]+:)(\S{6,})")     # curl -u id:비번
# 2) 열쇠 낱말 뒤에 오는 값
_PW_LONG, _PW_KO = r"pass(?:word|wd|phrase|code)|pwd", r"비밀번호|비번|패스워드|암호"
_KEY_WORDS = r"secret|token|api[ _-]?key|access[ _-]?key|auth[ _-]?key|private[ _-]?key|시크릿|토큰|인증 ?키|api ?키|비밀 ?키"
_SUFFIX = r"(?:[ _-]?(?:access[ _-]?key|key|값|키|코드))?"                    # secret key, secret_access_key, 토큰 값 ...
# 2-1) ':' 이나 '=' 로 이어진 값 (설정 파일·코드·"비밀번호: …"). 낱말이 이름 안에 붙어 있어도 봄:
#      PGPASSWORD= / dbPassword: / clientSecret= / SECRET_KEY_BASE= / DB_PASS= (짧은 pass·pw 는 낱말 첫머리나 대문자로 시작할 때만 — compass 제외)
_STRONG = re.compile(
    r"(?:(?P<pw>" + _PW_LONG + r"|(?P<short>(?-i:(?<![A-Za-z])|(?<=[a-z])(?=P))(?:pass|pw))|" + _PW_KO + r")"
    r"|" + _KEY_WORDS + r"|credential|authorization|licen[cs]e[ _-]?key|라이[선센]스 ?키)" + _SUFFIX +
    r"(?P<tail>s|s?[_-][A-Za-z0-9_-]{0,30}|\d{1,3}|s?(?-i:[A-Z])[A-Za-z0-9_]{0,30})?"     # _BASE, _VALUE, 1, s, Key ...
    r"\s*(?:[\"'`”’\]]{1,2}\s*)?[:=][=>]?\s*", re.I)
_VALUE = re.compile(r"(?:(?:bearer|basic)\s+)?(\S+)", re.I)
_QUOTE = {'"': '"', "'": "'", "`": "`", "“": "”", "‘": "’"}
_WRAP = "\"'`“”‘’()[]{}<>【】,;"
_SYM = "!@#$%^&*+~"
# ':' 뒤에 왔어도 비밀값이 아닌 것: 주소·경로, 다른 값을 가리키는 코드($VAR, os.environ[..], getToken(), a.b.c, DATA_DIR, (a, b), <자리표시>),
# 날짜, 흔한 낱말, 열쇠 낱말이 든 변수 이름
_REF = re.compile(r"https?://|www\.|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?$|%[A-Za-z0-9_]+%$|[<{]|[A-Za-z_][A-Za-z0-9_.]*[(\[]|\S*\(\)"
                  r"|[A-Za-z_]+(?:\.[A-Za-z_]+)+$|(?-i:[A-Z]+(?:_[A-Z]+)+)$|\((?!\S*\)[,;.]?$)"
                  r"|(?:~|\.{1,2})?/[A-Za-z0-9_.-]+/|[A-Za-z]:[\\/]", re.I)
_DATE = re.compile(r"\d{2,4}[-./]\d{1,2}[-./]\d{1,2}(?:[T ]?\d{1,2}:[\d:.]+Z?)?\D*$|\d{1,2}:\d{2}(?::\d{2})?$")
_NOT_VALUES = frozenset(
    "required optional string number boolean integer object undefined nullable unknown hidden redacted removed changed example "
    "placeholder default disabled enabled incorrect invalid expired expires missing success failed failure granted denied "
    "revoked refresh access bearer session pending generated encrypted hashed sensitive mandatory include same-origin "
    "password passwd passphrase passcode secret secrets token tokens apikey api_key credential credentials".split())
_DIGITS = re.compile(r"[\d\s.,:/-]+")
_NAME = re.compile(r"(?=(?i:.*(?:pass|secret|token|key|pwd|credential)))"                               # 변수 이름 (mySecretRef, user_password)
                   r"(?:(?=.*[a-z][A-Z])[A-Za-z]+|[A-Za-z]+(?:_[A-Za-z]+)+)$")
# 2-2) ':' 없이 이어진 값 ("비번은 qwer1234야", "token abc123def456"). 평범한 낱말이 훨씬 많이 오는 자리라서 값다운 것만 가림:
#      비밀번호류는 숫자·기호가 든 것, 토큰·키류는 영문자에 숫자·기호가 섞인 것 ("토큰 200000개" 는 개수)
_WEAK = re.compile(
    r"(?<![A-Za-z0-9])(?:(?P<pw>" + _PW_LONG + r"|pw|" + _PW_KO + r")|" + _KEY_WORDS + r")" + _SUFFIX +
    r"(?:\s*(?P<part>은|는|이|가)\s+|\s+(?:is|was)\s+|\s*(?:->|=>|→|[(\[【])\s*|\s+)"
    r"(?P<val>(?:(?:bearer|basic)\s+)?\S+)", re.I)
_WORDY = re.compile(r"[A-Za-z]{0,20}\d*(?:[-_.][A-Za-z]{0,20}\d*)*$")          # 낱말과 숫자를 이은 이름 (claude-3-5-sonnet, redis6, IMG_2026_01)
_CLAUSE_END = re.compile(r"[\"'`”’)\]]*\s*(?:(?:이?야|입니다|이?에요|예요|임|이다|였어|이었어)(?![가-힣])|[.,!?]|$)")
# 2-3) 열쇠 낱말에 바로 붙어 있지 않은 값: 영문자와 숫자가 섞인 6자 이상 낱말만 봄
#      · 비밀번호 낱말 뒤 30자 안 ("비번 뭐였지? netflix2024!"): 기호(!@#…)가 들었거나 거기서 말이 끝날 때만. 제품·파일 이름이 흔한 자리라서
#        ("메일이 Office365 에서 왔어", "report2026.zip 열어줘"). '암호화'와 셸 명령 pwd 는 제외.
#        '비밀번호를 X로 바꿨어/설정해줘' 도 가림 ('비밀번호를 sha256 으로 해시해' 는 아님). 숫자뿐인 6자리 이상은 말이 끝날 때만
#      · 토큰·키 낱말 뒤 30자 안 ("새 토큰 발급받았어: 7f3a9c2e1b8d"): 무작위로 보이는 8자 이상 값으로 말이 끝날 때만
#      · 바로 앞 ("Password123! 이게 내 비번이야"): '… 이게/가 (내) 비번이야' 꼴일 때만
_TOK = r"[A-Za-z0-9!@#$%^&*._+~-]"
_LOOSE = r"(?<!" + _TOK + r")(?=" + _TOK + r"*[A-Za-z])(?=" + _TOK + r"*\d)" + _TOK + r"{6,}"
_PW_NEAR = r"(?<![A-Za-z0-9])(?:pass(?:word|wd|phrase)|pw|비밀번호|비번|패스워드|암호(?!화))(?![A-Za-z])"
_NEAR_AFTER = re.compile(r"((?:(?P<pw>" + _PW_NEAR + r")|(?<![A-Za-z0-9])(?:token|secret|api[ _-]?key|토큰|시크릿|인증 ?키|api ?키))"
                         r"(?P<obj>[를을])?[^\n]{0,30}?)(?P<v>" + _LOOSE + r"|(?<![A-Za-z0-9.,:/-])\d{6,}(?![A-Za-z0-9.,:/-]))", re.I)
_SET_TO = re.compile(r"[\"'`”’)\]]*\s*으?로\s*(?:바꿨|바꾸|바꿔|변경|설정|정했|했|해놨)")
_NEAR_BEFORE = re.compile(r"(" + _LOOSE + r")(?=\s*(?:(?:이게|이거|[가이은는])?\s*(?:내|제|우리)?|is\s+(?:my|the|our))\s*" + _PW_NEAR
                          + r"\s*(?:이?야|입니다|이?에요|예요|임|이다|[.!?]|$))", re.I)
# 메일 주소, 파일·사이트 이름, 단위가 붙은 수(3600s, 256bit), 날짜(20261128)
_NOT_LOOSE = re.compile(r"[^@]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\.?$|.*\.[A-Za-z]{2,4}$|[\d.,]+[A-Za-z]{1,4}$|(?:19|20)\d{6}$")
_HANGUL = re.compile(r"[ㄱ-ㆎ가-힣]")
_HANGUL_END = re.compile(r"[ㄱ-ㆎ가-힣]+[\"'`”’)\],.!?]*$")
_COUNTER = re.compile(r"\d[ㄱ-ㆎ가-힣]")
# 3) 열쇠 같은 낱말 가까이에 있는 긴 무작위 문자열 (16진수·base64 32자 이상)
_KEYISH = re.compile(r"keys?(?![A-Za-z])|token|secret|passw|pwd|credential|bearer|authorization|cookie|signature"
                     r"|(?<![가-힣])키(?:값|[는가를도의로])?(?![가-힣])|(?:인증|비밀|암호|보안|접근|개인|api ?)키"
                     r"|쿠키|토큰|시크릿|비번|비밀|암호|인증", re.I)
_RUN = re.compile(r"(?<![A-Za-z0-9+/_-])[A-Za-z0-9+/_-]{32,}={0,2}")
_HASHISH = re.compile(r"commit|커밋|sha-?\d*|md5|hash|해시|checksum|체크섬|digest|revision", re.I)   # 이런 말 뒤의 16진수는 해시
_HEX = re.compile(r"[0-9a-fA-F]+")
_BARE_URL = re.compile(r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}[/?]")
# 값이 다음 줄에 있는 경우 ("비밀번호:" 로 끝난 줄 다음의, 낱말 하나뿐인 줄)
_TRAILING = re.compile(r"(?:" + _PW_LONG + r"|pw|" + _PW_KO + r"|" + _KEY_WORDS + r")[^\s:=]{0,8}\s*[:=]?\s*$", re.I)


def _plain_value(raw, core):
    """열쇠 낱말 뒤에 왔지만 비밀값이 아닌 것 (raw = 따옴표·괄호를 떼기 전, core = 뗀 뒤)"""
    return bool(_REF.match(raw) or _REF.match(core) or _DATE.match(core) or _NAME.match(core)
                or core.lower().rstrip(".") in _NOT_VALUES or not any(c.isalnum() for c in core))


def _mask_line(line, gone):
    """한 줄에서 비밀값을 가림. 가린 글자 수를 gone[0] 에 더함"""
    def hide(s):
        gone[0] += len(s)
        return MASK

    def spans(found):
        """[(시작, 끝)] 자리를 가린 줄"""
        out, last = [], 0
        for a, b in found:
            out += [line[last:a], hide(line[a:b])]
            last = b
        return "".join(out) + line[last:]

    def strong():
        found, last = [], 0
        for m in _STRONG.finditer(line):
            a, tail, short = m.end(), m.group("tail") or "", m.group("short")
            if m.start() < last or (short and tail[:1].isalpha()) \
                    or (short == "PASS" and ":" in m.group(0) and line[:m.start()][-1:] not in ("_", "-")):
                continue                                    # 앞에서 가린 값 안, PASSENGER= 같은 다른 낱말, 시험 결과의 "PASS: …"
            pw, bare = m.group("pw") is not None, not tail
            q = _QUOTE.get(line[a:a + 1])
            b = line.find(q, a + 1, a + 200) if q else -1
            if b > a + 1 and (bare or not any(c.isspace() for c in line[a:b])):
                a, raw = a + 1, line[a + 1:b]               # 따옴표로 싼 값: 안쪽 전부 (띄어 쓴 비밀번호도)
                core = raw
            else:
                v = _VALUE.match(line, a)
                if not v:
                    continue
                raw = v.group(1)
                h = _HANGUL.search(raw)
                if h and h.start() >= 6:
                    raw = raw[:h.start()]                   # 값 뒤에 붙은 조사("qwer1234입니다")는 남김
                core = raw.strip(_WRAP)
                a = v.start(1) + raw.find(core)
            if MASK in raw or "\x00" in raw or len(core) < 6 or _plain_value(raw, core):
                continue                                    # 이미 모양으로 가려진 값, 짧은 값, 값이 아닌 것
            if _DIGITS.fullmatch(core) and not bare:
                continue                                    # max_tokens=200000, token_count: 123456 (개수·시각)
            if _HANGUL.search(core) and not pw and not any(c in _SYM for c in core):
                continue                                    # '토큰: 부족합니다' — 한글로 된 값은 비밀번호일 때만
            found.append((a, a + len(core)))
            last = a + len(core)
        return spans(found)

    def weak():
        found, pos = [], 0
        while True:
            m = _WEAK.search(line, pos)
            if not m:
                return spans(found)
            val, pw = m.group("val"), m.group("pw") is not None
            h = _HANGUL.search(val)                         # 값 뒤에 붙은 조사("pw-1234야")는 남김
            core = val[:h.start()] if h else val
            if h and pw:                                    # 한글이 섞인 비밀번호 ("mochi사랑해1004"). '8자~16자', '2026년11월' 은 수량·날짜
                whole = _HANGUL_END.sub("", val)
                if _HANGUL.search(whole) and sum(c.isdigit() for c in whole) >= 4 and not _COUNTER.search(whole):
                    core = whole
            core = core.strip(_WRAP)
            a = m.start("val") + val.find(core)
            q = _QUOTE.get(val[0]) if pw else None          # 따옴표로 싼, 띄어 쓴 비밀번호 ('passphrase 는 "blue coffee table 77"')
            e = line.find(q, m.start("val") + 1, m.start("val") + 80) if q else -1
            if e > 0 and not _HANGUL.search(line[m.start("val"):e]):
                a, core = m.start("val") + 1, line[m.start("val") + 1:e]
            b, ok = a + len(core), False
            if MASK not in val and len(core) >= 6 and not _plain_value(core, core):
                alpha = any(c.isascii() and c.isalpha() for c in core)
                mixed = any(c.isdigit() or c in _SYM for c in core)
                end = _CLAUSE_END.match(line, b)
                if pw:      # 숫자·기호가 든 값. 글자뿐인 값은 '비번은 qwertyuiop 야' 처럼 조사 뒤에 오고 거기서 말이 끝날 때만
                    ok = mixed or bool(m.group("part") and core.isalpha() and end)
                else:       # 무작위로 보이는 값. 이름처럼 생긴 값(KR-9981-AB77, redis6)과 8자리 넘는 숫자는 거기서 말이 끝날 때만
                    ok = (alpha and mixed and bool(end or not _WORDY.match(core))) \
                        or bool(end and _DIGITS.fullmatch(core) and sum(c.isdigit() for c in core) >= 8)
            if ok:
                found.append((a, b))
                pos = b
            else:
                pos = m.start("val")                        # 값 자리에 온 것이 다음 열쇠 낱말일 수 있음 ("secret token is …")

    def near(m):
        s = m.group("v")
        end = (_SET_TO if m.group("obj") else _CLAUSE_END).match(m.string, m.end())
        if m.group("pw"):
            ok = end or (not s.isdigit() and any(c in "!@#$%^&*" for c in s))
        elif s.isdigit():
            ok = False
        else:
            ok = end and len(s) >= 8 and not _WORDY.match(s.rstrip(".")) and not _HASHISH.search(m.group(1))
        return m.group(1) + hide(s) if ok and not _NOT_LOOSE.match(s) else m.group(0)

    def run(m):
        s, text, at = m.group(0), m.string, m.start()
        if not any(c.isdigit() for c in s) or s.startswith("/") or text[at - 1:at] == "\\" \
                or ("/" in s and ("_" in s or "-" in s)) or _WORDY.match(s):
            return s                                        # 낱말을 이은 글, 파일 경로 (base64 는 '/' 와 '_'·'-' 를 섞어 쓰지 않음)
        before, word = text[max(0, at - 48):at], text[text.rfind(" ", 0, at) + 1:m.end()]
        if not _KEYISH.search(before) or "://" in word or _BARE_URL.match(word):
            return s                                        # 열쇠 얘기가 아닌 곳의 긴 문자열, 주소의 일부
        if _HEX.fullmatch(s) and _HASHISH.search(before):
            return s                                        # 커밋 번호·파일 해시
        return hide(s)

    line = _SHAPES.sub(lambda m: hide(m.group(0)), line)
    for rx in (_BEARER, _URL_CRED, _CLI_USER):
        line = rx.sub(lambda m: m.group(1) + hide(m.group(2)), line)
    line = strong()
    line = weak()
    line = _NEAR_AFTER.sub(near, line)
    line = _NEAR_BEFORE.sub(lambda m: m.group(0) if _NOT_LOOSE.match(m.group(1)) else hide(m.group(1)), line)
    return _RUN.sub(run, line)


def mask_secrets(text):
    """AI 로 넘길 글에서 비밀번호·API 키·토큰을 "[가림]"으로 바꿔 돌려줌 (여러 줄도 됨).
    절반 넘게 가려진 줄은 통째로 뺌 (남은 조각에 쓸 만한 내용이 없고, 값의 일부가 남았을 수 있음)"""
    if not isinstance(text, str) or not text:
        return ""
    text = text.replace("\x00", " ")
    blocks = []
    if "PRIVATE KEY-----" in text:                          # 여러 줄에 걸친 개인 키 블록: 통째로 표시 하나로 바꿔 두고 줄마다 계산
        text = _PEM.sub(lambda m: blocks.append(len(m.group(0))) or "\x00", text)
    out, label = [], None
    for line in text.split("\n"):
        gone = [0]
        new = _mask_line(line, gone)
        word = line.strip()
        size = len(word)
        for _ in range(new.count("\x00")):
            n = blocks.pop(0)
            gone[0] += n
            size += n
        if label and word and not any(c.isspace() for c in word) and MASK in _mask_line(label + " " + word, [0]):
            gone[0] = size                                  # 앞줄이 '비밀번호:' 로 끝났고 이 줄은 그 값 하나뿐
        if word:
            t = _TRAILING.search(word[-40:])
            label = t.group(0).strip() if t else None
        if gone[0] * 2 > size:
            continue
        out.append(new.replace("\x00", MASK))
    return "\n".join(out)


# ---------------------------------------------------------------- 파일 도우미
def _write_atomic(path, text):
    """임시 파일에 쓰고 바꿔치기 → 쓰는 도중 꺼져도 원래 파일이 깨지지 않음"""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    for i in range(6):
        try:
            return os.replace(tmp, path)
        except PermissionError:       # 백신·색인 프로그램이 방금 쓴 파일을 잠깐 잡고 있는 경우 → 조금 뒤 다시
            if i == 5:
                raise
            time.sleep(0.04)


def _seen_keys():
    global _seen
    if _seen is None:
        try:
            data = json.loads(SEEN.read_text(encoding="utf-8"))
            _seen = dict.fromkeys(k for k in data if isinstance(k, str)) if isinstance(data, list) else {}
        except Exception:
            _seen = {}
    return _seen


def _plain(s):
    """파일에 쓸 수 없는 글자(반쪽만 남은 이모지 = 짝 없는 서로게이트)를 뺌.
    페이지 쪽에서 글을 길이로 자를 때 이모지가 반으로 잘려 오는 경우가 있는데, 그대로 두면 파일에 쓸 때 오류가 남"""
    try:
        s.encode("utf-8")
        return s
    except UnicodeError:
        return s.encode("utf-8", "ignore").decode("utf-8", "ignore")


def _key(source, role, text):
    """메시지 지문: 글 전체를 해시 (앞부분만 같은 다른 메시지를 같은 것으로 착각하지 않게)"""
    return "2" + hashlib.sha1(f"{source}|{role}|{text}".encode("utf-8", "replace")).hexdigest()[:19]


def _old_key(source, role, text):
    """예전 버전이 쓰던 지문(앞 500자). 업데이트 직후 이미 받은 대화를 통째로 다시 받지 않게 확인용으로만 씀"""
    return hashlib.sha1(f"{source}|{role}|{text[:500]}".encode("utf-8", "replace")).hexdigest()[:16]


def _size():
    try:
        return INBOX.stat().st_size
    except OSError:
        return 0


def _positions():
    """(base, offset, size). base = 수신함 파일의 첫 바이트가 전체 흐름에서 몇 번째인지, offset = 어디까지 정리했는지.
    둘 다 계속 커지기만 하는 번호라서, 파일 앞부분을 잘라내도 예전에 내준 token 이 어긋나지 않음"""
    base = off = 0
    try:
        st = json.loads(STATE.read_text(encoding="utf-8"))
        base, off = max(0, int(st.get("base", 0))), max(0, int(st.get("offset", 0)))
    except Exception:
        pass
    size = _size()
    if off < base or off - base > size:      # 상태와 파일이 안 맞음(파일이 바뀜) → 지금 파일의 처음부터
        base = off = max(base, off)
    return base, off, size


def _save_state(base, off):
    _write_atomic(STATE, json.dumps({"base": base, "offset": off}))


def _readline(f, limit=65536):
    """한 줄 읽기. 비정상적으로 긴 줄은 메모리에 올리지 않고 건너뜀 → (줄 또는 None, 읽었는지 여부)"""
    raw = f.readline(limit)
    if not raw:
        return None, False
    if len(raw) >= limit and not raw.endswith(b"\n"):
        while True:
            more = f.readline(limit)
            if not more or more.endswith(b"\n"):
                break
        return None, True
    return raw, True


def _append(source, title, fresh):
    data = "".join(json.dumps({"source": source, "title": title, **m}, ensure_ascii=False) + "\n" for m in fresh)
    with INBOX.open("a+b") as f:
        f.seek(0, os.SEEK_END)
        if f.tell() > 0:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":           # 지난번에 쓰다 끊긴 줄이 있으면 줄을 바꾸고 시작
                f.write(b"\n")
        f.write(data.encode("utf-8", "replace"))      # ingest 가 이미 걸러 주지만, 어떤 글자 때문에도 쓰기가 실패하지 않게
    if _size() > MAX_INBOX:
        try:
            _compact()
        except Exception:
            pass


def _compact():
    """수신함이 너무 커졌을 때: 이미 정리한 앞부분을 잘라내고, 그래도 크면 가장 오래된 줄부터 버림"""
    base, off, size = _positions()
    start = max(off - base, size - KEEP_INBOX)
    with INBOX.open("rb") as f:
        if start > off - base:               # 아직 정리 안 한 줄을 버리는 경우: 줄 중간에서 자르지 않게 다음 줄 시작으로
            f.seek(start - 1)
            while True:
                chunk = f.readline(65536)
                if not chunk or chunk.endswith(b"\n"):
                    break
            start = f.tell()
        else:
            f.seek(start)
        rest = f.read()
    if start <= 0:
        return
    tmp = INBOX.with_name(INBOX.name + ".tmp")
    tmp.write_bytes(rest)
    _save_state(base + start, max(off, base + start))     # 상태를 먼저 → 이 사이에 꺼져도 '다시 읽기'일 뿐 잃지는 않음
    try:
        os.replace(tmp, INBOX)
    except OSError:
        _save_state(base, off)
        raise


# ---------------------------------------------------------------- 기억 추출용 줄 (작업 스레드에서 불러도 됨)
def inbox_pending():
    """아직 기억으로 정리하지 않은 대화가 수신함에 남아 있는지"""
    with _lock:
        base, off, size = _positions()
        return off - base < size


def inbox_next(max_chars=12000):
    """아직 정리하지 않은 대화를 max_chars 안에서 꺼냄 → (text, token). 없으면 ("", None).
    text: 대화별로 "[출처 · 제목]" 줄 아래에 "사용자: ..." (600자까지) / "AI: ..." (150자까지) 줄.
    (화면 구조가 바뀌어 누가 한 말인지 모르고 읽어온 글은 "대화: ..." 300자까지)
    token 을 inbox_commit 에 넘겨야 '정리함'으로 바뀜. 넘기지 않으면 다음에 같은 부분을 다시 줌"""
    with _lock:
        base, off, size = _positions()
        if off - base >= size:
            return "", None
        out, total, n, head, end = [], 0, 0, None, off - base
        with INBOX.open("rb") as f:
            f.seek(off - base)
            while True:
                raw, got = _readline(f)
                if not got:
                    break
                piece = _piece(raw)
                if piece is None:                       # 깨진 줄은 건너뜀
                    end = f.tell()
                    continue
                h, line = piece
                add = len(line) + 1 + (len(h) + 2 if h != head else 0)
                if n and total + add > max_chars:       # 넘치면 이 줄부터는 다음 차례 (단, 최소 한 개는 꺼냄)
                    break
                if h != head:
                    if out:
                        out.append("")
                    out.append(h)
                    head = h
                out.append(line)
                total += add
                n += 1
                end = f.tell()
        token = (_epoch, base + end)
        if n == 0:                                       # 읽을 수 있는 줄이 하나도 없었음 → 조용히 넘김
            _commit(token)
            return "", None
        return "\n".join(out), token


def _piece(raw):
    try:
        d = json.loads(raw.decode("utf-8", "replace"))
        text = mask_secrets(" ".join(str(d.get("text") or "").split()))    # 자르기 전에 가림 (잘려서 모양이 깨진 키가 남지 않게)
        if not text:
            return None                                  # 빈 줄, 또는 거의 전부가 비밀값이던 줄
        role = d.get("role")
        src = str(d.get("source") or "web")
        title = mask_secrets(" ".join(str(d.get("title") or "").split()))
    except Exception:
        return None
    head = f"[{NAMES.get(src, src)} · {title}]" if title else f"[{NAMES.get(src, src)}]"
    if role == "user":
        return head, "사용자: " + text[:USER_CUT]
    if role == "unknown":
        return head, "대화: " + text[:OTHER_CUT]
    return head, "AI: " + text[:AI_CUT]


def inbox_commit(token):
    """inbox_next 가 준 token 까지를 '정리함'으로 저장. 전부 정리했으면 수신함 파일을 비움"""
    with _lock:
        _commit(token)


def _commit(token):
    if not (isinstance(token, tuple) and len(token) == 2) or token[0] != _epoch:
        return
    base, off, size = _positions()
    off = max(off, min(int(token[1]), base + size))
    if size and off - base >= size:                      # 끝까지 정리함 → 파일 비우기
        try:
            _save_state(base + size, base + size)
            INBOX.open("wb").close()
            return
        except OSError:
            pass                                         # 못 비웠으면 위치만 저장
    _save_state(base, off)


def reset_store():
    """수신함 · 정리 위치 · 중복 확인 목록을 모두 지움 ('기억 모두 지우기'용)"""
    global _seen, _epoch
    with _lock:
        _epoch += 1
        _seen = {}
        for p in (INBOX, STATE, SEEN):
            for q in (p, p.with_name(p.name + ".tmp")):
                try:
                    q.unlink()
                except OSError:
                    pass


# ---------------------------------------------------------------- 수신
class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = sys.platform != "win32"     # 윈도우에서는 이 옵션이 '같은 포트를 두 프로그램이 동시에 열기'가 됨

    def handle_error(self, request, client_address):
        pass                                          # 끊긴 연결 등으로 화면에 오류를 찍지 않음


class Bridge:
    def __init__(self, on_ingest, pet_name_fn):
        self.on_ingest = on_ingest          # (source, title, [messages]) → None  (ingest 를 부른 스레드에서 호출)
        self.pet_name_fn = pet_name_fn
        self.server = None
        self.port = None

    @property
    def seen(self):
        with _lock:
            return _seen_keys()

    # ------------------------------------------------------------ 프로세스 안 입구 (웹 동기화가 사용)
    def ingest(self, data):
        """새 메시지만 수신함에 덧붙이고 그 개수를 돌려줌. 여러 스레드에서 불러도 됨"""
        if not isinstance(data, dict):
            return 0
        msgs = data.get("messages")
        if not isinstance(msgs, list):
            return 0
        source = "".join(_plain(str(data.get("source") or "web")).split())[:20] or "web"
        title = " ".join(_plain(str(data.get("title") or "")).split())[:120]
        fresh, keys = [], []
        with _lock:
            seen = _seen_keys()
            batch = set()
            for m in msgs[-MAX_MESSAGES:]:              # 너무 긴 대화는 최근 것부터
                if not isinstance(m, dict):
                    continue
                role = m.get("role") if m.get("role") in ("user", "unknown") else "assistant"
                text = _plain(str(m.get("text") or "")).strip()
                if len(text) < 2:
                    continue
                key = _key(source, role, text)
                if key in seen:
                    seen[key] = seen.pop(key)           # 다시 본 것은 '최근'으로 (오래된 것부터 버릴 때 남도록)
                    continue
                if key in batch:
                    continue
                batch.add(key)
                if _old_key(source, role, text) in seen:     # 예전 버전에서 이미 받은 메시지
                    seen[key] = 1
                    continue
                keys.append(key)
                fresh.append({"role": role, "text": text[:MAX_TEXT]})
            if fresh:
                _append(source, title, fresh)           # 파일에 못 쓰면 예외 → '받았다'고 기록하지 않음
                for k in keys:
                    seen[k] = 1
                if len(seen) > MAX_SEEN:
                    for k in list(seen)[:len(seen) - KEEP_SEEN]:      # 가장 오래된 것부터
                        del seen[k]
                try:
                    _write_atomic(SEEN, json.dumps(list(seen)))
                except Exception:
                    pass
        if not fresh:
            return 0
        try:
            self.on_ingest(source, title, fresh)
        except Exception:
            pass
        return len(fresh)

    # ------------------------------------------------------------ 개발용 브라우저 확장 창구 (기본 꺼짐)
    def start(self):
        """로컬 HTTP 창구 열기. 포트를 못 열어도 예외 없이 False (ingest 는 그대로 쓸 수 있음)"""
        if self.server is not None:
            return True
        bridge = self

        class H(BaseHTTPRequestHandler):
            timeout = 10                                 # 느리게 보내며 붙잡는 연결은 끊음

            def log_message(self, *a):
                pass

            def _origin(self):
                """허용된 요청이면 응답에 되돌려 줄 Origin(없으면 ""), 거절이면 None"""
                o = self.headers.get("Origin")
                if o is not None and not o.startswith("chrome-extension://"):
                    return None                          # 웹페이지에서 온 요청
                host = (self.headers.get("Host") or "").strip().lower()
                if host not in (f"127.0.0.1:{bridge.port}", f"localhost:{bridge.port}"):
                    return None                          # 다른 이름으로 이 포트에 닿게 하는 속임수(DNS 리바인딩) 방지
                return o or ""

            def _json(self, code, obj, origin=""):
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self._allow(origin)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _discard(self):
                """거절할 때도 보낸 본문은 읽어서 버림 (안 읽고 끊으면 상대는 응답 대신 '연결 끊김'을 받음)"""
                try:
                    left = min(int(self.headers.get("Content-Length") or 0), MAX_BODY)
                    while left > 0:
                        chunk = self.rfile.read(min(65536, left))
                        if not chunk:
                            break
                        left -= len(chunk)
                except Exception:
                    pass

            def _allow(self, origin):
                if origin:                               # 와일드카드(*)는 쓰지 않고, 확장 프로그램 자신에게만 허용
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Vary", "Origin")

            def do_OPTIONS(self):
                origin = self._origin()
                if origin is None:
                    return self._json(403, {"ok": False})
                self.send_response(204)
                self._allow(origin)
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
                self.end_headers()

            def do_GET(self):
                origin = self._origin()
                if origin is None:
                    return self._json(403, {"ok": False})
                if self.path.split("?")[0] != "/ping":
                    return self._json(404, {"ok": False}, origin)
                try:
                    name = str(bridge.pet_name_fn())
                except Exception:
                    name = ""
                self._json(200, {"ok": True, "name": name}, origin)

            def do_POST(self):
                origin = self._origin()
                if origin is None:
                    self._discard()
                    return self._json(403, {"ok": False})
                if self.path.split("?")[0] != "/ingest":
                    self._discard()
                    return self._json(404, {"ok": False}, origin)
                if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
                    self._discard()
                    return self._json(415, {"ok": False, "error": "application/json 만 받아요"}, origin)
                try:
                    n = int(self.headers.get("Content-Length") or "")
                except ValueError:
                    return self._json(411, {"ok": False, "error": "Content-Length 가 필요해요"}, origin)
                if n < 0 or n > MAX_BODY:
                    return self._json(413, {"ok": False, "error": "너무 커요"}, origin)
                try:
                    data = json.loads(self.rfile.read(n).decode("utf-8"))
                    if not isinstance(data, dict):
                        raise ValueError("JSON 객체가 아니에요")
                    added = bridge.ingest(data)
                except Exception as e:
                    return self._json(400, {"ok": False, "error": str(e)[:200]}, origin)
                self._json(200, {"ok": True, "new": added}, origin)

        try:
            srv = _Server(("127.0.0.1", PORT), H)
        except OSError:
            return False
        self.server, self.port = srv, srv.server_address[1]

        def serve():
            try:
                srv.serve_forever(poll_interval=0.2)
            except Exception:
                pass
        threading.Thread(target=serve, daemon=True).start()
        return True

    def stop(self):
        srv, self.server = self.server, None
        if srv is None:
            return
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass
