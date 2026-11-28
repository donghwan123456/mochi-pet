# -*- coding: utf-8 -*-
"""대화창(chat_ui)과 날씨(weather) 테스트

- 사용자 데이터 폴더를 건드리지 않게 APPDATA 등을 임시 폴더로 바꾼 뒤 import
- 창은 한 번도 화면에 띄우지 않음 (withdraw 상태로만 다룸. deiconify·포커스는 가짜로 바꿈)
- 네트워크를 쓰지 않음 (weather 의 연결 객체를 가짜로 바꿈). 클립보드도 건드리지 않음

실행: .venv\\Scripts\\python.exe -B tests\\test_chat_weather.py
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

import atexit              # noqa: E402
import datetime as dt      # noqa: E402
import shutil              # noqa: E402
import statistics          # noqa: E402
import threading           # noqa: E402
import time                # noqa: E402
import tkinter as tk       # noqa: E402
import types               # noqa: E402
import unittest            # noqa: E402

import briefing            # noqa: E402
import chat_ui             # noqa: E402
import hotkey              # noqa: E402
import weather             # noqa: E402

TK = None
atexit.register(shutil.rmtree, SANDBOX, True)       # 임시 폴더는 끝나면 치움


def setUpModule():
    global TK
    TK = tk.Tk()
    TK.withdraw()                       # 첫 update 전에 숨김: 화면에 아무것도 안 뜸


def tearDownModule():
    TK.destroy()


# ====================================================================== 대화창
class StubMem:
    def __init__(self, n=0):
        self.history = [{"role": "user" if i % 2 == 0 else "assistant",
                         "text": (f"질문 {i} " + "가나다라 " * 6) if i % 2 == 0 else (f"대답 {i} " + "아자차카타파하 " * 30),
                         "t": "2026-11-28T10:00:00"} for i in range(n)]


class StubPet:
    S = 1.0
    name = "테스트"
    x = y = 0.0
    W = H = 100
    L = T = 0
    R = B = 1000

    def __init__(self, history=0):
        self.cfg = {"pet": {"character": "mochi"}}
        self.mem = StubMem(history)
        self.brain = object()
        self.auto_turn = None
        self.busy = False
        self.sent, self.cancels, self.new_chats = [], 0, 0

    def is_busy(self):
        return self.busy

    def send_chat(self, text):
        self.sent.append(text)
        return True

    def cancel_turn(self):
        self.cancels += 1

    def new_chat(self):
        self.new_chats += 1

    def import_memory(self):
        pass

    def handoff(self, site):
        pass


def fake_open(chat, width=403):
    """창을 실제로 띄우지 않고 '열린 상태'로 만듦: 화면에 나오는 동작(deiconify·lift·포커스)만 가짜로 바꾸고
    open() 을 그대로 부른 뒤, 창이 뜰 때 Tk 가 보내는 캔버스 크기 통보를 흉내 냄"""
    chat.deiconify = lambda: None
    chat.lift = lambda *a: None
    chat.entry.focus_force = lambda: None
    chat.open()
    chat._on_resize(types.SimpleNamespace(width=width, height=400))
    chat.update()


def count_calls(obj, name):
    """obj.name 을 부른 횟수를 세는 래퍼를 씌움. 반환: [횟수]"""
    orig, n = getattr(obj, name), [0]

    def wrap(*a, **k):
        n[0] += 1
        return orig(*a, **k)
    setattr(obj, name, wrap)
    return n


LONG = ("모찌가 알려주는 긴 답변의 예시 문장이에요. 줄바꿈과 목록도 섞여 있어요.\n- 항목 하나\n- 항목 둘\n\n" * 200)[:6000].strip()
WALL = ("줄바꿈 없이 길게 이어지는 문단이에요 abc def, 그리고 계속 이어져요. " * 300)[:6000].strip()
WALL30K = ("줄바꿈 없이 길게 이어지는 문단이에요 abc def, 그리고 계속 이어져요. " * 1500)[:30000].strip()
JSON100K = ('{"id":12345,"name":"모찌","tags":["a","b"],"nested":{"k":"v","n":3.14159}},' * 2000)[:100000]


def squash(text):
    return "".join(text.split())


def best_ms(fn, tries=3):
    """fn 을 몇 번 돌려 가장 빨랐던 시간(ms). 다른 프로그램 때문에 한 번 느려진 것은 치지 않으려고"""
    best = 1e9
    for _ in range(tries):
        t = time.perf_counter()
        fn()
        best = min(best, (time.perf_counter() - t) * 1000)
    return best


class ChatTestBase(unittest.TestCase):
    history = 0

    def setUp(self):
        self.pet = StubPet(self.history)
        self.chat = chat_ui.ChatWindow(TK, self.pet)

    def tearDown(self):
        self.assertEqual(self.chat.state(), "withdrawn")        # 테스트 내내 화면에 뜬 적 없음
        self.assertEqual(TK.state(), "withdrawn")
        self.chat.destroy()

    def texts(self, tag):
        cv = self.chat.cv
        return [cv.itemcget(i, "text") for i in cv.find_withtag(tag) if cv.type(i) == "text"]

    def single_size(self, text):
        """같은 글을 캔버스 글 하나로 배치했을 때의 크기 (조각으로 나눠 그린 결과와 비교용)"""
        c = self.chat
        tid = c.cv.create_text(0, 0, text=text, font=c.font, width=int(c.W * 0.72), anchor="nw")
        x0, y0, x1, y1 = c.cv.bbox(tid)
        c.cv.delete(tid)
        return (x1 - x0, y1 - y0)

    def drawn(self, tag):
        """그 말풍선에 그려진 글 전체에서 빈칸·줄바꿈을 뺀 것 (줄바꿈은 대화창이 줄을 나누며 넣은 것이라 원문과 다름)"""
        return squash("".join(self.texts(tag)))

    def bubble_items(self, m):
        """말풍선 본문 글(캔버스 글)들: 날짜·시각·커서 줄은 뺌"""
        cv = self.chat.cv
        return [i for i in cv.find_withtag(m["_tag"]) if cv.type(i) == "text" and cv.itemcget(i, "fill") == chat_ui.INK]

    def click(self, x, y):
        """캔버스 좌표 (x, y) 를 누른 것처럼"""
        cv = self.chat.cv
        self.chat._click(types.SimpleNamespace(x=x - cv.canvasx(0), y=y - cv.canvasy(0)))

    def stub_clipboard(self):
        """진짜 클립보드는 건드리지 않음. 반환: 복사된 글 목록"""
        copied = []
        self.chat.clipboard_clear = lambda: None
        self.chat.clipboard_append = copied.append
        return copied


class ChatHiddenTest(ChatTestBase):
    history = 200

    def test_public_surface(self):
        c = self.chat
        for name in ("add", "system_line", "load_history", "set_thinking", "set_status", "set_busy", "stream_set",
                     "finish_stream", "new_chat", "open", "hide", "toggle", "toast", "copy_all", "send", "redraw"):
            self.assertTrue(callable(getattr(c, name)), name)
        self.assertIs(c.visible, False)
        self.assertIs(c.placed, False)
        self.assertIsInstance(c.entry, tk.Text)
        self.assertEqual(c.last_key, 0.0)
        self.assertIsNone(c.streaming)
        self.assertEqual(len(c.msgs), 200)

    def test_nothing_is_laid_out_before_first_open(self):
        c = self.chat
        self.assertEqual(c.cv.find_all(), ())                   # 기록 200개를 읽었지만 아무것도 안 그림
        c.system_line("숨은 동안 온 안내")
        c.add("user", "숨은 동안 보낸 말")
        c.set_thinking(True)
        c.set_status("웹에서 찾는 중")
        c.stream_set("숨은 동안 써지는 답")
        c.stream_set("숨은 동안 써지는 답변")
        self.assertTrue(c.finish_stream("숨은 동안 써진 답변"))
        c.set_thinking(False)
        c.update()
        self.assertEqual(c.cv.find_all(), ())
        self.assertEqual(len(c.msgs), 203)
        self.assertEqual([m["text"] for m in c.msgs[-3:]], ["숨은 동안 온 안내", "숨은 동안 보낸 말", "숨은 동안 써진 답변"])

    def test_first_open_draws_once_at_real_width(self):
        c = self.chat
        drawn = count_calls(c, "_draw_one")
        fake_open(c, 403)
        self.assertTrue(c.visible)
        self.assertEqual(c.W, 403)
        self.assertEqual(drawn[0], chat_ui.DRAW_FIRST)          # 메시지마다 딱 한 번, 최신 것만
        self.assertTrue(c.cv.find_withtag("more"))              # 나머지는 '이전 대화 더 보기'
        c._on_resize(types.SimpleNamespace(width=403, height=500))      # 높이만 바뀜
        c.update()
        self.assertEqual(drawn[0], chat_ui.DRAW_FIRST)
        last = c.msgs[-1]
        self.assertIn(squash(last["text"]), self.drawn(last["_tag"]))

    def test_show_more_draws_older_messages(self):
        c = self.chat
        fake_open(c)
        self.assertEqual(c._first, 200 - chat_ui.DRAW_FIRST)
        anchor = c.msgs[c._first]
        c.show_more()
        self.assertEqual(c._first, 200 - chat_ui.DRAW_FIRST - chat_ui.MORE_STEP)
        self.assertIn("_y", anchor)
        top = c.cv.yview()[0] * c._h                            # 보고 있던 메시지가 화면 맨 위 근처에 그대로
        self.assertLessEqual(abs(top - anchor["_y"]), 60)
        c.show_more()
        self.assertEqual(c._first, 0)
        self.assertFalse(c.cv.find_withtag("more"))
        self.assertIn(squash(c.msgs[0]["text"]), self.drawn(c.msgs[0]["_tag"]))

    def test_cursor_is_reset_after_show_more(self):
        # '더 보기' 줄 위에 있던 손가락 커서: 그 줄이 다시 그려지며 지워지면 <Leave> 가 안 오므로 직접 되돌려야 함
        c = self.chat
        fake_open(c)
        c.cv.config(cursor="hand2")                             # 마우스가 '더 보기' 줄 위에 올라간 상태
        c.show_more()
        self.assertEqual(c.cv.cget("cursor"), "")
        c.cv.config(cursor="hand2")
        c.redraw()
        self.assertEqual(c.cv.cget("cursor"), "")

    def test_resize_redraws_after_pause_only(self):
        c = self.chat
        fake_open(c, 403)
        full = count_calls(c, "redraw")
        for w in (420, 440, 460):                               # 끌어서 크기를 바꾸는 중
            c._on_resize(types.SimpleNamespace(width=w, height=400))
        self.assertEqual(full[0], 0)
        end = time.time() + 2
        while not full[0] and time.time() < end:
            c.update()
            time.sleep(0.01)
        self.assertEqual(full[0], 1)
        self.assertEqual(c.W, 460)


class ChatDrawTest(ChatTestBase):
    def test_trim_is_one_redraw(self):
        c = self.chat
        fake_open(c)
        full = count_calls(c, "redraw")
        one = count_calls(c, "_draw_one")
        sizes = []
        for i in range(450):
            c.add("user" if i % 2 else "assistant", f"메시지 {i}")
            sizes.append(len(c.msgs))
        self.assertEqual(max(sizes), chat_ui.TRIM_AT)
        self.assertEqual(full[0], 1)                            # 400개를 넘는 순간 딱 한 번
        self.assertEqual(len(c.msgs), 300 + (451 - 401))        # 안내 줄 1개 + 450개 중, 401번째에서 300개로
        self.assertEqual(one[0], 450 - 1 + chat_ui.DRAW_FIRST)  # 추가분 한 번씩 + 정리할 때 최신 것만 다시
        self.assertEqual(c.msgs[-1]["text"], "메시지 449")
        self.assertIn("메시지 449", self.texts(c.msgs[-1]["_tag"]))

    def test_user_bubble_is_right_aligned_inside_window(self):
        c = self.chat
        fake_open(c, 403)
        m = c.add("user", "오른쪽에 붙는 말풍선\n두 줄짜리")
        x0, y0, x1, y1 = c.cv.bbox(m["_tag"])
        self.assertLessEqual(x1, 403)
        self.assertGreaterEqual(x1, 403 - 16)
        a = c.add("assistant", "왼쪽에 붙는 말풍선")
        self.assertLess(c.cv.bbox(a["_tag"])[0], 60)
        self.assertGreater(a["_y"], m["_y"])

    @unittest.skipUnless(sys.platform == "win32", "Tk 와 똑같은 줄바꿈은 Windows 글꼴 기준 (맥에서는 조금 더 일찍 줄을 넘김)")
    def test_long_answer_layout_matches_single_item(self):
        c = self.chat
        fake_open(c, 403)
        for text in (LONG, WALL, "짧은 답", "첫 줄\n\n\n셋째 줄 뒤 빈 줄들\n끝"):
            m = c.add("assistant", text)
            self.assertEqual(m["_st"]["size"], self.single_size(text), text[:20])
        m = c.add("assistant", LONG)
        self.assertGreater(len(self.texts(m["_tag"])), 10)      # 긴 글은 여러 조각으로 나뉨

    def test_system_line_goes_above_streaming_answer(self):
        c = self.chat
        fake_open(c)
        c.add("user", "질문")
        c.set_thinking(True)
        c.stream_set("답변을 쓰는 중")
        s = c.streaming
        c.system_line("끼어든 안내")
        self.assertIs(c.msgs[-1], s)                            # 써지는 말풍선이 계속 맨 아래
        self.assertEqual(c.msgs[-2]["text"], "끼어든 안내")
        self.assertLess(c.msgs[-2]["_y"], s["_y"])
        c._flush_at = 0
        c.stream_set("답변을 쓰는 중이었고 계속 이어짐")
        self.assertIn("답변을 쓰는 중이었고 계속 이어짐", self.texts(s["_tag"]))
        self.assertTrue(c.finish_stream("답변 끝"))
        self.assertEqual(self.texts(s["_tag"])[0], "답변 끝")

    def test_hidden_window_defers_full_redraw_until_reopen(self):
        c = self.chat
        fake_open(c)
        c.hide()
        self.assertFalse(c.visible)
        one = count_calls(c, "_draw_one")
        for i in range(410):                                    # 숨은 동안 안내가 쌓여 정리(400→300)까지 일어남
            c.system_line(f"안내 {i}")
        self.assertLess(one[0], 410)                            # 정리된 뒤로는 그리지 않고 모아만 둠
        self.assertFalse(c._ok)
        before = one[0]
        fake_open(c)
        self.assertTrue(c._ok)
        self.assertEqual(one[0] - before, chat_ui.DRAW_FIRST)   # 다시 열 때 한 번에
        self.assertIn(c.msgs[-1]["text"], self.texts(c.msgs[-1]["_tag"]))

    def test_new_chat_while_streaming(self):
        c = self.chat
        fake_open(c)
        c.set_thinking(True)
        c.stream_set("쓰는 중")
        c.new_chat()
        self.assertEqual(self.pet.new_chats, 1)
        self.assertIsNone(c.streaming)
        self.assertEqual([m["role"] for m in c.msgs], ["sys"])
        self.assertFalse(c.finish_stream("늦게 도착한 답"))       # 펫이 이어서 add("assistant") 하면 새 말풍선으로 뜸
        c.stream_set("새 답")
        self.assertIs(c.msgs[-1], c.streaming)


class ChatStreamTest(ChatTestBase):
    def setUp(self):
        super().setUp()
        fake_open(self.chat)
        self.chat.add("user", "긴 설명 부탁해")
        self.chat.set_thinking(True)

    def test_first_piece_is_drawn_immediately(self):
        c = self.chat
        self.assertTrue(c.cv.find_withtag("think"))
        c.stream_set("  ")                                      # 보여줄 글이 아직 없음: '생각 중' 유지
        c.stream_set("")
        self.assertIsNone(c.streaming)
        self.assertTrue(c.cv.find_withtag("think"))
        c.stream_set("안")                                       # update() 없이 바로 그려져 있어야 함
        self.assertIsNotNone(c.streaming)
        self.assertIsNone(c._flush_job)
        self.assertFalse(c.cv.find_withtag("think"))
        got = self.texts(c.streaming["_tag"])
        self.assertIn("안", got)
        self.assertIn("▌", got)

    def test_later_pieces_wait_for_the_gap(self):
        c = self.chat
        flushes = count_calls(c, "update_last")
        c.stream_set("안")
        self.assertEqual(flushes[0], 1)
        c.stream_set("안녕")
        c.stream_set("안녕하")
        self.assertEqual(flushes[0], 1)                         # 간격 안에는 모아둠
        self.assertIsNotNone(c._flush_job)
        self.assertNotIn("안녕하", self.texts(c.streaming["_tag"]))
        end = time.time() + 2
        while flushes[0] < 2 and time.time() < end:
            c.update()
            time.sleep(0.005)
        self.assertEqual(flushes[0], 2)                         # 모아둔 것을 한 번에
        self.assertIn("안녕하", self.texts(c.streaming["_tag"]))

    def test_gap_follows_flush_cost(self):
        c = self.chat
        cost = [0.0]
        c.update_last = lambda: time.sleep(cost[0])
        c.stream_set("가")
        self.assertAlmostEqual(c._flush_gap, 0.06, places=2)    # 가벼우면 최소 60ms
        for i, (sec, lo, hi) in enumerate(((0.04, 0.19, 0.5), (0.3, 0.5, 0.5))):     # 느린 빌드 서버에서 sleep 이 늘어져도 상한은 500ms
            cost[0] = sec
            c._flush_at = 0
            c.stream_set("가" * (i + 2))
            self.assertGreaterEqual(c._flush_gap, lo)           # 든 시간의 5배 (UI 시간의 20% 이하)
            self.assertLessEqual(c._flush_gap, hi)              # 최대 500ms
            self.assertGreaterEqual(c._flush_at - time.perf_counter(), lo - 0.02)

    def _stream(self, text, step=20):
        """text 를 step 글자씩 흘려보내며 매번 화면 갱신을 시킴. 반환: 갱신마다 (걸린 ms, 배치한 글자 수)"""
        c = self.chat
        laid = [0]
        orig_create, orig_conf = c.cv.create_text, c.cv.itemconfigure
        foreign = []

        def create(*a, **k):
            laid[0] += len(k.get("text", ""))
            tags = k.get("tags") or ()
            if not set((tags,) if isinstance(tags, str) else tags) & {self.tag, "think"}:
                foreign.append(k)
            return orig_create(*a, **k)

        def conf(item, **k):
            laid[0] += len(k.get("text", ""))
            return orig_conf(item, **k)
        out = []
        self.tag = None
        c.stream_set(text[:step])
        self.tag = c.streaming["_tag"]
        c.cv.create_text, c.cv.itemconfigure = create, conf
        try:
            for i in range(step * 2, len(text) + step, step):
                c._flush_at = 0                                 # 간격을 기다리지 않고 매번 갱신 (최악의 경우)
                laid[0] = 0
                t = time.perf_counter()
                c.stream_set(text[:i])
                out.append(((time.perf_counter() - t) * 1000, laid[0]))
        finally:
            c.cv.create_text, c.cv.itemconfigure = orig_create, orig_conf
        self.assertEqual(foreign, [])                           # 써지는 말풍선 말고는 아무것도 새로 안 만듦
        return out

    @unittest.skipUnless(sys.platform == "win32", "Tk 와 똑같은 줄바꿈은 Windows 글꼴 기준")
    def test_stream_touches_only_the_tail(self):
        c = self.chat
        others = {i: c.cv.coords(i) for i in c.cv.find_all() if "think" not in c.cv.gettags(i)}
        for text in (LONG, WALL):
            out = self._stream(text)
            m = c.streaming
            # 갱신 한 번에 배치하는 글자는 조각 크기 수준 (답변 전체가 아님). 나눌 때만 한 번 더 배치
            self.assertLessEqual(max(n for _, n in out), 3 * chat_ui.LIMIT + 100)
            self.assertLess(statistics.median(n for _, n in out), chat_ui.LIMIT + 100)
            self.assertLess(sum(n for _, n in out), 4 * len(text) + len(out) * chat_ui.LIMIT)
            self.assertLess(statistics.median(ms for ms, _ in out), 15)     # 넉넉한 상한 (보통 1~4ms)
            self.assertEqual(m["_st"]["size"], self.single_size(text))      # 통째로 배치한 것과 같은 모양
            self.assertTrue(c.finish_stream(text))
            self.assertNotIn("▌", self.texts(m["_tag"]))
            self.assertEqual(m["_st"]["size"], self.single_size(text))
            self.assertEqual("".join(self.texts(m["_tag"])[:1])[:5], text[:5])
            c.set_thinking(True)
        for i, xy in others.items():                            # 앞의 말풍선들은 그대로
            self.assertEqual(c.cv.coords(i), xy)

    def test_finish_with_same_text_lays_out_nothing(self):
        c = self.chat
        self._stream(LONG)
        m = c.streaming
        laid = count_calls(c, "_put")
        self.assertTrue(c.finish_stream(LONG))
        self.assertEqual(laid[0], 0)
        self.assertIsNone(c.streaming)
        self.assertEqual(m["text"], LONG)

    @unittest.skipUnless(sys.platform == "win32", "Tk 와 똑같은 줄바꿈은 Windows 글꼴 기준")
    def test_changed_prefix_rebuilds_the_bubble(self):
        c = self.chat
        self._stream(LONG[:2000])
        m = c.streaming
        other = ("처음부터 다른 글\n" + LONG[:1500]).strip()
        c._flush_at = 0
        c.stream_set(other)
        self.assertEqual(m["_st"]["size"], self.single_size(other))
        self.assertTrue(c.finish_stream("짧게 끝"))
        self.assertEqual(self.texts(m["_tag"])[0], "짧게 끝")

    def test_finish_stream_results(self):
        c = self.chat
        self.assertFalse(c.finish_stream("스트리밍 없이 온 답"))   # 펫이 add("assistant") 로 직접 넣는 경우
        c.stream_set("태그만 있던 답")
        m = c.streaming
        n = len(c.msgs)
        full = count_calls(c, "redraw")
        y = m["_y"]
        self.assertFalse(c.finish_stream(""))                   # 보여줄 글이 없음: 말풍선을 뺌
        self.assertEqual(len(c.msgs), n - 1)
        self.assertEqual(c.cv.find_withtag(m["_tag"]), ())
        self.assertEqual(full[0], 0)                            # 전체를 다시 그리지 않음
        self.assertEqual(c.y, y)
        nxt = c.add("assistant", "다음 답")
        self.assertEqual(nxt["_y"], y)

    def test_scrolled_up_reader_is_not_pulled_down(self):
        c = self.chat
        for i in range(30):
            c.add("assistant", f"앞선 답 {i}\n둘째 줄")
        c.stream_set("첫 조각")
        c.cv.yview_moveto(0.0)                                  # 위로 올려서 읽는 중
        top = c.cv.yview()[0]
        c._flush_at = 0
        c.stream_set("첫 조각\n" + "이어지는 글\n" * 30)
        self.assertLess(c.cv.yview()[0], 0.05)
        self.assertLessEqual(c.cv.yview()[0], top + 1e-6)
        c.cv.yview_moveto(1.0)                                  # 맨 아래를 보는 중이면 따라 내려감
        c._flush_at = 0
        c.stream_set("첫 조각\n" + "이어지는 글\n" * 60)
        self.assertAlmostEqual(c.cv.yview()[1], 1.0, places=3)


class ChatControlsTest(ChatTestBase):
    def dots(self):
        c = self.chat
        return [c.cv.itemcget(i, "text") for i in c.cv.find_withtag("dots")]

    def test_status_wording(self):
        c = self.chat
        fake_open(c)
        c.set_status("웹에서 찾는 중")                            # 생각 중이 아니면 아무 일도 없음
        self.assertEqual(self.dots(), [])
        c.set_thinking(True)
        self.assertEqual(self.dots(), ["생각 중."])
        c.set_status("웹에서 찾는 중...")
        self.assertEqual(self.dots(), ["웹에서 찾는 중."])
        x0, y0, x1, y1 = c.cv.bbox("think")
        tx0, ty0, tx1, ty1 = c.cv.bbox("dots")
        self.assertGreater(x1 - 6, tx0 + c.think_font.measure("웹에서 찾는 중..."))  # 긴 문구도 말풍선 안에
        c.set_thinking(True)                                    # 새 턴: 기본 문구로
        self.assertEqual(self.dots(), ["생각 중."])
        c.set_status("파일 읽는 중")
        c.set_status("")
        self.assertEqual(self.dots(), ["생각 중."])
        c.set_thinking(False)
        self.assertEqual(c.cv.find_withtag("think"), ())
        self.assertIsNone(c._dots_job)

    def test_dots_animate_with_one_timer(self):
        c = self.chat
        fake_open(c)
        c.set_thinking(True)
        c.set_thinking(False)
        c.set_thinking(True)
        c.set_status("웹에서 찾는 중")
        seen, changes, last = set(), 0, None
        end = time.time() + 1.5
        while time.time() < end:
            c.update()
            now = self.dots()
            seen.update(now)
            changes += now != last
            last = now
            time.sleep(0.02)
        self.assertGreaterEqual(len(seen), 2)
        self.assertTrue(seen <= {"웹에서 찾는 중.", "웹에서 찾는 중..", "웹에서 찾는 중..."}, seen)
        self.assertLessEqual(changes, 5)                        # 0.4초에 한 칸: 타이머가 겹쳐 돌면 훨씬 많아짐

    def test_status_during_stream(self):
        c = self.chat
        fake_open(c)
        c.set_thinking(True)
        c.stream_set("찾아볼게!")
        self.assertEqual(self.dots(), [])
        c.set_status("웹에서 찾는 중")                            # 답변 도중의 긴 작업: 말풍선 아래에 표시
        self.assertEqual(self.dots(), ["웹에서 찾는 중."])
        self.assertGreater(c.cv.bbox("think")[1], c.cv.bbox(c.streaming["_tag"])[1])
        self.assertIsNotNone(c.streaming)
        c._flush_at = 0
        c.stream_set("찾아볼게! 결과는")                           # 글이 이어지면 사라짐
        self.assertEqual(self.dots(), [])
        self.assertIn("찾아볼게! 결과는", self.texts(c.streaming["_tag"]))
        c.set_status("정리하는 중")
        c.set_thinking(False)
        self.assertEqual(self.dots(), [])
        c.set_status("마무리하는 중")                             # 표시가 떠 있는 채로 답이 끝나도 같이 정리됨
        self.assertTrue(c.finish_stream("찾아볼게! 결과는 이래"))
        self.assertEqual(self.dots(), [])
        self.assertFalse(c.thinking)

    def test_new_turn_closes_unfinished_stream(self):
        c = self.chat
        fake_open(c)
        c.stream_set("끝맺지 못한 답")
        m = c.streaming
        c.set_thinking(True)
        self.assertIsNone(c.streaming)
        self.assertNotIn("▌", self.texts(m["_tag"]))
        self.assertEqual(self.dots(), ["생각 중."])

    def test_busy_turns_send_button_into_stop(self):
        c, pet = self.chat, self.pet
        self.assertEqual(c.send_btn.text, "보내기")
        c.entry.insert("1.0", "보낼 말")
        c.set_busy(True)
        self.assertEqual(c.send_btn.text, "중지")
        pet.busy = True
        c.send_btn._click(None)                                 # 버튼 = 중지
        self.assertEqual((pet.cancels, pet.sent), (1, []))
        self.assertEqual(c._enter(types.SimpleNamespace(state=0)), "break")    # Enter = 그대로 보내기 시도 → 거절 안내
        self.assertEqual((pet.cancels, pet.sent), (1, []))
        self.assertIn("아직 생각 중이에요", c.sub_lbl.cget("text"))
        self.assertEqual(c.entry.get("1.0", "end").strip(), "보낼 말")           # 친 글은 남아 있음
        self.assertIsNone(c.pending)                            # 내 질문에 답하는 중에는 맡아 두지 않음 (예전 그대로)
        pet.busy = False
        c.set_busy(False)
        self.assertEqual(c.send_btn.text, "보내기")
        c.send_btn._click(None)
        self.assertEqual((pet.cancels, pet.sent), (1, ["보낼 말"]))
        self.assertEqual(c.entry.get("1.0", "end").strip(), "")
        self.assertEqual(c.msgs[-1]["role"], "user")

    def test_send_without_brain(self):
        c, pet = self.chat, self.pet
        pet.brain = None
        c.entry.insert("1.0", "안녕")
        c.send()
        self.assertEqual(pet.sent, [])
        self.assertIn("연결 안 됐어요", c.sub_lbl.cget("text"))

    def test_keyboard_bindings_unchanged(self):
        c = self.chat
        bound = set(c.entry.bind())
        want = {"<Key-Return>", "<Shift-Key-Return>", "<Key-Escape>", "<Key>"}
        if sys.platform == "win32":
            want |= {"<FocusIn>", "<KeyRelease>", "<FocusOut>"}      # 한글 입력(IME) 보정은 Windows 에만
        self.assertTrue(want <= bound, bound)
        self.assertIsNone(c._enter(types.SimpleNamespace(state=1)))             # Shift+Enter = 줄바꿈
        c._on_key(None)
        self.assertAlmostEqual(c.last_key, time.time(), delta=1)
        self.assertEqual(int(c.entry.cget("height")), 3)
        self.assertEqual(c.entry.cget("wrap"), "word")

    def test_toggle(self):
        c = self.chat
        c.deiconify = lambda: None
        c.lift = lambda *a: None
        c.entry.focus_force = lambda: None
        c.toggle()
        self.assertTrue(c.visible and c.placed)
        c.toggle()
        self.assertFalse(c.visible)


class ChatLongTextTest(ChatTestBase):
    """줄바꿈 없는 긴 글: 예전엔 한 문단 3만 자에 7초 멈추고 4만5천 자부터는 말풍선이 비었음"""

    @unittest.skipUnless(sys.platform == "win32", "Tk 와 똑같은 줄바꿈은 Windows 글꼴 기준")
    def test_wrap_matches_tk_and_loses_nothing(self):
        c = self.chat
        fake_open(c, 403)
        texts = (WALL[:900], LONG[:900], "빈칸이   여러 개   있고 " * 40, "https://example.com/" + "path/" * 80,
                 "가나다라마바사아자차카타파하" * 40, "word " * 150, "한 줄", "", "줄 끝 빈칸   \n다음 줄\n\n\n끝",
                 "ｆｕｌｌ 日本語のテキスト (괄호) “따옴표” … · — 1,234원 50% " * 20, "    들여쓴 줄 " * 30)
        for text in texts:
            lines = c._wrap(text, 0, len(text))
            pos = 0
            for a, b in lines:                                  # 줄 사이에서 빠진 것은 빈칸·줄바꿈뿐
                self.assertEqual(text[pos:a].strip(" \n"), "", text[:20])
                self.assertLessEqual(a, b)
                pos = b
            self.assertEqual(text[pos:].strip(" \n"), "", text[:20])
            tid = c.cv.create_text(0, 0, text=c._join(text, lines) or " ", font=c.font, width=c._wrapw, anchor="nw")
            x0, y0, x1, y1 = c.cv.bbox(tid)
            c.cv.delete(tid)
            self.assertEqual(y1 - y0, len(lines) * c.line_h, text[:20])       # 넘겨준 줄을 Tk 가 또 넘기지 않음
            if text.strip():
                self.assertEqual((x1 - x0, y1 - y0), self.single_size(text), text[:20])    # Tk 가 스스로 나눈 것과 같은 모양
            for a, b in lines:
                self.assertLessEqual(c._mfont.measure(text[a:b]), c._wrapw, text[a:b])

    def test_measuring_font_is_the_drawing_font_and_stays_loaded(self):
        # 재는 글꼴과 그리는 글꼴이 같아야 줄 나눔이 맞고, 위젯이 붙들고 있어야 잴 때마다 새로 만들지 않음
        # (안 붙들면 글자당 0.1ms, '✅' 같은 기호가 든 줄은 잴 때마다 3~7ms 가 들었음)
        c = self.chat
        fake_open(c, 403)
        self.assertIs(c.font, c._mfont)
        self.assertEqual(str(c.entry.cget("font")), str(c._mfont))
        a, u = c.add("assistant", "확인했어요 ✅ 좋아요 \U0001F44D"), c.add("user", "고마워 ❤️")
        for m in (a, u):
            for i in self.bubble_items(m):
                self.assertEqual(c.cv.itemcget(i, "font"), str(c._mfont))
        c.cv.delete("all")                                      # 캔버스가 비어도 (입력칸이 쓰고 있어서) 글꼴은 그대로 살아 있음
        c._mfont.measure("확인했어요 ✅ 좋아요")
        self.assertLess(best_ms(lambda: [c._mfont.measure("확인했어요 ✅ 좋아요 \U0001F44D") for _ in range(20)], 5) / 20, 1.0)
        self.assertLess(best_ms(lambda: [c.think_font.measure("웹에서 찾는 중 ✅...") for _ in range(20)], 5) / 20, 1.0)
        c.redraw()
        c.warm_fonts()                                          # 미리 불러도, 여러 번 불러도 됨
        c.warm_fonts()
        self.assertIn("✅", c._wd)

    def test_wrap_with_emoji_and_tabs_never_overflows(self):
        c = self.chat
        fake_open(c, 403)
        for text in ("좋아요 \U0001F44D\U0001F3FD 확인했어요 ✅ " * 30, "\U0001F468‍\U0001F469‍\U0001F467 가족 ❤️ " * 60,
                     "이름\t값\t설명이 조금 긴 칸\n" * 20 + "탭\t" * 60, "é 한글 " * 80):
            lines = c._wrap(text, 0, len(text))
            self.assertEqual(squash("".join(text[a:b] for a, b in lines)), squash(text))
            for a, b in lines:
                if "\t" not in text[a:b]:
                    self.assertLessEqual(c._mfont.measure(text[a:b]), c._wrapw, ascii(text[a:b]))
            m = c.add("assistant", text)
            self.assertEqual(squash("".join(c.cv.itemcget(i, "text") for i in self.bubble_items(m))), squash(text))

    @unittest.skipUnless(sys.platform == "win32", "Windows 밖에서는 줄마다 실제 폭을 다시 재므로(설계) '다시 재지 않음' 기준이 다름")
    def test_emoji_dense_30k_paragraph_is_fast_and_still_wraps_like_tk(self):
        # 검토에서 나온 것: 이모지가 줄마다 있는 3만 자 문단은 150~215ms 가 걸렸음 (BMP 밖 글자가 든 줄을 모두 다시 쟀음).
        # 흔한 이모지는 낱글자 폭의 합이 곧 줄의 폭이라 다시 재지 않고, 합쳐지는 글자가 든 줄만 다시 잼
        c = self.chat
        fake_open(c, 403)
        emoji = ("오늘 날씨 좋다 \U0001F600 그리고 ✅ 완료 ❤ 좋아요 \U0001F44D " * 1500)[:30000].strip()
        c.add("assistant", emoji[:500])                         # 글꼴·글자 폭을 처음 재는 시간은 따로
        self.assertIsNone(chat_ui._RISKY.search(emoji))
        made, fast, plain = [], 1e9, 1e9
        for _ in range(5):                                      # 보통 문단과 번갈아 재서 그때그때의 PC 빠르기에 견줌
            plain = min(plain, best_ms(lambda: c.add("assistant", WALL30K), 1))
            fast = min(fast, best_ms(lambda: made.append(c.add("assistant", emoji)), 1))
        # 보통 50~90ms (예전 150~215ms). PC 가 바쁘거나 쉬다 깬 직후엔 모든 일이 2~4배 느려지므로, 그럴 땐 같은 때 잰
        # 보통 문단 시간에 견줌: 이모지 문단은 보통 문단의 2.5~3배쯤 (예전엔 5~6배)
        self.assertLess(fast, max(150, 4.5 * plain), (fast, plain))
        m = made[-1]
        self.assertEqual(squash("".join(c.cv.itemcget(i, "text") for i in self.bubble_items(m))), squash(emoji))
        self.assertEqual(m["_st"]["size"][1], len(c._wrap(emoji, 0, len(emoji))) * c.line_h)    # Tk 가 다시 넘긴 줄이 없음
        measured = count_calls(c._mfont, "measure")
        c.add("assistant", emoji)
        self.assertEqual(measured[0], 0)                        # 아는 글자뿐이면 한 번도 다시 재지 않음
        c.add("assistant", ("가족 \U0001F468\U0000200D\U0001F469\U0000200D\U0001F467 사진 " * 60).strip())
        self.assertGreater(measured[0], 0)                      # 합쳐지는 이모지가 든 줄은 실제 폭을 확인
        del c._mfont.measure
        for s in ("\U0001F468\U0000200D\U0001F469", "\U0001F44D\U0001F3FD", "\U0001F1F0\U0001F1F7", "❤\U0000FE0F", "e\U00000301",
                  "\U00001112\U00001161\U000011AB", "\U00000645\U00000631", "\U00000E01\U00000E34", "\U000E0067", "\U0001D165"):
            self.assertIsNotNone(chat_ui._RISKY.search(s), ascii(s))
        plain = ("\U0001F600", "\U0001F680\U0001F9E1", "\U0001FA77", "✅→★①", "漢字かな", "\U00020000", "\U0001D400", "가나다 abc")
        for s in plain:
            self.assertIsNone(chat_ui._RISKY.search(s), ascii(s))
        # 다시 재지 않아도 되는 근거: 이런 글자들은 어떻게 섞어도 낱글자 폭의 합 == 줄의 폭
        for s in ("\U0001F600\U0001F600", "a\U0001F600b", "가\U0001F44D나\U0001F680", "✅\U0001F9E1→", "".join(plain), emoji[:60]):
            self.assertEqual(c._mfont.measure(s), sum(c._mfont.measure(ch) for ch in s), ascii(s))

    def test_30k_paragraph_is_fast_for_both_roles(self):
        c = self.chat
        fake_open(c, 403)
        c.add("assistant", "가나다 abc")                         # 글꼴을 처음 쓰는 시간은 재지 않음
        for role in ("user", "assistant"):
            made = []
            ms = best_ms(lambda: made.append(c.add(role, WALL30K)))
            self.assertLess(ms, 150, role)                      # 예전: 6.5초
            for m in made:
                self.assertEqual(m["text"], WALL30K)            # 원문은 그대로 (복사·기록·AI 에게 가는 글)
                for i in self.bubble_items(m):
                    text = c.cv.itemcget(i, "text")
                    self.assertLessEqual(max(len(p) for p in text.split("\n")), 120)    # 캔버스에 넘긴 문단은 화면 한 줄
                    x0, y0, x1, y1 = c.cv.bbox(i)
                    self.assertGreater(x1 - x0, 100)
                    self.assertLess(y1 - y0, 20000)
        a = c.msgs[-1]
        self.assertGreater(len(self.bubble_items(a)), 50)       # 답변은 조각으로 나뉨
        self.assertEqual(squash("".join(c.cv.itemcget(i, "text") for i in self.bubble_items(a))), squash(WALL30K))
        self.assertEqual(a["_st"]["size"][1], len(c._wrap(WALL30K, 0, len(WALL30K))) * c.line_h)

    def test_full_redraw_with_a_30k_message_is_fast(self):
        c = self.chat
        for i in range(60):
            c.add("user" if i % 2 else "assistant", f"메시지 {i} " + "가나다라 " * (i % 9), redraw=False)
        c.add("assistant", WALL30K, redraw=False)
        c.add("user", WALL30K, redraw=False)
        fake_open(c, 403)
        self.assertIn("_y", c.msgs[-2])
        self.assertLess(best_ms(lambda: c.redraw(keep_bottom=True)), 250)       # 예전: 7초씩 두 번
        c.add("assistant", WALL30K)                             # 추가분만 그린 것과 전체를 다시 그린 것이 같은 모양
        c.add("user", WALL30K)
        before = [(m["_y"], c.cv.bbox(m["_tag"])) for m in c.msgs[c._first:]]
        y = c.y
        c.redraw(keep_bottom=False)
        self.assertEqual(c.y, y)
        self.assertEqual([(m["_y"], c.cv.bbox(m["_tag"])) for m in c.msgs[c._first:]], before)

    def test_100k_paste_is_shortened_but_kept_whole(self):
        c = self.chat
        fake_open(c, 403)
        copied = self.stub_clipboard()
        ms = best_ms(lambda: c.add("user", JSON100K))
        self.assertLess(ms, 150)
        m = c.msgs[-1]
        self.assertEqual(m["text"], JSON100K)
        (tid,) = self.bubble_items(m)
        shown = c.cv.itemcget(tid, "text")
        self.assertLess(len(shown), chat_ui.USER_MAX + 400)
        self.assertRegex(shown.splitlines()[-1], r"^… \(\+9\d,\d{3}자 · 클릭하면 전체 복사\)$")
        hidden = int(shown.splitlines()[-1].split("+")[1].split("자")[0].replace(",", ""))
        self.assertEqual(squash(shown.rsplit("\n", 1)[0]), squash(JSON100K[:len(JSON100K) - hidden]))
        x0, y0, x1, y1 = c.cv.bbox(tid)
        self.assertGreater(x1 - x0, 100)                        # 빈 말풍선이 아님 (예전: 폭 2px)
        self.assertLess(y1 - y0, 20000)
        self.click((m["_x"][0] + m["_x"][1]) / 2, m["_y"] + 30)
        self.assertEqual(copied, [JSON100K])                    # 눌러서 복사하면 전체
        a = c.add("assistant", JSON100K)                        # 답변은 줄이지 않고 조각으로 전부 그림
        for i in self.bubble_items(a):
            x0, y0, x1, y1 = c.cv.bbox(i)
            self.assertGreater(x1 - x0, 100)
            self.assertLess(y1 - y0, 20000)
        self.assertEqual(squash("".join(c.cv.itemcget(i, "text") for i in self.bubble_items(a))), squash(JSON100K))

    @unittest.skipUnless(sys.platform == "win32", "Tk 와 똑같은 줄바꿈은 Windows 글꼴 기준")
    def test_user_bubble_wraps_like_tk_and_caps_lines(self):
        c = self.chat
        fake_open(c, 403)
        for text in (WALL[:2000], "짧은 말", "여러 줄\n\n빈 줄 포함\n끝"):
            m = c.add("user", text)
            (tid,) = self.bubble_items(m)
            x0, y0, x1, y1 = c.cv.bbox(tid)
            self.assertEqual((x1 - x0, y1 - y0), self.single_size(text), text[:10])
            self.assertLessEqual(x1, 403)
        m = c.add("user", "줄\n" * 1000 + "끝")                  # 글자는 적어도 줄이 너무 많으면 줄 수로 줄임
        (tid,) = self.bubble_items(m)
        shown = c.cv.itemcget(tid, "text").splitlines()
        self.assertEqual(len(shown), chat_ui.USER_LINES + 1)
        self.assertIn("클릭하면 전체 복사", shown[-1])

    def test_crlf_is_one_line_break(self):
        c = self.chat
        fake_open(c, 403)
        for role in ("assistant", "user", "sys"):
            m = c.add(role, "첫 줄\r\n둘째 줄\r셋째 줄\n넷째 줄")
            self.assertEqual(m["text"], "첫 줄\r\n둘째 줄\r셋째 줄\n넷째 줄")
            body = [t for t in self.texts(m["_tag"]) if "첫 줄" in t]
            self.assertEqual(body, ["첫 줄\n둘째 줄\n셋째 줄\n넷째 줄"], role)
        c.set_thinking(True)
        c.stream_set("가\r")
        c._flush_at = 0
        c.stream_set("가\r\n나")
        self.assertEqual(c.streaming["_st"]["size"], self.single_size("가\n나"))
        self.assertTrue(c.finish_stream("가\r\n나\r\n다"))
        self.assertEqual(c.msgs[-1]["_st"]["size"], self.single_size("가\n나\n다"))

    def test_long_system_line_is_capped(self):
        c = self.chat
        fake_open(c, 403)
        m = c.add("sys", "오류 " * 2000)
        (text,) = self.texts(m["_tag"])
        self.assertLessEqual(len(text), chat_ui.SYS_MAX + 2)
        self.assertTrue(text.endswith("…"))
        self.assertEqual(len(m["text"]), len(("오류 " * 2000).strip()))

    def test_stream_of_a_wall_stays_incremental(self):
        c = self.chat
        fake_open(c, 403)
        c.set_thinking(True)
        puts = count_calls(c, "_put")
        cost = []
        for i in range(500, len(WALL30K) + 500, 500):
            c._flush_at = 0
            t = time.perf_counter()
            c.stream_set(WALL30K[:i])
            cost.append((time.perf_counter() - t) * 1000)
        m = c.streaming
        self.assertLess(statistics.median(cost), 15)
        self.assertLessEqual(puts[0], 3 * len(cost) + 5)        # 갱신 한 번에 조각 몇 개만 건드림
        self.assertEqual(m["_st"]["size"][1], len(c._wrap(WALL30K, 0, len(WALL30K))) * c.line_h)
        laid = count_calls(c, "_put")
        self.assertTrue(c.finish_stream(WALL30K))
        self.assertEqual(laid[0], 0)
        y = c.y
        c.redraw(keep_bottom=True)                              # 써지며 그린 것과 한 번에 그린 것이 같은 높이
        self.assertEqual(c.y, y)


class ChatClickTest(ChatTestBase):
    def test_click_copies_only_inside_the_bubble(self):
        c = self.chat
        fake_open(c, 403)
        copied = self.stub_clipboard()
        a = c.add("assistant", "짧은 답")
        u = c.add("user", "짧은 말")
        ax0, ax1 = a["_x"]
        ux0, ux1 = u["_x"]
        self.assertLess(ax1, 200)
        self.assertGreater(ux0, 250)
        ya, yu = a["_y"] + 30, u["_y"] + 15
        self.assertTrue(any(y0 <= ya <= y1 and m is a for y0, y1, m in c.hit))
        self.click(395, ya)                                     # 답변 말풍선과 같은 높이의 빈 곳
        self.click(ax1 + 3, ya)
        self.click(5, yu)                                       # 내 말풍선 왼쪽 빈 곳
        self.click(ux0 - 3, yu)
        self.click(200, c.y + 5)                                # 맨 아래 빈 곳
        self.assertEqual(copied, [])
        self.assertNotIn("복사했어요", c.sub_lbl.cget("text"))
        self.click((ax0 + ax1) / 2, ya)
        self.assertEqual(copied, ["짧은 답"])
        self.click(ux1 - 4, yu)
        self.assertEqual(copied, ["짧은 답", "짧은 말"])
        self.assertIn("복사했어요", c.sub_lbl.cget("text"))

    def test_click_range_follows_a_growing_answer(self):
        c = self.chat
        fake_open(c, 403)
        copied = self.stub_clipboard()
        c.set_thinking(True)
        c.stream_set("짧게")
        m = c.streaming
        narrow = m["_x"][1]
        c._flush_at = 0
        c.stream_set("짧게 시작했다가 옆으로 길어지는 답변이에요")
        self.assertGreater(m["_x"][1], narrow + 50)
        self.click(m["_x"][1] - 5, m["_y"] + 30)
        self.assertEqual(copied, ["짧게 시작했다가 옆으로 길어지는 답변이에요"])
        c.finish_stream("짧게")
        self.click(m["_x"][1] + 40, m["_y"] + 30)               # 줄어든 뒤에는 바깥
        self.assertEqual(len(copied), 1)


class ChatMinimizeTest(ChatTestBase):
    """최소화: 창은 화면에 띄우지 않고, Tk 가 알려주는 창 상태(state)와 <Unmap>/<Map> 통보만 흉내 냄"""

    def setUp(self):
        super().setUp()
        self.addCleanup(lambda: self.chat.__dict__.pop("state", None))

    def tearDown(self):                                         # 가짜 상태를 걷어내고 진짜 상태(숨김)를 확인
        self.chat.__dict__.pop("state", None)
        super().tearDown()

    def wm(self, state):
        self.chat.state = lambda *a: state
        self.chat._on_map(types.SimpleNamespace(widget=self.chat))

    def test_minimized_window_is_not_visible_and_open_restores_it(self):
        c = self.chat
        fake_open(c)
        self.wm("normal")
        self.assertTrue(c.visible)
        shown = count_calls(c, "deiconify")
        self.wm("iconic")                                       # 제목 표시줄의 최소화 버튼
        self.assertFalse(c.visible)                             # 펫에게는 '닫혀 있음' → 평소처럼 움직이고 말풍선으로 답함
        c.open()                                                # 펫 더블클릭·단축키
        self.assertEqual(shown[0], 1)                           # 숨긴 창처럼 다시 꺼냄
        self.assertTrue(c.visible)
        self.wm("normal")
        self.wm("iconic")
        c.toggle()                                              # 최소화 상태에서 단축키 = 열기 (닫기가 아님)
        self.assertEqual(shown[0], 2)
        self.assertTrue(c.visible)

    def test_open_restores_even_if_the_unmap_notice_was_missed(self):
        c = self.chat
        fake_open(c)
        shown = count_calls(c, "deiconify")
        c.state = lambda *a: "iconic"                           # 통보 없이 상태만 최소화
        self.assertTrue(c.visible)
        c.open()
        self.assertEqual(shown[0], 1)

    def test_child_widget_notices_are_ignored(self):
        c = self.chat
        fake_open(c)
        c.state = lambda *a: "iconic"
        c._on_map(types.SimpleNamespace(widget=c.cv))
        c._on_map(types.SimpleNamespace(widget=c.pend_lbl))
        self.assertTrue(c.visible)

    def test_stale_window_is_redrawn_when_restored_from_taskbar(self):
        c = self.chat
        fake_open(c)
        self.wm("iconic")
        one = count_calls(c, "_draw_one")
        for i in range(410):                                    # 최소화한 동안 안내가 쌓여 정리(400→300)까지 일어남
            c.system_line(f"안내 {i}")
        self.assertFalse(c._ok)
        before = one[0]
        self.wm("normal")                                       # 작업 표시줄에서 되살림 (open() 을 거치지 않음)
        self.assertTrue(c.visible)
        c.update()
        self.assertTrue(c._ok)
        self.assertEqual(one[0] - before, chat_ui.DRAW_FIRST)
        self.assertIn("안내 409", self.texts(c.msgs[-1]["_tag"]))
        full = count_calls(c, "redraw")
        self.wm("iconic")
        c.system_line("최소화 중에 온 안내 하나")                # 그려 둔 것이 유효하면 추가분만 그려 둠
        self.wm("normal")
        c.update()
        self.assertEqual(full[0], 0)                            # 되살릴 때 쓸데없이 전체를 다시 그리지 않음
        self.assertIn("최소화 중에 온 안내 하나", self.texts(c.msgs[-1]["_tag"]))

    def test_hide_and_withdraw_notice(self):
        c = self.chat
        fake_open(c)
        c.hide()
        self.wm("withdrawn")
        self.assertFalse(c.visible)
        c.state = lambda *a: "normal"                           # 숨긴 직후 다시 연 경우: 늦게 도착한 <Unmap> 은 무시
        c.visible = True
        c._on_map(types.SimpleNamespace(widget=c))
        self.assertTrue(c.visible)


class ChatMenuTest(ChatTestBase):
    def menu(self):
        got = []
        orig = chat_ui.PopupMenu
        chat_ui.PopupMenu = lambda master, items, x, y, scale=1.0: got.append(items)
        try:
            self.chat.handoff_menu()
        finally:
            chat_ui.PopupMenu = orig
        return got[0]

    def test_memory_entry(self):
        labels = [it[0] for it in self.menu()]
        self.assertNotIn("기억 보기·고치기...", labels)          # 펫에 그 기능이 없으면 항목도 없음
        self.assertEqual(labels[:3], ["새 대화 시작", "대화 전체 복사", "다른 AI 기억 가져오기..."])
        opened = []
        self.pet.open_memory = lambda: opened.append(1)
        items = self.menu()
        labels = [it[0] for it in items]
        self.assertEqual(labels[:4], ["새 대화 시작", "대화 전체 복사", "기억 보기·고치기...", "다른 AI 기억 가져오기..."])
        self.assertEqual(labels[-1], "창 숨기기")
        items[2][1]()
        self.assertEqual(opened, [1])

    @unittest.skipUnless(sys.platform == "win32", "전역 단축키 안내는 Windows 에만")
    def test_hotkey_hint(self):
        c, pet = self.chat, self.pet
        plain = "Enter 보내기 · Shift+Enter 줄바꿈 · Esc 숨기기 · 창 모서리를 끌면 크기 조절"
        self.assertEqual(c.tip_lbl.cget("text"), plain)
        pet.cfg["app"] = {"hotkey": "ctrl+alt+m"}
        # 단축키 안내가 붙으면 'Esc 숨기기'를 뺌: 다 넣으면 가장 좁은 창(340px)에서 양끝이 잘렸음
        self.assertEqual(c._tip(), "Enter 보내기 · Shift+Enter 줄바꿈 · Ctrl+Alt+M 어디서나 열기/닫기")
        fake_open(c)                                            # 열 때마다 지금 설정으로 고침
        self.assertIn("Ctrl+Alt+M 어디서나 열기/닫기", c.tip_lbl.cget("text"))
        pet.cfg["app"] = {"hotkey": " Ctrl + Shift + Space "}
        self.assertIn("Ctrl+Shift+Space 어디서나", c._tip())
        c.update_idletasks()
        old = c.tip_lbl.winfo_reqwidth()                        # 단축키가 없을 때의 도움말 폭 (가장 좁은 창에 맞춰 둔 것)
        self.assertLessEqual(old + 24, c.MIN_W)
        for combo in ("ctrl+alt+m", "ctrl+shift+space", "ctrl+alt+shift+f12", "ctrl+alt+shift+win+space", "alt+1"):
            pet.cfg["app"] = {"hotkey": combo}
            tip = c._tip()
            c.tip_lbl.config(text=tip)
            c.update_idletasks()
            self.assertIn(hotkey.label(combo) + " 어디서나 열기/닫기", tip)
            self.assertLessEqual(c.tip_lbl.winfo_reqwidth() + 24, c.MIN_W, tip)     # 양옆 여백 12px 씩
        self.assertEqual(c._tip(), "Enter 보내기 · Shift+Enter 줄바꿈 · Esc 숨기기 · Alt+1 어디서나 열기/닫기")   # 들어가면 다 보여줌
        for off in ({"hotkey": ""}, {"hotkey": None}, {}, {"hotkey": "m"}, {"hotkey": "ctrl+한"}):
            pet.cfg["app"] = off
            self.assertEqual(c._tip(), plain, off)
        pet.cfg["app"] = {"hotkey": "ctrl+alt+m"}
        pet.hotkey = types.SimpleNamespace(combo="")            # 펫이 등록하지 못한 조합(다른 프로그램이 쓰는 중)은 안내하지 않음
        self.assertEqual(c._tip(), plain)
        pet.hotkey = types.SimpleNamespace(combo="ctrl+alt+m")
        self.assertIn("Ctrl+Alt+M", c._tip())
        real = chat_ui.sys
        chat_ui.sys = types.SimpleNamespace(platform="darwin")  # 다른 OS 에는 전역 단축키가 없음
        try:
            self.assertEqual(c._tip(), plain)
        finally:
            chat_ui.sys = real


class ChatPendingTest(ChatTestBase):
    """자동 아침 브리핑(pet.auto_turn)을 만드는 동안 보낸 말: 버리지 않고 맡아 뒀다가 끝나면 보냄"""

    def type(self, text):
        self.chat.entry.insert("end", text)

    def typed(self):
        return self.chat.entry.get("1.0", "end").strip()

    def start_briefing(self):
        self.pet.busy, self.pet.auto_turn = True, "interest"
        self.chat.set_busy(True)

    def end_briefing(self):
        self.pet.busy, self.pet.auto_turn = False, None
        self.chat.set_busy(False)

    def test_message_typed_during_briefing_is_kept_and_sent_after(self):
        c, pet = self.chat, self.pet
        fake_open(c)
        self.start_briefing()
        self.type("회의 자료 요약해줘")
        self.assertEqual(c._enter(types.SimpleNamespace(state=0)), "break")
        self.assertEqual(pet.sent, [])
        self.assertEqual(self.typed(), "")                      # 다시 치지 않아도 됨: 맡아 둠
        self.assertEqual(c.pending, "회의 자료 요약해줘")
        self.assertEqual(c.pend_lbl.winfo_manager(), "pack")
        self.assertIn("회의 자료 요약해줘", c.pend_lbl.cget("text"))
        self.assertIn("브리핑이 끝나면 바로 보낼게요", c.pend_lbl.cget("text"))
        self.assertIn("브리핑이 끝나면 바로 보낼게요", c.sub_lbl.cget("text"))
        self.assertNotIn("회의 자료 요약해줘", [m["text"] for m in c.msgs])      # 아직 보낸 게 아니라 대화에는 없음
        self.assertFalse(c.send_pending())                      # 브리핑이 안 끝났으면 아무 일도 없음
        self.type("그리고 내일 일정도")
        c.send()                                                # 하나 더 치면 뒤에 이어 붙임 (맡아 두는 말은 하나)
        self.assertEqual(c.pending, "회의 자료 요약해줘\n그리고 내일 일정도")
        self.end_briefing()
        self.assertTrue(c.send_pending())                       # 펫이 자동 턴을 끝내며 부름
        self.assertEqual(pet.sent, ["회의 자료 요약해줘\n그리고 내일 일정도"])
        self.assertEqual((c.msgs[-1]["role"], c.msgs[-1]["text"]), ("user", "회의 자료 요약해줘\n그리고 내일 일정도"))
        self.assertIsNone(c.pending)
        self.assertEqual(c.pend_lbl.winfo_manager(), "")
        self.assertFalse(c.send_pending())                      # 두 번 보내지 않음
        self.assertIsNone(c._pend_job)

    @unittest.skipUnless(sys.platform == "win32", "글꼴 폭 기준이 Windows (맥에서는 참고용)")
    def test_pending_preview_fits_the_window_width(self):
        # 예전엔 미리보기를 글자 수(38자)로 잘라서, 한글 서른 자쯤부터 기본 창(420px) 밖으로 나가고 '…' 도 안 보였음
        c = self.chat
        fake_open(c)
        self.start_briefing()
        long = "오늘 회의 자료 정리해서 팀 채널에 올릴 초안 좀 써 줄래? 세 문단 정도로 부탁해. 그리고 표도 하나 넣어 줘. " * 4
        self.type(long)
        c.send()
        c.update()
        self.assertIn("<Configure>", c.pend_lbl.bind())         # 창 폭이 바뀌면 다시 맞춤
        shown = {}
        for width in (420, 340, 700, 2000):                     # 기본 폭, 가장 좁은 폭, 넓힌 폭 (Tk 가 보내는 크기 통보를 흉내)
            c._fit_pending(width)
            c.update_idletasks()
            first, second = c.pend_lbl.cget("text").split("\n")
            self.assertLessEqual(c.pend_lbl.winfo_reqwidth(), width, width)
            self.assertTrue(first.startswith("보낼 말: 오늘 회의 자료") and first.endswith("…"), first)
            self.assertTrue(" ".join(long.split()).startswith(first[len("보낼 말: "):-1]), first)
            self.assertEqual(second, "브리핑이 끝나면 바로 보낼게요 · Esc(또는 여기 클릭)로 취소")
            shown[width] = len(first)
        self.assertTrue(shown[340] < shown[420] < shown[700] < shown[2000], shown)   # 폭이 넓으면 더 많이 보여줌
        self.assertGreater(shown[420], 30)
        self.assertEqual(c.pending, long.strip())               # 맡아 둔 말 자체는 그대로
        c.cancel_pending(quiet=True)
        c.entry.delete("1.0", "end")
        self.type("짧은 말")
        c.send()
        for width in (340, 420):
            c._fit_pending(width)
            self.assertEqual(c.pend_lbl.cget("text").split("\n")[0], "보낼 말: 짧은 말")     # 다 들어가면 줄이지 않음
        c._set_pending("가" * 60000)                            # 아주 긴 말도 재는 일은 앞부분만
        t = time.perf_counter()
        c._fit_pending(420)
        self.assertLess(time.perf_counter() - t, 0.05)
        c.update_idletasks()
        self.assertLessEqual(c.pend_lbl.winfo_reqwidth(), 420)
        c._set_pending(None)
        c._fit_pending(420)                                     # 맡아 둔 말이 없으면 아무 일도 없음
        self.assertEqual(c.pend_lbl.winfo_manager(), "")

    def test_pending_is_sent_even_if_the_pet_never_calls(self):
        c, pet = self.chat, self.pet
        self.start_briefing()
        self.type("나중에 보낼 말")
        c.send()
        end = time.time() + 0.8
        while time.time() < end:
            c.update()
            time.sleep(0.02)
        self.assertEqual(pet.sent, [])                          # 브리핑 중에는 계속 기다림
        self.end_briefing()
        end = time.time() + 3
        while not pet.sent and time.time() < end:
            c.update()
            time.sleep(0.02)
        self.assertEqual(pet.sent, ["나중에 보낼 말"])
        self.assertIsNone(c._pend_job)

    def test_escape_cancels_pending_before_hiding(self):
        c, pet = self.chat, self.pet
        fake_open(c)
        self.start_briefing()
        self.type("취소할 말")
        c.send()
        self.type("이어서 치던 말")
        c._esc()
        self.assertIsNone(c.pending)
        self.assertTrue(c.visible)                              # 첫 Esc 는 취소만
        self.assertEqual(self.typed(), "취소할 말\n이어서 치던 말")  # 잃어버리지 않게 입력칸으로
        self.assertEqual(c.pend_lbl.winfo_manager(), "")
        self.end_briefing()
        self.assertFalse(c.send_pending())
        self.assertEqual(pet.sent, [])
        c._esc()
        self.assertFalse(c.visible)                             # 맡아 둔 말이 없으면 예전처럼 창 숨기기
        self.assertFalse(c.cancel_pending())

    def test_click_on_the_pending_line_cancels(self):
        c = self.chat
        self.start_briefing()
        self.type("눌러서 취소")
        c.send()
        self.assertIn("<Button-1>", c.pend_lbl.bind())
        self.assertTrue(c.cancel_pending())
        self.assertEqual(self.typed(), "눌러서 취소")
        self.assertIn("보내지 않았어요", c.sub_lbl.cget("text"))

    def test_enter_on_empty_box_sends_pending_when_free(self):
        c, pet = self.chat, self.pet
        self.start_briefing()
        self.type("먼저 친 말")
        c.send()
        c.send()                                                # 아직 브리핑 중: 빈 칸 Enter 는 아무 일도 없음
        self.assertEqual((pet.sent, c.pending), ([], "먼저 친 말"))
        self.end_briefing()
        self.type("뒤에 친 말")
        c.send()                                                # 맡아 둔 말이 남아 있으면 순서대로 합쳐서
        self.assertEqual(pet.sent, ["먼저 친 말\n뒤에 친 말"])
        self.assertIsNone(c.pending)

    def test_new_chat_and_lost_brain_do_not_send_pending(self):
        c, pet = self.chat, self.pet
        self.start_briefing()
        self.type("새 대화 전에 친 말")
        c.send()
        c.new_chat()
        self.assertIsNone(c.pending)
        self.assertEqual(self.typed(), "새 대화 전에 친 말")       # 새 대화에 저절로 보내지 않고 돌려놓음
        c.send()                                                # 여전히 브리핑 중이면 다시 맡김
        self.assertEqual(c.pending, "새 대화 전에 친 말")
        self.end_briefing()
        pet.brain = None
        self.assertFalse(c.send_pending())
        self.assertEqual(pet.sent, [])
        self.assertEqual(self.typed(), "새 대화 전에 친 말")
        self.assertIn("연결 안 됐어요", c.sub_lbl.cget("text"))

    def test_own_turn_keeps_old_refusal(self):
        c, pet = self.chat, self.pet
        pet.busy = True                                         # 내 질문에 답하는 중 (자동 턴 아님)
        self.type("성급한 말")
        c.send()
        self.assertIsNone(c.pending)
        self.assertEqual(self.typed(), "성급한 말")
        self.assertIn("아직 생각 중이에요", c.sub_lbl.cget("text"))
        self.assertEqual(c.pend_lbl.winfo_manager(), "")


class ChatSystemLineTest(ChatTestBase):
    def kinds(self, m):
        cv = self.chat.cv
        return [(cv.type(i), cv.itemcget(i, "fill")) for i in cv.find_withtag(m["_tag"])]

    def test_reminder_lines_stand_out(self):
        c = self.chat
        fake_open(c, 403)
        plain = c.add("sys", "웹 대화에서 새로 3개를 기억했어요")
        alert = c.add("sys", "알림: 10분 뒤에 '주간회의' 시작해!")
        after = c.add("sys", "그 뒤의 안내")
        self.assertEqual(self.kinds(plain), [("text", chat_ui.SYS)])
        kinds = self.kinds(alert)
        self.assertIn(("text", chat_ui.INK), kinds)             # 본문 글자색
        self.assertIn(("oval", chat_ui.C["accent"]), kinds)     # 앞에 분홍 점
        self.assertIn(("polygon", chat_ui.C["soft"]), kinds)    # 연분홍 바탕
        self.assertEqual(len(kinds), 3)
        x0, y0, x1, y1 = c.cv.bbox(alert["_tag"])
        self.assertGreaterEqual(y0, c.cv.bbox(plain["_tag"])[3])    # 위아래 줄과 겹치지 않음
        self.assertLessEqual(y1, c.cv.bbox(after["_tag"])[1])
        self.assertGreater(x0, 0)
        self.assertLess(x1, 403)
        self.assertFalse(any(m is alert for _, _, m in c.hit))  # 안내 줄은 복사 대상이 아님 (예전 그대로)
        long = c.add("sys", "알림: " + "아주 긴 알림 내용이 여러 줄로 넘어가는 경우 " * 6)
        self.assertLess(c.cv.bbox(long["_tag"])[2], 403)
        boxes = [c.cv.bbox(m["_tag"]) for m in (plain, alert, after, long)]
        y = c.y
        c.redraw(keep_bottom=True)                              # 추가분만 그린 것과 전체를 다시 그린 것이 같음
        self.assertEqual([c.cv.bbox(m["_tag"]) for m in (plain, alert, after, long)], boxes)
        self.assertEqual(c.y, y)

    def test_reminder_above_a_streaming_answer(self):
        c = self.chat
        fake_open(c)
        c.set_thinking(True)
        c.stream_set("답변을 쓰는 중")
        s = c.streaming
        c.system_line("알림: 타이머 끝!")
        self.assertIs(c.msgs[-1], s)
        self.assertLessEqual(c.cv.bbox(c.msgs[-2]["_tag"])[3], s["_y"] + 1)


class ChatDamagedLogTest(unittest.TestCase):
    """대화 기록 파일이 손상돼 있어도 대화창(=펫)이 켜져야 함"""

    def make(self, history):
        pet = StubPet()
        pet.mem.history = history
        chat = chat_ui.ChatWindow(TK, pet)
        self.addCleanup(chat.destroy)
        return chat

    def test_wrong_types_in_history(self):
        c = self.make([
            {"role": "user", "text": "숫자 시각", "t": 1795000000},
            {"role": "assistant", "text": "소수 시각", "t": 12.5},
            {"role": "user", "text": "밀리초 시각", "t": 1795000000123},
            {"role": 3, "text": "역할이 숫자"}, {"role": "assistant", "text": None}, {"role": "user"}, "쓰레기", None, 7,
            ["user", "목록"], {"role": "assistant", "text": "목록 시각", "t": ["x"]},
            {"role": "user", "text": "글자 시각", "t": "어제쯤"}, {"role": "assistant", "text": "사전 시각", "t": {"a": 1}},
            {"role": "user", "text": "너무 큰 숫자", "t": 1e300}, {"role": "assistant", "text": "참 시각", "t": True},
            {"role": "user", "text": "정상", "t": "2026-11-28T09:05:00"}, {"role": "tool", "text": "모르는 역할", "t": ""},
        ])
        self.assertEqual([m["text"] for m in c.msgs], ["숫자 시각", "소수 시각", "밀리초 시각", "목록 시각", "글자 시각",
                                                       "사전 시각", "너무 큰 숫자", "참 시각", "정상", "모르는 역할"])
        by = {m["text"]: m for m in c.msgs}
        self.assertEqual(by["숫자 시각"]["day"], dt.datetime.fromtimestamp(1795000000).date().isoformat())
        self.assertEqual(by["밀리초 시각"]["day"], by["숫자 시각"]["day"])
        self.assertEqual((by["글자 시각"]["t"], by["글자 시각"]["day"]), ("", ""))     # 못 읽는 시각: 시각·날짜 없이
        self.assertEqual((by["목록 시각"]["day"], by["사전 시각"]["day"], by["너무 큰 숫자"]["day"], by["참 시각"]["day"]),
                         ("", "", "", ""))
        self.assertEqual(by["정상"]["day"], "2026-11-28")
        self.assertEqual(c._ts(by["정상"]["t"]), "오전 9:05")
        fake_open(c)                                            # 그려도 죽지 않음
        self.assertTrue(c._ok)
        self.assertTrue(all("_y" in m for m in c.msgs))
        self.assertEqual(c.state(), "withdrawn")

    def test_history_that_is_not_a_list(self):
        for bad in (None, "글", 5, {"a": 1}):
            c = self.make(bad)
            self.assertEqual([m["role"] for m in c.msgs], ["sys"])

    def test_constructor_survives_a_history_that_raises(self):
        class Boom(list):
            def __getitem__(self, k):
                raise RuntimeError("깨진 기록")
        c = self.make(Boom([1, 2]))
        self.assertEqual([m["role"] for m in c.msgs], ["sys"])
        self.assertIn("불러오지 못했어요", c.msgs[0]["text"])

    def test_add_coerces_odd_arguments(self):
        c = self.make([])
        fake_open(c)
        self.assertEqual(c.add("assistant", 123)["text"], "123")
        self.assertEqual(c.add("user", None)["text"], "")
        self.assertEqual(c.add(None, "역할 없음")["role"], "assistant")
        m = c.add("user", "시각이 객체", t=object(), day=5)
        self.assertEqual((m["t"], m["day"]), ("", ""))
        m = c.add("user", "지금")
        self.assertEqual(m["day"], dt.date.today().isoformat())
        self.assertIsInstance(m["t"], dt.datetime)
        self.assertTrue(all("_y" in x for x in c.msgs))


class ChatMacTest(unittest.TestCase):
    """macOS 에서 도는 길: 여기서 실제로 돌려 볼 수는 없으니 sys.platform 을 'darwin' 으로 바꿔 놓고,
    Windows 전용 호출(ctypes.windll)을 건드리면 바로 실패하게 해서 확인"""

    def setUp(self):
        import ctypes

        class NoWindll:
            def __getattr__(self, name):
                raise AssertionError(f"macOS 길에서 ctypes.windll.{name} 을 건드림")
        self.real_sys, self.real_windll = chat_ui.sys, getattr(ctypes, "windll", None)   # 진짜 맥에는 windll 이 아예 없음
        self.real_menu = chat_ui.osapi.MENU_EVENTS
        chat_ui.sys = types.SimpleNamespace(platform="darwin")
        chat_ui.osapi.MENU_EVENTS = ("<Button-2>", "<Button-3>", "<Control-Button-1>")   # osapi 가 맥에서 고르는 값
        ctypes.windll = NoWindll()
        if self.real_windll is None:
            self.addCleanup(lambda: delattr(ctypes, "windll"))
        else:
            self.addCleanup(setattr, ctypes, "windll", self.real_windll)
        self.addCleanup(setattr, chat_ui.osapi, "MENU_EVENTS", self.real_menu)
        self.addCleanup(setattr, chat_ui, "sys", self.real_sys)
        self.errors = []
        TK.report_callback_exception = lambda *info: self.errors.append(info)
        self.addCleanup(lambda: TK.__dict__.pop("report_callback_exception", None))
        self.pet = StubPet(30)
        self.pet.cfg["app"] = {"hotkey": "ctrl+alt+m"}
        self.pet.open_memory = lambda: None
        self.chat = chat_ui.ChatWindow(TK, self.pet)
        self.addCleanup(self.chat.destroy)

    def test_no_windows_only_calls(self):
        c = self.chat
        self.assertNotIn("<FocusIn>", c.entry.bind())           # IME 글꼴 맞추기는 Windows 에만 검
        self.assertIsNone(c._fix_ime())                         # 직접 불러도 아무것도 안 함
        # 맥: Tk 8.6 은 오른쪽 버튼이 Button-2, Tk 9 는 Button-3 → 둘 다 받아야 함 (+ Control+클릭)
        self.assertTrue({"<Button-1>", "<Button-2>", "<Button-3>", "<Control-Button-1>", "<MouseWheel>"} <= set(c.cv.bind()))
        self.assertNotIn("어디서나", c.tip_lbl.cget("text"))      # 전역 단축키는 Windows 에만 있음
        self.assertTrue(c._check)                               # 줄 폭을 줄마다 실제로 재서 확인하는 길
        fake_open(c, 403)
        got = []
        orig = chat_ui.PopupMenu
        chat_ui.PopupMenu = lambda master, items, x, y, scale=1.0: got.append(items)
        try:
            c.handoff_menu()
        finally:
            chat_ui.PopupMenu = orig
        self.assertIn("기억 보기·고치기...", [it[0] for it in got[0]])
        c.add("user", WALL[:1500])
        m = c.add("assistant", WALL)
        for i in [i for i in c.cv.find_withtag(m["_tag"]) if c.cv.itemcget(i, "fill") == chat_ui.INK]:
            for line in c.cv.itemcget(i, "text").split("\n"):
                self.assertLessEqual(c._mfont.measure(line), c._wrapw - 1)      # 1px 여유를 두고 자름
        c.set_thinking(True)
        for i in range(100, 2100, 100):
            c._flush_at = 0
            c.stream_set(LONG[:i])
        self.assertTrue(c.finish_stream(LONG[:2000]))
        c.system_line("알림: 타이머 끝!")
        top = c.cv.yview()[0]
        c._on_wheel(types.SimpleNamespace(delta=3))             # macOS 의 휠 값은 ±1 단위
        c._on_wheel(types.SimpleNamespace(delta=-1))
        self.assertGreaterEqual(c.cv.yview()[0], 0.0)
        self.assertIsNotNone(top)
        c.hide()
        c.toggle()
        c.update()
        self.assertEqual(self.errors, [])
        self.assertEqual(c.state(), "withdrawn")

    def test_placement_stays_inside_any_work_area(self):
        c, pet = self.chat, self.pet
        got = []
        w, h, bar = 420, 600, 28                                # 창 크기와 제목 표시줄 높이 (화면에 뜬 창인 것처럼 흉내)
        c.winfo_width, c.winfo_height = (lambda: w), (lambda: h)
        c.winfo_x, c.winfo_y, c.winfo_rootx, c.winfo_rooty = (lambda: 300), (lambda: 200), (lambda: 300), (lambda: 200 + bar)
        c.geometry = lambda g=None: got.append(g)

        def placed(x, y):
            pet.x, pet.y = float(x), float(y)
            c.place_near_pet()
            return tuple(int(v) for v in got[-1].split("+")[1:3])
        pet.W, pet.H = 200, 360
        # Dock 이 왼쪽, 메뉴 막대가 위에 있는 화면 (아래에는 아무것도 없음)
        pet.L, pet.T, pet.R, pet.B = 70, 25, 1440, 900
        self.assertEqual(placed(80, 900 - 360), (70, 200))      # 왼쪽 아래 구석의 펫: Dock 을 덮지 않음
        x, y = placed(1300, 30)                                 # 오른쪽 위에 매달린 펫
        self.assertEqual((x, y), (1440 - w, 25))                # 메뉴 막대 아래, 화면 안
        x, y = placed(600, 900)                                 # 끌려서 화면 아래로 나간 펫
        self.assertEqual(y + bar + h, 900)                      # 제목 표시줄 몫까지 쳐서 아래 끝에 맞춤
        pet.L, pet.T, pet.R, pet.B = 0, 25, 1440, 830           # Dock 이 아래 (70px)
        x, y = placed(600, 830 - 360)
        self.assertEqual(y, 830 - 100 - h)                      # 평소 자리: 펫 머리 위
        self.assertLessEqual(y + bar + h, 830)
        pet.L, pet.T, pet.R, pet.B = 0, 25, 800, 500            # 창보다 작은 화면: 제목 표시줄이 보이는 쪽으로
        self.assertEqual(placed(300, 140), (190, 25))
        c.winfo_rooty = lambda: 9999                            # 믿을 수 없는 값이 오면 테두리는 없는 셈 침
        pet.L, pet.T, pet.R, pet.B = 0, 0, 1440, 900
        self.assertEqual(placed(600, 900)[1], 900 - h)


# ====================================================================== 날씨
class FakeResponse:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def json(self):
        return self.data


COUNTRIES = {"KR": "대한민국", "KP": "조선민주주의인민공화국", "CN": "중국", "JP": "일본", "US": "미국", "KH": "캄보디아",
             "GB": "영국", "CA": "캐나다", "IN": "인도", "DE": "독일", "CX": "크리스마스섬", "IT": "이탈리아"}


def place(name, lat, lon, cc="KR", fc="PPL", pop=None, admin1=None, admin2=None, admin3=None):
    """Open-Meteo 지명 검색 결과 한 건. 실제 응답과 같은 모양: 값이 없는 칸(인구·행정구역)은 아예 빠져 있음"""
    r = {"id": int(abs(lat * 1000) + abs(lon * 7)), "name": name, "latitude": lat, "longitude": lon, "elevation": 42.0,
         "feature_code": fc, "country_code": cc, "timezone": "Asia/Seoul", "country_id": 1, "country": COUNTRIES[cc]}
    for k, v in (("population", pop), ("admin1", admin1), ("admin2", admin2), ("admin3", admin3)):
        if v is not None:
            r[k] = v
    return r


# 검색 서버가 실제로 돌려준 것("판교": 2026-11-28 응답 그대로)과, 점검에서 확인된 엉뚱한 결과들을 본뜬 것.
# 서버는 한국의 큰 도시보다 북한·중국의 같은 이름이나 인구 없는 마을을 먼저 내놓음
GEO = {
    "판교": [place("P’an’gyo", 39.52104, 127.47498, "KP", admin1="Hamgyŏng-namdo"), place("판교", 41.03333, 127.4, "KP"),
           place("P’an’gyo", 39.61911, 126.75197, "KP", admin1="Hamgyŏng-namdo"),
           place("판교", 38.53504, 126.5248, "KP", admin1="황해북도"), place("판교", 39.20306, 126.33361, "KP", admin1="P’yŏngan-namdo"),
           place("판교리", 37.06843, 126.95815, admin1="경기도", admin2="평택시"),
           place("P’an’gyo", 36.5432, 126.5139, admin1="충청남도", admin2="홍성군", admin3="서부면"),
           place("판교", 42.90687, 130.04283, "KP", admin1="함경북도"),
           place("판교", 35.02537, 127.5036, admin1="전라남도", admin2="순천시", admin3="서면"),
           place("판교", 42.90622, 130.04602, "KP", "PPLL", admin1="함경북도")],
    "용인": [place("용인", 34.53, 126.28, admin1="전라남도", admin2="해남군"), place("용인시", 37.24, 127.18, fc="PPLA2", pop=1_000_000, admin1="경기도")],
    "Yongin": [place("Yongin", 34.53, 126.28, admin1="전라남도")],
    "안양": [place("안양", 36.1, 114.38, "CN", "PPLA2", 5_000_000, "허난성"), place("안양시", 37.39, 126.93, fc="PPLA2", pop=600_000, admin1="경기도")],
    "Anyang": [place("Anyang", 36.1, 114.38, "CN", "PPLA2", 5_000_000, "허난성")],
    "진주": [place("진주", 24.51, 117.65, "CN", "PPLA2", 4_000_000, "푸젠성"), place("진주시", 35.18, 128.11, fc="PPLA2", pop=340_000, admin1="경상남도")],
    "일산": [place("일산", 37.93, 128.31, fc="MT", admin1="강원특별자치도"), place("일산", 37.68, 126.77, admin1="경기도", admin2="고양시")],
    "강남": [place("강남", 35.61, 127.12, admin1="전북특별자치도", admin2="임실군")],
    "광교": [place("광교", 38.9, 125.9, "KP")],
    "한강": [place("한강", 36.3, 126.9, admin1="충청남도", admin2="부여군")],
    "la": [place("La", 12.5, 104.9, "KH")],
    "크리스마스": [place("크리스마스섬", -10.49, 105.63, "CX", "PCLD", 1_500)],
    # 표에 없는 읍·면·섬: 검색으로 찾아야 함 (한국 안의 것을 골라야 함)
    "조치원": [place("조치원", 39.9, 127.5, "KP"), place("조치원읍", 36.6, 127.3, fc="ADM3", pop=43_000, admin1="세종특별자치시"),
            place("조치원", 36.61, 127.29, admin1="세종특별자치시")],
    "장호원": [place("장호원읍", 37.11, 127.63, fc="ADM3", pop=15_000, admin1="경기도", admin2="이천시")],
    "안면": [place("안몐성", 32.9, 119.8, "CN", "ADM1", 80_000_000), place("안면읍", 36.52, 126.34, fc="ADM3", pop=10_500, admin1="충청남도", admin2="태안군")],
    "왜관": [place("와이관", 36.0, 107.88, "CN", "PPLA2", 2_200_000, "간쑤성"), place("왜관", 35.99, 128.4, pop=12_000, admin1="경상북도", admin2="칠곡군")],
    "남면": [place("남면", 38.74, 128.19, "KP", pop=20_000, admin1="강원도"), place("남면", 38.0, 128.0, fc="ADM3", pop=2_700, admin1="강원특별자치도", admin2="인제군"),
           place("남면", 34.76, 127.9, fc="ADM3", pop=5_000, admin1="경상남도", admin2="남해군")],
    # 한국 것은 인구 없는 마을로만 나오고(실제 응답이 흔히 이럼), 이름이 다른 큰 해외 도시가 먼저 나오는 경우
    "정동진": [place("정둥진", 36.07, 120.38, "CN", "PPLA2", 3_700_000, "산둥성"), place("정동진", 37.69, 129.03, admin1="강원특별자치도", admin2="강릉시")],
    # 친 이름 그대로인 해외 큰 도시는 같은 이름의 한국 마을보다 먼저
    "나폴리": [place("나폴리", 34.8, 128.4, admin1="경상남도", admin2="통영시"), place("나폴리", 40.85, 14.27, "IT", "PPLA", 960_000, "캄파니아")],
    # '○○구' 를 이름 그대로 찾았을 때 (실제 응답 모양: 2026-11-29 '강서구'). 구를 뗀 이름으로는 다른 지방의 마을이 나옴
    "달서구": [place("달서구", 35.83, 128.53, admin1="대구광역시", admin2="달서구")],
    "성산": [place("성산", 36.3, 127.9, admin1="충청북도", admin2="영동군")],
    "New York": [place("뉴욕", 40.71427, -74.00597, "US", "PPL", 8_804_190, "뉴욕주"), place("York", 40.87, -97.59, "US", "PPLA2", 7_864, "네브래스카주"),
                 place("New York", 53.08, -0.14, "GB", admin1="잉글랜드")],
    "York": [place("요크", 53.96, -1.08, "GB", "PPLA2", 150_000, "잉글랜드")],
    "Springfield": [place("Springfield", 37.22, -93.3, "US", "PPLA2", 169_000, "미주리주"), place("Springfield", 39.8, -89.64, "US", "PPLA", 116_000, "일리노이")],
    "청학동": [place("청학동", 35.25, 127.72, admin1="경상남도", admin2="하동군"), place("청학봉", 38.6, 128.1, "KP", "MT")],
    # 해외
    "나고야": [place("나고야", 35.18, 136.91, "JP", "PPLA", 2_200_000, "아이치현")],
    "뮌헨": [place("뮌헨", 48.14, 11.58, "DE", "PPLA", 1_400_000, "바이에른")],
    "프놈펜": [place("프놈펜", 11.56, 104.92, "KH", "PPLC", 1_500_000, "프놈펜")],
    "인도": [place("인도", 36.9, 127.3, admin1="충청남도", admin2="천안시"), place("인도", 22.0, 79.0, "IN", "PCLI", 1_300_000_000)],
    "London": [place("London", 42.98, -81.23, "CA", "PPL", 380_000, "온타리오"), place("런던", 51.51, -0.13, "GB", "PPLC", 8_900_000, "잉글랜드")],
    "Smallville": [place("Smallville", 40.1, -90.2, "US", "PPL", 500, "일리노이")],
    "보라카": [place("보라카", 1.0, 2.0, "KH")],
}


class FakeSession:
    """requests.Session 대역: Open-Meteo 세 서버(지명 검색·예보·공기질)의 응답 모양 그대로 돌려줌"""

    def __init__(self):
        self.calls = []
        self.delay = 0.0
        self.error = None
        self.air_error = None       # 공기질 요청만 실패시킬 때
        self.temp = 11.6
        self.pm = (45.2, 22.4)      # PM10, PM2.5
        self.pm_next = (38.4, 20.4)     # 내일 시간별 예측값의 평균 (None 이면 내일 자료가 없는 응답)
        self.uv = 3.2
        self.hourly = True          # False: 시간별 자료가 없는 응답 (예전 모양)
        self.today = None           # 서버가 '오늘'로 보는 날 (None 이면 시계의 오늘)
        self.clock = None           # 서버의 지금 (None 이면 진짜 지금)

    def now(self):
        t = self.clock or dt.datetime.now()
        return dt.datetime.combine(self.today, t.time()) if self.today else t

    @staticmethod
    def hour_values(t):
        """그 시각의 (날씨 코드, 기온, 강수확률): 오후 3시~9시 전에는 비"""
        rain = 15 <= t.hour < 21
        return (61 if rain else 2), 5.4 + t.hour % 12, (80 if rain else 10)

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params or {}), timeout))
        if self.delay:
            time.sleep(self.delay)
        if self.error is not None:
            raise self.error
        now = self.now()
        if "geocoding" in url:
            hits = GEO.get(params["name"]) or GEO.get(params["name"].lower()) or []
            if params.get("countryCode"):
                hits = [r for r in hits if r["country_code"] == params["countryCode"]]
            hits = hits[:params.get("count", 10)]
            return FakeResponse({"results": hits, "generationtime_ms": 0.6} if hits else {"generationtime_ms": 0.3})
        stamp = now.strftime("%Y-%m-%dT%H:") + f"{now.minute // 15 * 15:02d}"
        if "air-quality" in url:
            if self.air_error is not None:
                raise self.air_error
            # 실제 응답 모양(2026-11-29 확인): 오늘 0시부터 forecast_days 일치의 시간별 값
            days = int(params.get("forecast_days", 5)) if self.pm_next else 1
            day = [now.replace(hour=0, minute=0) + dt.timedelta(hours=h) for h in range(24 * days)]
            wave = [(-6, -2, 2, 6)[t.hour % 4] for t in day]        # 시간마다 오르내리되 하루 평균은 그대로
            return FakeResponse({
                "latitude": params["latitude"], "longitude": params["longitude"], "timezone": "Asia/Seoul",
                "current_units": {"time": "iso8601", "interval": "seconds", "pm10": "μg/m³", "pm2_5": "μg/m³", "uv_index": ""},
                "current": {"time": stamp[:14] + "00", "interval": 3600, "pm10": self.pm[0], "pm2_5": self.pm[1], "uv_index": self.uv},
                "hourly": {"time": [t.strftime("%Y-%m-%dT%H:00") for t in day],
                           "pm10": [None if v is None else v + w for t, w in zip(day, wave)
                                    for v in [(self.pm if t.date() == now.date() else self.pm_next)[0]]],
                           "pm2_5": [None if v is None else v + w / 2 for t, w in zip(day, wave)
                                     for v in [(self.pm if t.date() == now.date() else self.pm_next)[1]]],
                           "uv_index": [round(max(0.0, (5.6 if t.date() == now.date() else 4.6) - abs(t.hour - 12) * 0.9), 2)
                                        for t in day]}})
        days = [(now.date() + dt.timedelta(days=i)).isoformat() for i in range(4)]
        data = {
            "latitude": params["latitude"], "longitude": params["longitude"], "timezone": "Asia/Seoul",
            "current": {"time": stamp, "interval": 900, "temperature_2m": self.temp,
                        "apparent_temperature": 9.4, "relative_humidity_2m": 41, "weather_code": 2,
                        "wind_speed_10m": 7.9, "precipitation": 0.0},
            "daily": {"time": days, "weather_code": [2, 61, 3, 71], "temperature_2m_max": [13.2, 9.8, 4.4, -0.2],
                      "temperature_2m_min": [5.6, 3.1, -2.5, -6.7], "precipitation_probability_max": [0, 80, None, 45],
                      "precipitation_sum": [0.0, 6.2, 0.0, 1.1]}}
        if self.hourly and params.get("hourly"):
            hours = [now.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=i)
                     for i in range(int(params.get("forecast_hours", 96)))]
            vals = [self.hour_values(t) for t in hours]
            data["hourly"] = {"time": [t.strftime("%Y-%m-%dT%H:00") for t in hours], "weather_code": [v[0] for v in vals],
                              "temperature_2m": [v[1] for v in vals], "precipitation_probability": [v[2] for v in vals]}
        return FakeResponse(data)

    def kinds(self):
        return ["geo" + ("KR:" if p.get("countryCode") == "KR" else ":") + p["name"] if "geocoding" in u
                else "air" if "air-quality" in u else "forecast" for u, p, _ in self.calls]


def cells(*hours, mark_from=None):
    """가짜 서버 값으로 만든 시간대별 칸들 (mark_from 시각의 칸 앞에 '내일' 표시)"""
    out = []
    for h in hours:
        code, temp, prob = FakeSession.hour_values(dt.datetime(2026, 1, 1, h))
        out.append(("내일 " if h == mark_from else "") + f"{h}시 {weather.CODES[code]} {temp:.0f}° {prob}%")
    return " · ".join(out)


class WeatherTest(unittest.TestCase):
    def setUp(self):
        self.net = FakeSession()
        weather._session = self.net
        for d in (weather._geo, weather._cache, weather._failed, weather._fetching, weather._city_locks, weather._hourly):
            d.clear()

    def tearDown(self):
        self.wait_idle()
        weather._session = None

    def wait_idle(self, sec=3):
        end = time.time() + sec
        while weather._fetching and time.time() < end:
            time.sleep(0.01)
        self.assertFalse(weather._fetching)

    def set_clock(self, when):
        """weather 모듈이 보는 시계와 가짜 서버의 시계를 바꿈 (테스트가 끝나면 되돌림)"""
        if weather.dt is dt:
            self.addCleanup(setattr, weather, "dt", dt)
        weather.dt = types.SimpleNamespace(datetime=types.SimpleNamespace(now=lambda: when),
                                           timedelta=dt.timedelta, date=dt.date)
        self.net.clock, self.net.today = when, None

    def test_wants_weather(self):
        for s in ("오늘 비 와?", "우산 챙길까", "내일 추워?", "부산 날씨", "비가 올까?", "눈이 와요", "오늘 비 안 와?",
                  "내일 비온대", "밖에 눈 내려?", "너무 덥다", "밖에 춥네", "추워서 못 나가겠어", "오늘 기온 몇 도야",
                  "미세먼지 어때", "주말에 눈 올까", "오늘 비오나", "더운데 반팔 입을까", "내일 쌀쌀해?",
                  "초미세먼지 심해?", "오늘 공기질 어때", "대기질 나빠?", "황사 와?", "자외선 강해?"):
            self.assertTrue(weather.wants_weather(s), s)
        for s in ("회의 준비 오늘까지 해야 해", "발표 준비와 자료 정리 도와줘", "소비와 저축 비율 알려줘", "덥석 물었다를 영어로",
                  "장비 올려놓을 선반 추천", "대비 올바른 표현이야?", "비올라 연주곡 추천해줘", "이 코드 리뷰해줘",
                  "내일 일정 알려줘", "준비 오래 걸려?", "", "수비와 공격", "마스크 주문해줘", "선크림 추천"):
            self.assertFalse(weather.wants_weather(s), s)

    def test_wants_weather_everyday_endings(self):
        # 반말·존댓말 말끝, 붙여 쓴 말: 예전 판이 잡던 것을 놓치면 안 됨
        for s in ("밖에 춥냐?", "오늘 춥냐", "내일 춥대?", "오늘 많이 춥죠?", "밖에 덥냐", "오늘 덥죠?", "내일도 덥대?",
                  "춥긴 해?", "밖에 춥던데 뭐 입지", "많이 춥습니까?", "지금 비 오죠?", "밖에 비 오잖아", "밖에 눈 오잖아",
                  "비 오기 전에 빨래 걷어야 하나", "오늘 비 오긴 한대?", "내일비와?", "지금비와?", "밖에비와?", "오늘눈와?",
                  "비 오죠?", "눈은 오는데 안 쌓여", "비 언제 와?", "비 계속 와?", "어제 비 왔다며", "비 내렸어?",
                  "비 오후에 온대?", "비 올려나", "아침비와서 늦었어", "무덥네"):
            self.assertTrue(weather.wants_weather(s), s)
        # 말끝을 넓힌 대신 날씨가 아닌 말은 골라서 뺌
        for s in ("눈 오른쪽이 아파", "눈 오래 감고 있었어", "눈이 오른쪽만 충혈됐어", "오늘 비올라 레슨 있어", "방을 덥히는 법",
                  "물을 덥혀", "덥수룩한 수염 정리", "덥썩 잡았다", "내일비용 정산해줘", "오늘눈치 보여", "비와이 노래 추천",
                  "오늘 준비 와줘", "지금 준비 올려줘", "눈 올려봐", "눈 올려다보는 사진", "눈 오타 고쳐줘", "준비 왔어",
                  "내일 비행기 몇 시야", "주말비용 얼마야", "지금 비밀번호 바꿔줘", "눈이 아파", "비타민 추천"):
            self.assertFalse(weather.wants_weather(s), s)
        self.assertEqual(weather.context_for("눈 오른쪽이 아파", "서울"), "")
        self.assertEqual(self.net.calls, [])
        self.assertIn("\n서울 현재:", weather.context_for("밖에 춥냐?", "서울"))
        self.assertIn("\n서울 현재:", weather.context_for("내일비와?", "서울"))

    def test_pick_city(self):
        for s in ("오늘 날씨 어때?", "내일은 날씨가 어때", "주말에 날씨 어때?", "오늘은 날씨 좋네", "오후에 날씨 괜찮아?",
                  "밖에 날씨 어때", "요즘 날씨 왜 이래", "이번 주말 날씨 알려줘", "바깥 날씨 어때", "지금 날씨", "현재 날씨는?",
                  "요새 날씨 이상해", "저녁엔 날씨 풀려?", "밤에 날씨 추워?", "내일도 날씨 좋아?", "좋은 날씨네", "우산 챙길까",
                  "오늘 비 와?", "고양이 우산 귀엽다", "고양이는 추워해", "양산 챙길까? 더워", "양산도 챙길까? 더워",
                  "진주도 예쁘고 우산도 예쁘다", "이번주 날씨", "등산 날씨 괜찮아?", "크리스마스 날씨 어떨까", "생일 날씨",
                  "분당 100타는 추워서 무리", "동작이 굼떠서 춥다", "양주 한잔하기엔 덥다", "공주 옷 입히기엔 추워",
                  "이제 날씨 풀렸네", "드디어 날씨 풀렸다", "축구 날씨 괜찮아?", "가나다라마바사아자차카타 날씨"):
            self.assertEqual(weather.pick_city(s, "서울"), "서울", s)
        # 영문 이름은 길이 제한 없이, 여러 낱말도 통째로 (예전: Springfield → pringfield, New York → York)
        for s, want in (("New York 날씨", "New York"), ("Springfield 날씨 어때", "Springfield"), ("오늘 San Francisco 날씨", "San Francisco"),
                        ("St. Louis 날씨 알려줘", "St. Louis"), ("Tokyo 날씨", "Tokyo"), ("LA날씨", "LA"), ("Los Angeles의 내일 날씨", "Los Angeles"),
                        ("Seoul은 날씨 어때", "Seoul"), ("New York은 날씨가 어때", "New York"), ("LA는 날씨 좋아?", "LA")):
            self.assertEqual(weather.pick_city(s, "대전"), want, s)
        for s, want in (("부산 날씨", "부산"), ("부산은 날씨가 어때", "부산"), ("부산 내일 날씨", "부산"),
                        ("제주도 날씨 알려줘", "제주도"), ("도쿄는 날씨 어때?", "도쿄"), ("대구의 오늘 날씨", "대구"),
                        ("하와이 날씨", "하와이"), ("하와이는 날씨 어때", "하와이"), ("인도 날씨", "인도"),
                        ("대만 날씨 어때", "대만"), ("부산 비 와?", "부산"), ("제주도에 내일 눈 와?", "제주"),
                        ("부산에서도 비 와?", "부산"), ("광주광역시 우산 필요해?", "광주광역시"),
                        ("내일 부산에 우산 필요해?", "부산"), ("서울 주말 날씨", "서울"), ("London 날씨", "London"),
                        ("양산 날씨 어때", "양산"), ("판교 날씨", "판교"), ("판교는 날씨 어때", "판교"), ("판교 비 와?", "판교"),
                        ("강남구 날씨", "강남구"), ("홍대 갈 건데 우산 챙길까", "홍대"), ("해운대에 비 와?", "해운대"),
                        ("오산 날씨", "오산"), ("공주 날씨 어때", "공주"), ("동작구 날씨", "동작구"), ("LA 날씨", "LA"),
                        ("괌은 날씨 어때", "괌"), ("횡성 날씨", "횡성"), ("일산은 오늘 날씨 어때", "일산")):
            self.assertEqual(weather.pick_city(s, "대전"), want, s)
        self.assertEqual(weather._candidates("보라카이 날씨"), ["보라카이"])       # 아는 곳은 그대로
        self.assertEqual(weather._candidates("청학동이 날씨 좋대"), ["청학동", "청학동이"])
        self.assertEqual(weather._candidates("코타키나발루이 날씨"), ["코타키나발루", "코타키나발루이"])
        self.assertEqual(self.net.calls, [])

    def test_pick_city_compound_time_words(self):
        # 붙여 쓴 때·꾸미는 말은 지역 이름이 아님 → 기본 지역
        for s in ("오늘밤 날씨 어때", "오늘저녁 날씨", "내일아침 날씨 어때?", "내일오전 날씨", "내일오후 날씨", "이번주말 날씨 어때",
                  "다음주말 날씨", "오늘같은 날씨에 뭐 입지", "요즘같은 날씨엔 뭐 먹지", "오늘같이 날씨 좋은 날", "거긴 날씨 어때",
                  "여긴 날씨 좋아", "퇴근할때 날씨 어때", "점심때 날씨", "퇴근시간 날씨 어때", "오늘밤엔 날씨 어때",
                  "내일아침에는 날씨 추워?", "내일쯤 날씨 풀려?", "내일부터 날씨 풀린대", "오늘따라 날씨가 좋네",
                  "요즘들어 날씨가 이상해", "주말동안 날씨", "오늘내일 날씨", "같은 날씨"):
            self.assertEqual(weather._candidates(s), [], s)
            self.assertEqual(weather.pick_city(s, "서울"), "서울", s)
        for s, want in (("부산 오늘밤 날씨", "부산"), ("오늘밤 부산 날씨", "부산"), ("부산여행 날씨 어때", "부산"),
                        ("제주주말 날씨", "제주"), ("서울지역 날씨", "서울"), ("도쿄처럼 날씨 좋으면", "도쿄"),
                        ("런던같은 날씨", "런던"), ("화성탐사 날씨 어때", "화성탐사"), ("모레아 날씨", "모레아"),
                        ("두바이는 날씨 어때", "두바이"), ("제주도는 날씨 어때", "제주도"), ("뉴욕은 날씨가 어때", "뉴욕"),
                        ("판교여행 날씨", "판교")):
            self.assertEqual(weather.pick_city(s, "대전"), want, s)
        out = weather.context_for("오늘밤 날씨 어때", "서울")      # 헛된 지명 검색도, '못 찾음' 안내도 없음
        self.assertTrue(out.startswith("날씨 정보 (실제 기상 데이터):\n서울 현재:"), out)
        self.assertEqual(self.net.kinds(), ["forecast"])

    def test_fetch_format_and_timeouts(self):
        out = weather.fetch("서울")
        lines = out.splitlines()
        self.assertEqual(lines[0], "서울 현재: 구름 조금 12°C (체감 9°C), 습도 41%, 바람 8km/h")
        wd = weather.WD[dt.date.today().weekday()]
        self.assertEqual(lines[1], f"오늘({wd}): 구름 조금, 최저 6° / 최고 13°, 강수확률 0%")
        self.assertTrue(lines[2].startswith("내일("))
        self.assertIn("약한 비", lines[2])
        self.assertIn("강수확률 80%", lines[2])
        self.assertIn("강수확률 0%", lines[3])                    # 값이 비어 오면 0
        self.assertIn("최저 -7° / 최고 0°", lines[4])             # -0 이 아니라 0
        self.assertRegex(lines[5], r"^\(출처: Open-Meteo, \d\d:\d\d 기준\)$")
        self.assertEqual(len(lines), 6)                         # 시간대별·미세먼지 줄은 fetch 글에 넣지 않음
        self.assertEqual(briefing.weather_today(out), "구름 조금 6°~13°, 강수 0%")
        self.assertEqual(self.net.kinds(), ["forecast"])        # 아는 도시는 지명 검색 없이 예보 한 번
        self.assertTrue(all(t == (3, 4) for _, _, t in self.net.calls))
        p = self.net.calls[0][1]
        self.assertEqual((p["latitude"], p["longitude"]), (37.57, 126.98))
        self.assertEqual((p["hourly"], p["forecast_hours"]), ("weather_code,temperature_2m,precipitation_probability", 48))

    def test_cache_per_hour_and_geocode_for_life(self):
        a = weather.fetch("서울")
        self.assertIs(weather.fetch("서울"), a)
        self.assertEqual(len(self.net.calls), 1)
        weather._cache.clear()                                  # 시간이 한참 지남: 예보만 다시
        weather.fetch("서울")
        self.assertEqual(self.net.kinds(), ["forecast", "forecast"])
        self.assertIn("조치원(세종특별자치시 조치원읍) 현재:", weather.fetch("조치원"))
        weather._cache.clear()
        weather.fetch("조치원")                                    # 검색으로 찾은 좌표는 켜져 있는 동안 기억
        self.assertEqual(self.net.kinds()[2:], ["geoKR:조치원", "forecast", "forecast"])
        self.assertIsNone(weather.fetch("없는곳"))
        self.assertIsNone(weather.fetch("없는곳"))                # 못 찾은 것도 기억
        self.assertEqual(self.net.kinds()[5:], ["geoKR:없는곳", "geo:없는곳"])    # 한국 안에서 한 번, 전 세계에서 한 번
        self.assertIsNone(weather.geocode("없는곳"))
        n = len(self.net.calls)
        self.assertEqual(weather.geocode("대구")["latitude"], 35.87)      # '구' 로 끝나도 도시 이름 그대로 찾음
        self.assertEqual(weather.geocode("부산광역시")["latitude"], 35.18)
        self.assertEqual(weather.geocode("제주도")["latitude"], 33.5)
        self.assertEqual(weather.geocode("수원시")["longitude"], 127.03)
        self.assertEqual(len(self.net.calls), n)

    def test_korean_places_resolve_inside_south_korea(self):
        # 점검에서 엉뚱한 곳으로 갔던 이름들(용인→전남 마을, 안양·진주→중국, 판교·광교→북한, 일산→강원도 산, 강남→전북 마을)을
        # 포함해 시·군·구·동네 이름 50여 개: 기대 좌표는 여기 따로 적은 것 (시청·역 근처, 0.15도 ≈ 15km 안이면 통과)
        known = {"서울": (37.57, 126.98), "부산": (35.18, 129.08), "인천": (37.46, 126.71), "대구": (35.87, 128.6),
                 "대전": (36.35, 127.38), "광주": (35.16, 126.85), "울산": (35.54, 129.31), "세종": (36.48, 127.29),
                 "수원": (37.26, 127.03), "성남": (37.42, 127.13), "고양": (37.66, 126.83), "용인": (37.24, 127.18),
                 "안양": (37.39, 126.95), "진주": (35.18, 128.11), "김해": (35.23, 128.89), "창원": (35.23, 128.68),
                 "청주": (36.64, 127.49), "전주": (35.82, 127.15), "천안": (36.82, 127.11), "제주": (33.5, 126.53),
                 "서귀포": (33.25, 126.56), "포항": (36.02, 129.34), "경주": (35.86, 129.22), "강릉": (37.75, 128.88),
                 "속초": (38.21, 128.59), "춘천": (37.88, 127.73), "여수": (34.76, 127.66), "목포": (34.81, 126.39),
                 "평택": (36.99, 127.11), "파주": (37.76, 126.78), "김포": (37.62, 126.72), "가평": (37.83, 127.51),
                 "양평": (37.49, 127.49), "판교": (37.39, 127.11), "분당": (37.38, 127.12), "광교": (37.29, 127.05),
                 "일산": (37.66, 126.77), "강남": (37.5, 127.03), "잠실": (37.51, 127.1), "여의도": (37.52, 126.92),
                 "홍대": (37.56, 126.92), "송도": (37.39, 126.65), "동탄": (37.2, 127.07), "해운대": (35.16, 129.16),
                 "한강": (37.52, 126.96), "수원시": (37.26, 127.03), "강남구": (37.5, 127.03), "제주도": (33.5, 126.53),
                 "부산광역시": (35.18, 129.08), "해운대구": (35.16, 129.16), "세종특별자치시": (36.48, 127.29)}
        known.update({"횡성": (37.49, 127.98), "횡성군": (37.49, 127.98), "영월": (37.18, 128.46), "장수": (35.65, 127.52),
                      "청양": (36.46, 126.8), "예산군": (36.68, 126.85), "청도": (35.65, 128.73), "가평읍": (37.83, 127.51),
                      "고성": (34.97, 128.32), "고성군": (34.97, 128.32), "강원 고성": (38.38, 128.47),
                      "경기 광주": (37.43, 127.26), "광주시": (37.43, 127.26), "애월읍": (33.46, 126.33), "울릉군": (37.48, 130.91)})
        # 한국 것이 인구 없는 마을로만 나와도(정동진) 이름이 다른 중국 대도시보다 먼저. 같은 이름이 여럿이면(남면) 큰 쪽
        searched = {"조치원": (36.6, 127.3), "장호원": (37.11, 127.63), "안면": (36.52, 126.34), "안면도": (36.52, 126.34),
                    "왜관": (35.99, 128.4), "남면": (34.76, 127.9), "정동진": (37.69, 129.03), "달서구": (35.83, 128.53)}
        self.assertGreaterEqual(len(known) + len(searched), 40)
        for name, (lat, lon) in known.items():
            r = weather.geocode(name)
            self.assertIsNotNone(r, name)
            self.assertLess(abs(r["latitude"] - lat) + abs(r["longitude"] - lon), 0.15, name)
        self.assertEqual(self.net.calls, [])                    # 표에 있는 곳은 (엉뚱한 답을 주는) 검색을 아예 안 씀
        for name, (lat, lon) in searched.items():
            r = weather.geocode(name)
            self.assertIsNotNone(r, name)
            self.assertEqual(r["country_code"], "KR", name)
            self.assertLess(abs(r["latitude"] - lat) + abs(r["longitude"] - lon), 0.15, name)
        for name in list(known) + list(searched):
            r = weather.geocode(name)
            self.assertTrue(33.0 <= r["latitude"] <= 38.7 and 124.5 <= r["longitude"] <= 131.9, name)    # 남한 안
        kinds = self.net.kinds()
        self.assertEqual(kinds.count("geoKR:안면"), 2)             # '안면' 한 번 + '안면도'가 없어 '안면'으로 한 번
        # 인구가 적힌 읍·면은 한국 안 검색 한 번으로 끝남. 인구 없는 마을뿐이면 해외의 유명한 곳인지 한 번 더 봄
        self.assertEqual([k for k in kinds if not k.startswith("geoKR:")], ["geo:정동진", "geo:달서구"])

    def test_every_city_and_county_is_built_in(self):
        # 검색 서버는 군 이름을 잘 모름 (실제 응답: '청도' → 홍천의 마을과 전남의 섬). 그래서 시·군은 모두 표에서 찾음.
        # 좌표는 그 도의 범위 (위도 최소·최대, 경도 최소·최대) 안에 있어야 함: 표를 잘못 친 것을 걸러냄
        areas = {
            "경기": ((36.9, 38.3, 126.3, 127.9), "수원 성남 고양 용인 부천 안산 안양 남양주 화성 평택 의정부 시흥 파주 광명 김포 군포 "
                                                 "광주시 이천 양주 오산 구리 안성 포천 의왕 하남 여주 동두천 과천 양평 가평 연천 강화"),
            "강원": ((37.0, 38.65, 127.05, 129.4), "춘천 원주 강릉 동해 태백 속초 삼척 홍천 횡성 영월 평창 정선 철원 화천 양구 인제 양양"),
            "충북": ((36.0, 37.3, 127.25, 128.7), "청주 충주 제천 보은 옥천 영동 증평 진천 괴산 음성 단양"),
            "충남": ((35.95, 37.1, 125.9, 127.65), "천안 공주 보령 아산 서산 논산 계룡 당진 금산 부여 서천 청양 홍성 예산 태안"),
            "전북": ((35.3, 36.2, 126.35, 127.95), "전주 군산 익산 정읍 남원 김제 완주 진안 무주 장수 임실 순창 고창 부안"),
            "전남": ((33.9, 35.55, 125.0, 127.95), "목포 여수 순천 나주 광양 담양 곡성 구례 고흥 보성 화순 장흥 강진 해남 영암 무안 "
                                                   "함평 영광 장성 완도 진도 신안"),
            "경북": ((35.55, 37.6, 127.75, 131.0), "포항 경주 김천 안동 구미 영주 영천 상주 문경 경산 의성 청송 영양 영덕 청도 고령 "
                                                   "성주 칠곡 예천 봉화 울진 울릉 군위"),
            "경남": ((34.45, 35.95, 127.55, 129.35), "창원 진주 통영 사천 김해 밀양 거제 양산 의령 함안 창녕 고성 남해 하동 산청 함양 "
                                                     "거창 합천"),
            "광역시": ((33.1, 37.8, 126.1, 129.5), "서울 부산 대구 인천 광주 대전 울산 세종 제주 서귀포 달성 울주 기장")}
        names = [n for _, row in areas.values() for n in row.split()]
        self.assertEqual(len(names), len(set(names)))
        self.assertGreaterEqual(len(names), 160)
        for area, ((lat0, lat1, lon0, lon1), row) in areas.items():
            for name in row.split():
                r = weather.geocode(name)
                self.assertIsNotNone(r, name)
                self.assertTrue(lat0 <= r["latitude"] <= lat1 and lon0 <= r["longitude"] <= lon1, (area, name, r))
                for full in (name + "군", name + "시"):          # 어느 쪽으로 불러도 같은 곳 ('광주시'·'고성군'은 따로 있음)
                    if not name.endswith("시") and full not in ("광주시", "고성시", "달성시", "울주시", "기장시", "영동시"):
                        self.assertEqual(weather.geocode(full)["latitude"], r["latitude"], full)
        r = weather.geocode("강원 고성")
        self.assertTrue(38.2 <= r["latitude"] <= 38.6 and 128.3 <= r["longitude"] <= 128.6, r)
        self.assertEqual(self.net.calls, [])

    def test_district_names_are_not_taken_for_another_place(self):
        # 검토에서 나온 것: '부산 강서구' → 서울 강서구, '성산구' → 제주 성산읍, '대전 서구' → 인천 서구
        self.assertIsNone(weather._place("성산구"))               # 표의 성산은 서귀포시 성산읍
        self.assertIsNone(weather._place("판교동"))
        self.assertIsNone(weather._place("강남시"))
        self.assertIsNone(weather._place("수원구"))
        self.assertIsNone(weather._place("가평면"))
        for name, lat in (("강남구", 37.5), ("해운대구", 35.16), ("기장군", 35.24), ("성산읍", 33.44), ("애월읍", 33.46),
                          ("달성군", 35.77), ("가평군", 37.83), ("가평읍", 37.83), ("제주도", 33.5), ("도쿄도", 35.68)):
            self.assertEqual(weather._place(name)[0], lat, name)
        for q, want in (("부산 강서구 날씨 알려줘", "부산"), ("창원 성산구 날씨", "창원"), ("대전 서구 날씨 어때", "대전"),
                        ("인천 서구 날씨", "인천"), ("서울 중구 날씨", "서울"), ("부산광역시 강서구 날씨", "부산광역시"),
                        ("수원시 영통구 날씨", "수원시"), ("서울 강남구 역삼동 날씨", "강남구"), ("도쿄 신주쿠구 날씨", "도쿄"),
                        ("부산 송도 날씨", "부산"), ("홍천 서면 날씨", "홍천"), ("부산의 강서구 날씨", "부산"),
                        ("제주 월정리 날씨", "제주"), ("평창군 대관령면 날씨", "평창군"), ("강남 테헤란로 날씨", "강남"),
                        ("상하이 푸동 날씨", "상하이"),
                        # 구·동이 아닌 모르는 이름은 따로 있는 곳일 수 있으니 그대로 찾아봄
                        ("제주 우도 날씨", "우도"), ("대만 타이중 날씨", "타이중"), ("도쿄 요코하마 날씨", "요코하마"),
                        # 그 시에 있는 곳이 맞으면 그대로
                        ("부산 해운대구 날씨", "해운대구"), ("서울 강서구 날씨", "강서구"), ("성남 판교 날씨", "판교"),
                        ("부산 서면 날씨", "서면"), ("제주 성산 날씨", "성산"), ("창원 마산 날씨", "마산"),
                        ("경기도 일산 날씨", "일산"), ("대구 수성구 날씨", "수성구"), ("인천 송도 날씨", "송도"),
                        ("성남시 분당구 날씨", "분당구"), ("부산 기장군 날씨", "기장군"), ("서울 부산 날씨", "부산"),
                        ("강원도 속초 날씨", "속초"), ("전남 광주 날씨", "광주"), ("경남 고성 날씨", "고성"),
                        # 도 이름으로 갈리는 곳
                        ("경기도 광주 날씨", "경기 광주"), ("경기 광주시 날씨 어때", "경기 광주"), ("경기 광주 비 와?", "경기 광주"),
                        ("강원도 고성 날씨", "강원 고성"), ("강원 고성군 날씨", "강원 고성"), ("강원특별자치도 고성 날씨", "강원 고성"),
                        # 앞말이 지역이 아니면 그대로
                        ("오늘 강남구 날씨", "강남구"), ("우리 해운대구 날씨", "해운대구"), ("성산구 날씨", "성산구")):
            self.assertEqual(weather.pick_city(q, "세종"), want, q)
        for q in ("서구 날씨 어때", "중구 날씨", "북구는 날씨 어때"):         # 여러 시에 있는 이름: 기본 지역의 날씨로
            self.assertEqual(weather._candidates(q), [], q)
        self.assertEqual(self.net.calls, [])
        for q, head in (("부산 강서구 날씨 알려줘", "부산 현재: "), ("창원 성산구 날씨", "창원 현재: "),
                        ("대전 서구 날씨 어때", "대전 현재: "), ("경기도 광주 날씨", "경기 광주(경기도 광주시) 현재: "),
                        ("강원도 고성 날씨", "강원 고성(강원 고성군) 현재: "), ("고성 날씨", "고성(경남 고성군) 현재: "),
                        ("서구 날씨 어때", "세종 현재: "), ("서울 강서구 날씨", "강서구(서울 강서구) 현재: "),
                        ("달서구 날씨", "달서구(대구광역시) 현재: ")):
            out = weather.context_for(q, "세종").splitlines()
            self.assertTrue(out[1].startswith(head), (q, out[1]))
        self.assertEqual([k for k in self.net.kinds() if k != "forecast"], ["geoKR:달서구", "geo:달서구"])
        n = len(self.net.calls)
        out = weather.context_for("성산구 날씨", "세종")           # 못 찾으면 구를 뗀 이름(다른 지방의 성산 마을)으로 넘어가지 않음
        self.assertIn("'성산구' 지역은 찾지 못해서 기본 지역인 세종 날씨를 대신 가져옴", out)
        self.assertEqual(self.net.kinds()[n:], ["geoKR:성산구", "geo:성산구"])

    def test_foreign_places(self):
        known = {"도쿄": (35.68, 139.69), "오사카": (34.69, 135.5), "뉴욕": (40.71, -74.01), "런던": (51.51, -0.13),
                 "파리": (48.86, 2.35), "하와이": (21.31, -157.86), "방콕": (13.76, 100.5), "다낭": (16.05, 108.21),
                 "LA": (34.05, -118.24), "시드니": (-33.87, 151.21), "대만": (25.03, 121.57), "보라카이": (11.97, 121.92)}
        for name, (lat, lon) in known.items():
            r = weather.geocode(name)
            self.assertLess(abs(r["latitude"] - lat) + abs(r["longitude"] - lon), 0.3, name)
        self.assertEqual(self.net.calls, [])
        # '나폴리'·'인도'는 같은 이름의 한국 마을보다 그 이름 그대로인 해외 큰 도시·나라가 먼저
        searched = {"나고야": (35.18, 136.91), "뮌헨": (48.14, 11.58), "프놈펜": (11.56, 104.92), "나폴리": (40.85, 14.27),
                    "New York": (40.71, -74.01), "Springfield": (37.22, -93.3), "London": (51.51, -0.13), "인도": (22.0, 79.0)}
        for name, (lat, lon) in searched.items():
            r = weather.geocode(name)
            self.assertIsNotNone(r, name)
            self.assertLess(abs(r["latitude"] - lat) + abs(r["longitude"] - lon), 0.3, name)
        self.assertGreaterEqual(len(known) + len(searched), 10)
        self.assertEqual(self.net.kinds()[:2], ["geoKR:나고야", "geo:나고야"])     # 한국에 없으면 전 세계에서 한 번 더
        self.assertEqual(self.net.kinds()[-3:], ["geo:London", "geoKR:인도", "geo:인도"])  # 영문 이름은 한국 먼저 찾지 않음

    def test_tiny_or_unknown_places_are_not_confirmed(self):
        self.assertIsNone(weather.geocode("Smallville"))        # 인구 500명 마을: 같은 이름의 엉뚱한 곳일 가능성이 큼
        self.assertIsNone(weather.geocode("없는곳"))
        self.assertIsNone(weather.geocode("보라카"))             # 한국 밖의 인구 없는 마을
        self.assertIsNone(weather.geocode(""))
        r = weather.geocode("청학동")                            # 한국 안의 작은 마을은 인정하되 (산보다 마을 먼저) 어디인지 밝힘
        self.assertEqual((r["latitude"], r["label"]), (35.25, "경상남도 하동군"))
        out = weather.context_for("Smallville 날씨 어때", "서울")
        self.assertIn("'Smallville' 지역은 찾지 못해서 기본 지역인 서울 날씨를 대신 가져옴", out)
        n = len(self.net.calls)
        out = weather.context_for("크리스마스 날씨 어떨까", "서울")    # 날 이름은 지역이 아님 (예전: 크리스마스섬 26°C)
        self.assertTrue(out.startswith("날씨 정보 (실제 기상 데이터):\n서울 현재:"), out)
        self.assertEqual(len(self.net.calls), n)

    def test_place_used_is_named_when_it_differs(self):
        for typed, head in (("서울", "서울 현재: "), ("제주도", "제주도 현재: "), ("용인", "용인 현재: "), ("수원시", "수원시 현재: "),
                            ("판교", "판교(경기도 성남시) 현재: "), ("일산", "일산(경기도 고양시) 현재: "),
                            ("강남구", "강남구(서울 강남구) 현재: "), ("광주시", "광주시(경기도 광주시) 현재: "),
                            ("하와이", "하와이(호놀룰루) 현재: "), ("대만", "대만(타이베이) 현재: "), ("도쿄", "도쿄 현재: "),
                            ("LA", "LA(로스앤젤레스) 현재: "), ("횡성", "횡성 현재: "), ("횡성군", "횡성군 현재: "),
                            ("고성", "고성(경남 고성군) 현재: "), ("강원 고성", "강원 고성(강원 고성군) 현재: "),
                            ("영동", "영동(충북 영동군) 현재: "), ("분당구", "분당구(경기도 성남시 분당구) 현재: "),
                            ("조치원", "조치원(세종특별자치시 조치원읍) 현재: "), ("남면", "남면(경상남도 남해군) 현재: "),
                            ("왜관", "왜관(경상북도 칠곡군) 현재: "), ("정동진", "정동진(강원특별자치도 강릉시) 현재: "),
                            ("나폴리", "나폴리(이탈리아 캄파니아) 현재: "), ("New York", "New York(미국 뉴욕주 뉴욕) 현재: "),
                            ("청학동", "청학동(경상남도 하동군) 현재: "), ("나고야", "나고야(일본 아이치현) 현재: "),
                            ("London", "London(영국 잉글랜드 런던) 현재: "), ("인도", "인도 현재: ")):
            out = weather.fetch(typed)
            self.assertTrue(out.startswith(head), (typed, out.splitlines()[0]))
            self.assertEqual(briefing.weather_today(out), "구름 조금 6°~13°, 강수 0%")
        out = weather.context_for("판교 날씨 어때?", "서울")
        self.assertTrue(out.startswith("날씨 정보 (실제 기상 데이터):\n판교(경기도 성남시) 현재: 구름 조금 12°C"), out)
        p = [p for u, p, _ in self.net.calls if "forecast" in u and p["latitude"] == 37.39 and p["longitude"] == 127.11]
        self.assertEqual(len(p), 1)                             # 성남 판교의 좌표로 예보를 받음

    def test_hourly_line_only_when_asked(self):
        self.set_clock(dt.datetime(2026, 11, 28, 14, 20))
        title = "시간대별(날씨·기온·강수확률): "
        today = "오늘 " + title + cells(15, 18, 21, 0, mark_from=0)
        tomorrow = "내일 " + title + cells(6, 9, 12, 15, 18, 21)
        self.assertEqual(today, "오늘 시간대별(날씨·기온·강수확률): 15시 약한 비 8° 80% · 18시 약한 비 11° 80% · "
                                "21시 구름 조금 14° 10% · 내일 0시 구름 조금 5° 10%")
        plain = weather.context_for("오늘 날씨 어때?", "서울")
        self.assertNotIn("시간대별", plain)                       # 묻지 않으면 붙이지 않음
        self.assertEqual(len(plain.splitlines()), 7)
        for q in ("오후에 비 와?", "이따 퇴근할 때 우산 필요해?", "저녁에 추워?", "비 언제 와?", "오늘 3시쯤 날씨 어때", "우산 챙길까"):
            out = weather.context_for(q, "서울").splitlines()
            self.assertEqual(out[-2], today, q)                 # 출처 줄 바로 앞
            self.assertTrue(out[-1].startswith("(출처: Open-Meteo"), q)
            self.assertEqual(len(out), 8, q)
        out = weather.context_for("내일 오후에 비 와?", "서울").splitlines()
        self.assertEqual(out[-2], tomorrow)
        self.assertNotIn(today, out)
        for q in ("내일 오후에 비 와?", "서울은 내일 아침 추워?", "내일이랑 모레 비 와?", "내일 비 와? 모레는?"):
            out = weather.context_for(q, "서울").splitlines()
            self.assertEqual((out[-2], today in out), (tomorrow, False), q)     # 내일만 물음: 내일 줄만
        # 오늘 얘기를 하다가 내일을 덧붙인 질문에는 두 날 다 (예전엔 '내일'이 있으면 오늘 줄이 빠졌음)
        for q in ("오늘이랑 내일 비 와?", "오후에 비 와? 내일은?", "지금 비 와? 내일도 와?", "이따 저녁에 우산 필요해? 내일 아침은?",
                  "내일 말고 오늘 저녁엔 비 와?", "비 와? 내일은?", "내일 비 와? 이따 저녁은?"):
            out = weather.context_for(q, "서울").splitlines()
            self.assertEqual(out[-3:-1], [today, tomorrow], q)
        for q in ("주말에 비 와?", "모레 아침에 추워?", "다음 주에 비 온대?", "내일모레 비 와?", "내일 모레 아침에 추워?"):
            self.assertNotIn("시간대별", weather.context_for(q, "서울"), q)      # 오늘·내일이 아닌 날: 일별 예보로 충분
        out = weather.context_for("오늘 말고 주말에 비 와?", "서울").splitlines()
        self.assertEqual(out[-2], today)
        self.assertNotIn("시간대별", weather.fetch("서울"))        # fetch 글(브리핑 등이 쓰는 것)은 그대로
        self.assertEqual(self.net.kinds(), ["forecast"])        # 전부 예보 응답 하나에서 나옴 (요청을 더 하지 않음)

    def test_hourly_line_at_other_times_of_day(self):
        title = "시간대별(날씨·기온·강수확률): "
        self.set_clock(dt.datetime(2026, 11, 28, 8, 10))
        out = weather.context_for("오후에 비 와?", "서울")
        self.assertIn("\n오늘 " + title + cells(9, 12, 15, 18, 21) + "\n(출처", out)
        weather._cache.clear()
        self.set_clock(dt.datetime(2026, 11, 28, 23, 15))       # 밤늦게: 오늘은 남은 칸이 없으니 앞으로 24시간
        out = weather.context_for("오후에 비 와?", "서울")
        self.assertIn("\n앞으로 " + title + cells(0, 3, 6, 9, 12, 15, 18, 21, mark_from=0) + "\n(출처", out)
        weather._cache.clear()
        self.set_clock(dt.datetime(2026, 11, 28, 20, 40))       # 저녁: 오늘 칸이 하나뿐일 때도 마찬가지
        out = weather.context_for("새벽에 비 와?", "서울")
        self.assertIn("\n앞으로 " + title + cells(21, 0, 3, 6, 9, 12, 15, 18, mark_from=0) + "\n(출처", out)
        weather._cache.clear()
        self.set_clock(dt.datetime(2026, 11, 28, 17, 40))       # 오늘 칸이 둘: 네 칸까지만 채움
        out = weather.context_for("이따 비 와?", "서울")
        self.assertIn("\n오늘 " + title + cells(18, 21, 0, 3, mark_from=0) + "\n(출처", out)
        weather._cache.clear()
        self.set_clock(dt.datetime(2026, 11, 28, 0, 5))         # 하루가 통째로 남았어도 한 줄은 8칸까지
        out = weather.context_for("오후에 비 와?", "서울")
        self.assertIn("\n오늘 " + title + cells(1, 4, 7, 10, 13, 16, 19, 22) + "\n(출처", out)

    def test_forecast_without_hourly_data_still_works(self):
        self.net.hourly = False                                 # 서버가 시간별 자료를 안 준 경우
        out = weather.context_for("오후에 비 와?", "서울")
        self.assertIn("\n서울 현재:", out)
        self.assertNotIn("시간대별", out)
        weather._cache.clear()
        self.net.hourly = True
        real = self.net.get

        def broken(url, params=None, timeout=None):             # 시간별 자료가 깨져서 온 경우
            r = real(url, params, timeout)
            if "hourly" in r.data:
                r.data["hourly"]["temperature_2m"] = ["x"]
                r.data["hourly"]["time"][3] = None
            return r
        self.net.get = broken
        out = weather.context_for("오후에 비 와?", "서울")
        self.assertIn("\n서울 현재:", out)
        self.assertNotIn("시간대별", out)

    def test_hourly_line_belongs_to_the_forecast_it_came_with(self):
        self.set_clock(dt.datetime(2026, 11, 28, 14, 20))
        self.assertIn("시간대별", weather.context_for("오후에 비 와?", "서울"))
        old = "서울 현재: (한 시간 전 것)\n(출처: Open-Meteo, 13:20 기준)"
        weather._cache["서울"] = (weather._hour(), old)           # 다른 예보 글에는 그 줄을 붙이지 않음
        self.assertEqual(weather.context_for("오후에 비 와?", "서울"), "날씨 정보 (실제 기상 데이터):\n" + old)

    def test_air_quality_and_uv_only_when_asked(self):
        self.set_clock(dt.datetime(2026, 11, 28, 14, 20))
        pm = "지금 미세먼지 PM10 45㎍/㎥(보통) · 초미세먼지 PM2.5 22㎍/㎥(보통)"      # 언제 값인지 적혀 있어야 함
        uv = "자외선 지수 지금 3(보통), 오늘 최고 6(높음)"
        out = weather.context_for("미세먼지 어때?", "서울").splitlines()
        self.assertEqual(out[-2], pm)
        self.assertTrue(out[1].startswith("서울 현재:") and out[-1].startswith("(출처"))
        self.assertEqual(len(out), 8)
        self.assertEqual(self.net.kinds(), ["forecast", "air"])  # 요청은 딱 한 번 더
        url, p, timeout = self.net.calls[1]
        self.assertTrue(url.startswith("https://air-quality-api.open-meteo.com/"))
        self.assertEqual(timeout, (3, 4))
        self.assertEqual((p["latitude"], p["longitude"], p["current"]), (37.57, 126.98, "pm10,pm2_5,uv_index"))
        self.assertEqual((p["hourly"], p["forecast_days"]), ("pm10,pm2_5,uv_index", 2))
        self.assertEqual(weather.context_for("자외선 강해?", "서울").splitlines()[-2], uv)
        self.assertEqual(weather.context_for("오늘 미세먼지랑 자외선 알려줘", "서울").splitlines()[-2], pm + " · " + uv)
        self.assertEqual(weather.context_for("황사 심해?", "서울").splitlines()[-2], pm.replace("지금 ", "지금 황사·"))
        self.assertEqual(weather.context_for("초미세먼지 수치", "서울").splitlines()[-2], pm)
        # 내일을 물으면 내일 예상값(같은 응답의 시간별 예측을 하루 평균한 것)을 붙임. 예전엔 지금 값만, 언제 것인지도 없이 나갔음
        pm1 = " / 내일 예상(하루 평균) PM10 38㎍/㎥(보통) · PM2.5 20㎍/㎥(보통)"
        self.assertEqual(weather.context_for("내일 미세먼지 어때?", "서울").splitlines()[-2], pm + pm1)
        self.assertEqual(weather.context_for("내일 미세먼지 어때? 자외선은?", "서울").splitlines()[-2],
                         pm + pm1 + " · " + uv + ", 내일 최고 5(보통)")
        self.assertEqual(weather.context_for("내일 자외선 강해?", "서울").splitlines()[-2], uv + ", 내일 최고 5(보통)")
        # 모레·주말은 자료가 없다고 적음 (내일 것까지는 붙임: 금요일에 물은 '주말'은 내일이기도 하니)
        self.assertEqual(weather.context_for("주말에 미세먼지 어때?", "서울").splitlines()[-2], pm + pm1 + " (모레부터는 예보 없음)")
        self.assertEqual(weather.context_for("내일모레 미세먼지 어때?", "서울").splitlines()[-2], pm + pm1 + " (모레부터는 예보 없음)")
        out = weather.context_for("오후에 비 오면 미세먼지는 괜찮아?", "서울").splitlines()   # 시간대별 + 미세먼지
        self.assertTrue(out[-3].startswith("오늘 시간대별"))
        self.assertEqual(out[-2], pm)
        self.assertEqual(self.net.kinds(), ["forecast", "air"])  # 그 시(時) 동안은 받아둔 것을 씀
        out = weather.context_for("오늘 날씨 어때?", "서울")
        self.assertNotIn("미세먼지", out)                         # 묻지 않으면 붙이지 않음
        self.assertNotIn("자외선", out)
        out = weather.context_for("부산 미세먼지", "서울").splitlines()
        self.assertTrue(out[1].startswith("부산 현재:"))
        self.assertEqual(self.net.calls[-1][1]["latitude"], 35.18)      # 그 지역 좌표로
        self.assertEqual(self.net.kinds(), ["forecast", "air", "forecast", "air"])

    def test_air_grades_follow_korean_standard(self):
        g = weather._grade
        self.assertEqual([g(v, (30, 80, 150)) for v in (0, 30, 30.4, 31, 80, 81, 150, 151, 400)],
                         ["좋음", "좋음", "좋음", "보통", "보통", "나쁨", "나쁨", "매우 나쁨", "매우 나쁨"])
        self.assertEqual([g(v, (15, 35, 75)) for v in (15, 16, 35, 36, 75, 76)],
                         ["좋음", "보통", "보통", "나쁨", "나쁨", "매우 나쁨"])
        words = ("낮음", "보통", "높음", "매우 높음", "위험")
        self.assertEqual([g(v, (2, 5, 7, 10), words) for v in (0, 2, 3, 5, 6, 7, 8, 10, 11)],
                         ["낮음", "낮음", "보통", "보통", "높음", "높음", "매우 높음", "매우 높음", "위험"])
        self.net.pm, self.net.uv = (163.6, 80.2), 0.0
        out = weather.context_for("미세먼지 자외선", "서울").splitlines()[-2]
        self.assertTrue(out.startswith("지금 미세먼지 PM10 164㎍/㎥(매우 나쁨) · 초미세먼지 PM2.5 80㎍/㎥(매우 나쁨) · 자외선 지수 지금 0(낮음)"), out)
        weather._cache.clear()
        self.net.pm_next = (95.0, 12.0)                         # 내일 예상값의 등급도 같은 기준
        out = weather.context_for("내일 미세먼지", "서울").splitlines()[-2]
        self.assertTrue(out.endswith(" / 내일 예상(하루 평균) PM10 95㎍/㎥(나쁨) · PM2.5 12㎍/㎥(좋음)"), out)
        weather._cache.clear()
        self.net.pm_next = None                                 # 내일 자료가 없는 응답: 지금 값만 쓰고 없다고 적음
        self.assertEqual(weather.context_for("내일 미세먼지 자외선", "서울").splitlines()[-2],
                         "지금 미세먼지 PM10 164㎍/㎥(매우 나쁨) · 초미세먼지 PM2.5 80㎍/㎥(매우 나쁨) · "
                         "자외선 지수 지금 0(낮음), 오늘 최고 6(높음) (내일 예보 없음)")
        weather._cache.clear()
        self.net.pm, self.net.uv = (None, None), None           # 값이 없는 지역
        real = self.net.get

        def no_uv(url, params=None, timeout=None):
            r = real(url, params, timeout)
            r.data.get("hourly", {}).pop("uv_index", None)
            return r
        self.net.get = no_uv
        self.assertEqual(weather.context_for("미세먼지 자외선", "서울").splitlines()[-2], "미세먼지: 자료 없음 · 자외선: 자료 없음")
        weather._cache.clear()

        def odd(url, params=None, timeout=None):                # 시간별 자료가 깨져서 온 경우: 지금 값은 그대로 씀
            r = real(url, params, timeout)
            r.data["current"].update(pm10=45.2, pm2_5=22.4, time="이상한 값")
            r.data["hourly"] = {"time": [None, 3], "pm10": ["x"], "uv_index": "y"}
            return r
        self.net.get = odd
        self.assertEqual(weather.context_for("내일 미세먼지", "서울").splitlines()[-2],
                         "지금 미세먼지 PM10 45㎍/㎥(보통) · 초미세먼지 PM2.5 22㎍/㎥(보통) (내일 예보 없음)")

    def test_air_failure_never_loses_the_forecast(self):
        import requests
        self.net.air_error = requests.exceptions.ReadTimeout("air-quality-api.open-meteo.com ...")
        out = weather.context_for("미세먼지 어때?", "서울").splitlines()
        self.assertTrue(out[1].startswith("서울 현재: 구름 조금 12°C"))
        self.assertTrue(out[2].startswith("오늘("))
        self.assertEqual(out[-2], "미세먼지·자외선: 가져오지 못함 (날씨 서버 응답이 늦음)")   # AI 가 수치를 지어내지 않게 알려줌
        self.assertEqual(len(out), 8)
        self.assertEqual(self.net.kinds(), ["forecast", "air"])  # 시간 초과는 다시 시도하지 않음
        self.assertNotIn("서울", weather._failed)                # 예보 쪽은 멀쩡한 것으로 남음
        out = weather.context_for("미세먼지 수치 알려줘", "서울")
        self.assertIn("가져오지 못함", out)
        self.assertEqual(self.net.kinds(), ["forecast", "air"])  # 방금 실패: 또 기다리지 않음 (예보는 기억해 둔 것)
        self.assertIn("\n서울 현재:", weather.context_for("오늘 날씨", "서울"))
        weather._failed.clear()
        self.net.air_error = None
        self.assertIn("미세먼지 PM10 45㎍/㎥(보통)", weather.context_for("미세먼지 어때?", "서울"))

    def test_air_previous_hour_is_served_at_once_and_prefetch_skips_it(self):
        self.set_clock(dt.datetime(2026, 11, 28, 14, 20))
        self.assertIn("PM10 45㎍/㎥", weather.context_for("미세먼지 어때?", "서울"))
        self.set_clock(dt.datetime(2026, 11, 28, 15, 5))        # 시가 바뀜: 받아둔 것을 바로 주고 뒤에서 새로 받음
        self.net.pm, self.net.delay = (95.0, 40.0), 0.3
        t = time.perf_counter()
        out = weather.context_for("미세먼지 어때?", "서울")
        self.assertLess(time.perf_counter() - t, 0.2)
        self.assertIn("PM10 45㎍/㎥", out)
        self.wait_idle()
        self.net.delay = 0
        self.assertIn("미세먼지 PM10 95㎍/㎥(나쁨) · 초미세먼지 PM2.5 40㎍/㎥(나쁨)", weather.context_for("미세먼지 어때?", "서울"))
        self.assertEqual(sorted(self.net.kinds()), ["air", "air", "forecast", "forecast"])
        weather._cache.clear()
        weather.prefetch("서울")                                 # 미리 받기는 예보만 (공기질은 물었을 때만)
        self.wait_idle()
        self.assertEqual(sorted(self.net.kinds()), ["air", "air", "forecast", "forecast", "forecast"])

    def test_previous_hour_is_served_at_once_and_refreshed(self):
        self.set_clock(dt.datetime(2026, 11, 28, 14, 20))       # 한낮으로 고정 (자정 직후엔 전 시간 것을 안 쓰므로)
        weather.fetch("서울")
        old = "서울 현재: (한 시간 전 것)"
        weather._cache["서울"] = (weather._hour(1), old)
        self.net.delay, self.net.temp = 0.3, 20.0
        t = time.perf_counter()
        self.assertEqual(weather.fetch("서울"), old)             # 기다리지 않고 바로
        self.assertEqual(weather.fetch("서울"), old)
        self.assertLess(time.perf_counter() - t, 0.15)
        self.wait_idle()
        self.assertEqual(self.net.kinds().count("forecast"), 2)  # 뒤에서 한 번만 새로 받음
        self.assertIn("20°C", weather.fetch("서울"))
        weather._cache["서울"] = (weather._hour(2), old)          # 더 오래된 것은 안 씀
        self.net.delay = 0
        self.assertIn("20°C", weather.fetch("서울"))

    def test_previous_hour_is_not_served_across_midnight(self):
        sat = dt.datetime(2026, 11, 28, 23, 50)
        sun = sat.date() + dt.timedelta(days=1)
        wd = [weather.WD[(sat.date() + dt.timedelta(days=i)).weekday()] for i in range(3)]
        self.set_clock(sat)
        a = weather.fetch("서울")
        self.assertIn(f"\n오늘({wd[0]}):", a)
        self.assertIn("23:50 기준", a)
        # 자정을 넘김: 전 시간 것이지만 '오늘·내일' 이 어제 기준이라 쓰면 안 됨 → 기다려서 새로 받음
        self.set_clock(dt.datetime(sun.year, sun.month, sun.day, 0, 10))
        b = weather.fetch("서울")
        self.assertIn(f"\n오늘({wd[1]}):", b)
        self.assertNotIn(f"오늘({wd[0]})", b)
        self.assertFalse(weather._fetching)                     # 뒤에서가 아니라 그 자리에서 받음
        self.assertEqual(self.net.kinds().count("forecast"), 2)
        self.assertIn(f"\n내일({wd[2]}):", weather.context_for("내일 날씨 어때", "서울"))
        self.assertEqual(self.net.kinds().count("forecast"), 2)
        self.assertEqual(briefing.weather_today(b), "구름 조금 6°~13°, 강수 0%")
        # 같은 날 안에서는 그대로: 01:10 에는 00:10 것을 바로 돌려주고 뒤에서 새로 받음
        self.set_clock(dt.datetime(sun.year, sun.month, sun.day, 1, 10))
        self.net.temp = 20.0
        self.assertIs(weather.fetch("서울"), b)
        self.wait_idle()
        self.assertEqual(self.net.kinds().count("forecast"), 3)
        self.assertIn("20°C", weather.fetch("서울"))

    def test_download_spanning_midnight_is_filed_under_the_old_day(self):
        sat = dt.datetime(2026, 11, 28, 23, 59, 59)
        after = sat + dt.timedelta(seconds=3)
        wd = [weather.WD[(sat.date() + dt.timedelta(days=i)).weekday()] for i in range(2)]
        self.set_clock(sat)
        real = self.net.get

        def slow(url, params=None, timeout=None):               # 받는 사이에 자정이 지남 (서버는 아직 토요일로 답함)
            r = real(url, params, timeout)
            self.set_clock(after)
            self.net.today = sat.date()
            return r
        self.net.get = slow
        self.assertIn(f"\n오늘({wd[0]}):", weather.fetch("서울"))
        self.assertEqual(weather._cache["서울"][0], "2026112823")  # 받기 시작한 때로 적힘
        self.net.get = real
        self.set_clock(after)
        self.assertIn(f"\n오늘({wd[1]}):", weather.fetch("서울"))  # 다음 질문은 새로 받음
        self.assertEqual(self.net.kinds().count("forecast"), 2)

    def test_prefetch_returns_immediately(self):
        self.net.delay = 0.25
        t = time.perf_counter()
        for _ in range(20):
            weather.prefetch("서울")
        weather.prefetch("")
        weather.prefetch(None)
        self.assertLess(time.perf_counter() - t, 0.15)
        got = []
        th = threading.Thread(target=lambda: got.append(weather.fetch("서울")))    # 받는 중에 온 질문은 그 결과를 기다림
        th.start()
        th.join(5)
        self.wait_idle()
        self.assertEqual(self.net.kinds(), ["forecast"])        # 요청은 한 번만
        self.assertIn("서울 현재", got[0])
        n = len(self.net.calls)
        weather.prefetch("서울")                                  # 이미 최신: 아무것도 안 함
        self.wait_idle()
        self.assertEqual(len(self.net.calls), n)

    def test_context_for(self):
        self.assertEqual(weather.context_for("회의 준비 오늘까지 해야 해", "서울"), "")
        self.assertEqual(self.net.calls, [])                    # 날씨 얘기가 아니면 네트워크도 안 씀
        out = weather.context_for("내일은 날씨가 어때?", "서울")
        self.assertTrue(out.startswith("날씨 정보 (실제 기상 데이터):\n서울 현재:"), out)
        out = weather.context_for("부산 비 와?", "서울")
        self.assertIn("\n부산 현재:", out)
        out = weather.context_for("화성탐사 날씨 어때", "서울")    # 못 찾는 이름 → 기본 지역으로, 어느 지역인지 적음
        self.assertIn("'화성탐사' 지역은 찾지 못해서 기본 지역인 서울 날씨를 대신 가져옴", out)
        self.assertIn("\n서울 현재:", out)
        out = weather.context_for("보라카이 날씨 알려줘", "서울")
        self.assertIn("\n보라카이(필리핀) 현재:", out)
        self.assertNotIn("찾지 못해서", out)
        out = weather.context_for("청학동이 날씨 좋대", "서울")
        self.assertIn("\n청학동(경상남도 하동군) 현재:", out)
        self.assertEqual(weather.context_for("오늘 날씨", "없는곳"), "날씨 정보: '없는곳' 지역을 찾지 못함")
        out = weather.context_for("오늘 날씨", "판교")            # 설정의 '내 지역'이 동네 이름이어도 어디 것인지 밝힘
        self.assertTrue(out.startswith("날씨 정보 (실제 기상 데이터):\n판교(경기도 성남시) 현재:"), out)

    def test_network_failure_is_short_and_not_repeated(self):
        import requests
        self.net.error = requests.exceptions.ConnectTimeout("HTTPSConnectionPool(host='api.open-meteo.com') ...")
        self.assertEqual(weather.context_for("오늘 날씨", "서울"), "날씨 정보: 가져오지 못함 (날씨 서버 응답이 늦음)")
        self.assertEqual(len(self.net.calls), 1)                # 시간 초과는 다시 시도하지 않음
        self.assertEqual(weather.context_for("내일 날씨", "서울"), "날씨 정보: 가져오지 못함 (날씨 서버 응답이 늦음)")
        self.assertEqual(len(self.net.calls), 1)                # 방금 실패: 또 기다리지 않음
        self.assertEqual(weather.context_for("서울 미세먼지 어때? 오후에 비 와?", "서울"),
                         "날씨 정보: 가져오지 못함 (날씨 서버 응답이 늦음)")
        self.assertEqual(len(self.net.calls), 1)                # 예보가 안 되면 공기질도 묻지 않음
        weather.prefetch("서울")
        self.assertFalse(weather._fetching)
        with self.assertRaises(Exception):
            weather.fetch("서울")
        self.assertEqual(weather.context_for("조치원 날씨", "대전"), "날씨 정보: 가져오지 못함 (날씨 서버 응답이 늦음)")
        self.assertNotIn("조치원", weather._geo)                   # 네트워크 실패를 '없는 지역'으로 기억하지 않음
        weather._failed.clear()
        n = len(self.net.calls)
        self.net.error = requests.exceptions.ConnectionError("reset")
        self.assertEqual(weather.context_for("오늘 날씨", "서울"), "날씨 정보: 가져오지 못함 (인터넷 연결 안 됨)")
        self.assertEqual(len(self.net.calls), n + 2)            # 끊긴 연결은 한 번만 다시 시도
        weather._failed.clear()
        self.net.error = None
        self.assertIn("서울 현재", weather.context_for("오늘 날씨", "서울"))
        self.assertIn("조치원(세종특별자치시 조치원읍) 현재", weather.context_for("조치원 날씨", "대전"))

    def test_server_error_reply(self):
        self.net.get = lambda url, params=None, timeout=None: FakeResponse({"error": True, "reason": "Too many requests"},
                                                                         429)
        self.assertEqual(weather.context_for("오늘 날씨", "서울"), "날씨 정보: 가져오지 못함 (Too many requests)")
        self.assertEqual(weather.context_for("조치원 날씨", "서울"), "날씨 정보: 가져오지 못함 (Too many requests)")
        self.assertNotIn("조치원", weather._geo)

    def test_concurrent_questions_share_one_download(self):
        self.net.delay = 0.15
        got = []
        ths = [threading.Thread(target=lambda: got.append(weather.context_for("서울 미세먼지 어때? 오후에 비 와?", "서울")))
               for _ in range(8)]
        for th in ths:
            th.start()
        for th in ths:
            th.join(10)
        self.assertEqual(len(set(got)), 1)
        self.assertIn("미세먼지 PM10 45㎍/㎥(보통)", got[0])
        self.assertEqual(sorted(self.net.kinds()), ["air", "forecast"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
