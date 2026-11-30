# -*- coding: utf-8 -*-
"""새 모듈(reminders, briefing, dnd, autostart) 단위 테스트 — 사용자 데이터 폴더를 건드리지 않게 APPDATA 를 임시 폴더로 바꾼 뒤 import

실행: .venv\\Scripts\\python.exe tests\\test_new_modules.py
"""
import os
import sys
import tempfile

SANDBOX = tempfile.mkdtemp(prefix="mochi_test_")
for _k in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME"):       # macOS·리눅스는 HOME 을 봄
    os.environ[_k] = SANDBOX
sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import datetime as dt      # noqa: E402
import unittest            # noqa: E402

import autostart           # noqa: E402
import briefing            # noqa: E402
import dnd                 # noqa: E402
import reminders           # noqa: E402

TZ = dt.datetime.now().astimezone().tzinfo


def at(y, mo, d, h, mi=0, s=0):
    return dt.datetime(y, mo, d, h, mi, s, tzinfo=TZ)


class RemindersTest(unittest.TestCase):
    def setUp(self):
        if reminders.FILE.exists():
            reminders.FILE.unlink()

    def test_parse_when(self):
        now = at(2026, 11, 28, 15, 0)
        self.assertEqual(reminders.parse_when({"in_minutes": 10}, now), now + dt.timedelta(minutes=10))
        self.assertEqual(reminders.parse_when({"in_minutes": "2.5"}, now), now + dt.timedelta(minutes=2.5))
        for bad in ({"in_minutes": 0}, {"in_minutes": -5}, {"in_minutes": "abc"}, {"at": "내일"}, {}, {"at": ""}):
            self.assertIsNone(reminders.parse_when(bad, now), bad)
        self.assertEqual(reminders.parse_when({"at": "2026-11-28T18:00:00+09:00"}, now),
                         dt.datetime(2026, 11, 28, 18, 0, tzinfo=dt.timezone(dt.timedelta(hours=9))))
        self.assertEqual(reminders.parse_when({"at": "2026-11-28T18:00:00"}, now), at(2026, 11, 28, 18))
        self.assertEqual(reminders.parse_when({"at": "2026-11-28T09:00:00Z"}, now),
                         dt.datetime(2026, 11, 28, 9, 0, tzinfo=dt.timezone.utc))

    def test_add_pending_sorted_and_pop(self):
        now = at(2026, 11, 28, 15, 0)
        b = reminders.add("나중", now + dt.timedelta(hours=2))
        a = reminders.add("먼저", now + dt.timedelta(minutes=5))
        self.assertEqual([i["id"] for i in reminders.pending()], [a["id"], b["id"]])
        self.assertEqual(reminders.pop_due(now), [])
        fired = reminders.pop_due(now + dt.timedelta(minutes=5, seconds=3))
        self.assertEqual([f["text"] for f in fired], ["먼저"])
        self.assertEqual(fired[0]["late_minutes"], 0)
        self.assertEqual(reminders.pop_due(now + dt.timedelta(minutes=6)), [])       # 두 번 안 울림
        self.assertEqual([i["text"] for i in reminders.pending()], ["나중"])

    def test_late_alert_after_pet_was_off(self):
        now = at(2026, 11, 28, 15, 0)
        reminders.add("약 먹기", now + dt.timedelta(minutes=1))
        fired = reminders.pop_due(now + dt.timedelta(hours=3))
        self.assertEqual(fired[0]["late_minutes"], 179)
        self.assertIn("놓친 알림", reminders.format_alert(fired[0]))
        self.assertIn("2시간", reminders.format_alert(fired[0]))
        self.assertIn("알림 시간이야", reminders.format_alert({"text": "x", "late_minutes": 0}))

    def test_repeat_daily_weekdays_weekly(self):
        fri = at(2026, 11, 27, 18, 0)                                   # 2026-11-27 은 금요일
        self.assertEqual(fri.weekday(), 4)
        d = reminders.add("매일", fri, "daily")
        w = reminders.add("평일", fri, "weekdays")
        k = reminders.add("매주", fri, "weekly")
        fired = reminders.pop_due(fri + dt.timedelta(seconds=20))
        self.assertEqual(len(fired), 3)
        nxt = {i["id"]: dt.datetime.fromisoformat(i["due"]) for i in reminders.pending()}
        self.assertEqual(nxt[d["id"]], at(2026, 11, 28, 18))            # 토요일
        self.assertEqual(nxt[w["id"]], at(2026, 11, 30, 18))            # 주말 건너뛰고 월요일
        self.assertEqual(nxt[k["id"]], at(2026, 12, 4, 18))             # 다음 주 금요일
        # 오래 꺼져 있었으면 한 번만 울리고 '다음 미래 시각'으로
        fired = reminders.pop_due(at(2026, 12, 10, 9, 0))
        self.assertEqual(len(fired), 3)
        nxt = {i["id"]: dt.datetime.fromisoformat(i["due"]) for i in reminders.pending()}
        self.assertEqual(nxt[d["id"]], at(2026, 12, 10, 18))
        self.assertEqual(nxt[w["id"]], at(2026, 12, 10, 18))
        self.assertEqual(nxt[k["id"]], at(2026, 12, 11, 18))

    def test_process_tags(self):
        # 태그에 +09:00 을 직접 적으므로 '지금'도 같은 시간대로 고정 (이 PC의 시간대가 무엇이든 같은 결과가 나오게)
        kst = dt.timezone(dt.timedelta(hours=9))
        now = dt.datetime(2026, 11, 28, 15, 0, tzinfo=kst)
        ans = ('알림 맞춰놨어!\n<<REMIND {"text": "라면 불 끄기", "in_minutes": 10}>>\n'
               '<<REMIND {"text": "퇴근", "at": "2026-11-28T18:00:00+09:00", "repeat": "weekdays"}>>')
        clean, added, cancelled, errors = reminders.process(ans, now)
        self.assertEqual(clean, "알림 맞춰놨어!")
        self.assertEqual([a["text"] for a in added], ["라면 불 끄기", "퇴근"])
        self.assertEqual(added[1]["repeat"], "weekdays")
        self.assertEqual((cancelled, errors), ([], []))
        # 지난 시각(반복 없음) → 오류, 반복이면 다음 회차로
        clean, added, _, errors = reminders.process('<<REMIND {"text": "지남", "at": "2026-11-28T09:00:00+09:00"}>>', now)
        self.assertEqual((clean, added), ("", []))
        self.assertEqual(len(errors), 1)
        _, added, _, errors = reminders.process(
            '<<REMIND {"text": "아침 약", "at": "2026-11-28T09:00:00+09:00", "repeat": "daily"}>>', now)
        self.assertEqual(errors, [])
        self.assertEqual(dt.datetime.fromisoformat(added[0]["due"]), dt.datetime(2026, 11, 29, 9, tzinfo=kst))
        # 깨진 JSON, 빠진 필드
        for bad in ('<<REMIND {"text": "x", in_minutes: 3}>>', '<<REMIND {"in_minutes": 3}>>', '<<REMIND {"text": "x"}>>'):
            clean, added, _, errors = reminders.process("응 " + bad, now)
            self.assertEqual((clean, added, len(errors)), ("응", [], 1), bad)
        # 취소
        target = reminders.pending()[0]["id"]
        clean, _, cancelled, errors = reminders.process(f"취소했어 <<CANCEL_REMIND {target}>> <<CANCEL_REMIND zzzzzz>>", now)
        self.assertEqual((clean, cancelled, len(errors)), ("취소했어", [target], 1))
        # 태그 없는 글은 그대로
        self.assertEqual(reminders.process("그냥 대답", now), ("그냥 대답", [], [], []))

    def test_silent_failures_are_reported(self):
        """모델이 태그 모양을 조금 틀려도 '맞춰놨어!'만 보이고 실제로는 안 맞춰지는 일이 없어야 함"""
        now = at(2026, 11, 28, 15, 0)                                    # 토요일
        item = reminders.add("치과 가기", at(2026, 11, 29, 14, 0))
        # [상황]의 "[id]" 를 대괄호째 베껴도 취소됨
        clean, _, cancelled, errors = reminders.process(f"취소했어! <<CANCEL_REMIND [{item['id']}]>>", now)
        self.assertEqual((clean, cancelled, errors), ("취소했어!", [item["id"]], []))
        # 중괄호가 없거나 덜 닫힌 태그는 화면에서 지우되 오류로 알림
        for bad in ("알림 맞춰놨어! <<REMIND 10분 뒤 라면>>", '맞춰놨어 <<REMIND {"text": "x", "in_minutes": 3}>',
                    "취소했어 <<CANCEL_REMIND 그 알림>>"):
            clean, added, cancelled, errors = reminders.process(bad, now)
            self.assertNotIn("<<", clean, bad)
            self.assertEqual((added, cancelled, len(errors)), ([], [], 1), bad)
        # 날짜만 있는 시각은 자정으로 잡지 않고 오류
        _, added, _, errors = reminders.process('<<REMIND {"text": "발표", "at": "2026-11-30"}>>', now)
        self.assertEqual((added, len(errors)), ([], 1))
        # 토요일에 만든 '평일마다' 알림은 월요일부터
        _, added, _, errors = reminders.process(
            '<<REMIND {"text": "퇴근", "at": "2026-11-28T18:00:00+09:00", "repeat": "weekdays"}>>', now)
        self.assertEqual(errors, [])
        self.assertEqual(dt.datetime.fromisoformat(added[0]["due"]).astimezone().weekday(), 0)
        # 제때 울리는 알림에는 시각이 붙음
        self.assertIn("오후 2시 알림이야!", reminders.format_alert({"text": "약", "due": "2026-11-29T14:00:00+09:00",
                                                                 "late_minutes": 0})
                      if dt.datetime.now().astimezone().utcoffset() == dt.timedelta(hours=9) else "오후 2시 알림이야!")

    def test_context_and_describe(self):
        now = at(2026, 11, 28, 15, 0)
        self.assertEqual(reminders.context_lines(now), "")
        i = reminders.add("치과", at(2026, 11, 29, 14, 30), None)
        j = reminders.add("운동", at(2026, 11, 28, 19, 0), "daily")
        txt = reminders.context_lines(now)
        self.assertIn(f"[{j['id']}] 오늘 오후 7시 운동 (매일)", txt)
        self.assertIn(f"[{i['id']}] 내일 오후 2시 30분 치과", txt)
        self.assertLess(txt.index("운동"), txt.index("치과"))

    def test_limit_and_bad_file(self):
        now = at(2026, 11, 28, 15, 0)
        reminders.FILE.write_text("{broken", encoding="utf-8")
        self.assertEqual(reminders.pending(), [])
        for n in range(reminders.MAX_PENDING):
            reminders.add(f"r{n}", now + dt.timedelta(minutes=n + 1))
        with self.assertRaises(ValueError):
            reminders.add("넘침", now + dt.timedelta(minutes=5))
        _, added, _, errors = reminders.process('<<REMIND {"text": "넘침", "in_minutes": 3}>>', now)
        self.assertEqual((added, len(errors)), ([], 1))


class BriefingTest(unittest.TestCase):
    def ev(self, title, start, minutes=60, all_day=False, days=1, location=""):
        end = start + (dt.timedelta(days=days) if all_day else dt.timedelta(minutes=minutes))
        return dict(id=title, title=title, start=start, end=end, all_day=all_day, location=location)

    def test_todays_events_and_compose(self):
        now = at(2026, 11, 28, 8, 30)
        evs = [
            self.ev("오후 회의", at(2026, 11, 28, 15)),
            self.ev("이미 끝난 조회", at(2026, 11, 28, 7), minutes=30),
            self.ev("출장", at(2026, 11, 27, 0), all_day=True, days=3),
            self.ev("내일 일정", at(2026, 11, 29, 10)),
            self.ev("오전 스탠드업", at(2026, 11, 28, 10), location="3층 회의실"),
            self.ev("어제 종일", at(2026, 11, 27, 0), all_day=True),
        ]
        self.assertEqual([e["title"] for e in briefing.todays_events(evs, now)], ["출장", "오전 스탠드업", "오후 회의"])
        text = briefing.compose(evs, "맑음 6°~13°, 강수 0%", 2, now)
        self.assertEqual(text.splitlines(), [
            "좋은 아침! 일정 3개", "· 종일 출장", "· 오전 10시 오전 스탠드업", "· 오후 3시 오후 회의",
            "오늘 알림 2개", "날씨: 맑음 6°~13°, 강수 0%"])
        self.assertEqual(briefing.compose([], "", 0, now), "좋은 아침! 오늘은 일정이 없어")
        many = [self.ev(f"일정{n}", at(2026, 11, 28, 9 + n)) for n in range(7)]
        self.assertIn("· 외 4개", briefing.compose(many, "", 0, now))
        self.assertEqual(briefing.compose([], "", 0, at(2026, 11, 28, 19)), "오늘 남은 일정은 없어!")
        long = [self.ev("가" * 40, at(2026, 11, 28, 10))]
        self.assertEqual(briefing.compose(long, "", 0, now).splitlines()[1], "· 오전 10시 " + "가" * 16)
        # 캘린더를 못 읽은 경우(None): 일정 얘기는 안 하고, 할 말이 없으면 빈 문자열
        self.assertEqual(briefing.compose(None, "", 0, now), "")
        self.assertEqual(briefing.compose(None, "맑음 6°~13°, 강수 0%", 1, now).splitlines(),
                         ["좋은 아침!", "오늘 알림 1개", "날씨: 맑음 6°~13°, 강수 0%"])
        self.assertTrue(briefing.compose(None, "맑음", 0, at(2026, 11, 28, 19)).startswith("오늘 브리핑!"))

    def test_weather_today(self):
        txt = "부산 현재: 맑음 7°C (체감 3°C), 습도 84%, 바람 22km/h\n오늘(토): 구름 조금, 최저 -4° / 최고 5°, 강수확률 55%\n내일(일): 맑음"
        self.assertEqual(briefing.weather_today(txt), "구름 조금 -4°~5°, 강수 55%")
        self.assertEqual(briefing.weather_today("오늘(일): 비, 최저 3° / 최고 8°, 강수확률 80%"), "비 3°~8°, 강수 80% (우산 챙겨!)")
        self.assertEqual(briefing.weather_today("오늘(일): 형식이 다른 줄"), "형식이 다른 줄")
        self.assertEqual(briefing.weather_today(""), "")
        self.assertEqual(briefing.weather_today(None), "")

    def test_once_a_day(self):
        if briefing.STATE.exists():
            briefing.STATE.unlink()
        morning = dt.datetime(2026, 11, 28, 8, 0)
        self.assertFalse(briefing.should_show(dt.datetime(2026, 11, 28, 5, 59)))
        self.assertTrue(briefing.should_show(morning))
        briefing.mark_shown(morning)
        self.assertFalse(briefing.should_show(dt.datetime(2026, 11, 28, 20, 0)))
        self.assertTrue(briefing.should_show(dt.datetime(2026, 11, 29, 7, 0)))
        # 관심 분야 브리핑은 따로 하루 한 번
        self.assertFalse(briefing.interest_due(dt.datetime(2026, 11, 28, 5, 0)))
        self.assertTrue(briefing.interest_due(morning))
        briefing.mark_interest_done(morning)
        self.assertFalse(briefing.interest_due(dt.datetime(2026, 11, 28, 23, 0)))
        self.assertTrue(briefing.interest_due(dt.datetime(2026, 11, 29, 6, 0)))
        self.assertFalse(briefing.should_show(dt.datetime(2026, 11, 28, 21, 0)))     # 서로의 기록을 지우지 않음

    def test_reminder_helpers(self):
        if reminders.FILE.exists():
            reminders.FILE.unlink()
        now = at(2026, 11, 28, 15, 0)
        reminders.add("지난 것", now - dt.timedelta(minutes=5))
        reminders.add("오늘 저녁", at(2026, 11, 28, 19, 0))
        reminders.add("내일", at(2026, 11, 29, 9, 0))
        self.assertEqual([i["text"] for i in reminders.overdue(now)], ["지난 것"])
        self.assertEqual(len(reminders.pending()), 3)                  # overdue 는 목록을 건드리지 않음
        self.assertEqual(reminders.today_count(now), 1)


class SystemTest(unittest.TestCase):
    def test_dnd_state(self):
        s = dnd.state()
        self.assertIn(s, range(1, 8))
        self.assertIsInstance(dnd.busy(), bool)
        self.assertTrue(dnd.busy(dnd.QUNS_BUSY) and dnd.busy(dnd.QUNS_PRESENTATION_MODE))
        self.assertFalse(dnd.busy(dnd.QUNS_ACCEPTS_NOTIFICATIONS) or dnd.busy(dnd.QUNS_NOT_PRESENT))
        self.assertTrue(dnd.away(dnd.QUNS_NOT_PRESENT))
        print("  (현재 알림 상태 코드:", s, ")")

    def test_autostart_roundtrip_with_test_name(self):
        name = "MochiPetUnitTest"                 # 실제 항목(MochiPet)은 건드리지 않음
        try:
            self.assertIsNone(autostart.current(name))
            if sys.platform not in ("win32", "darwin"):
                self.assertFalse(autostart.apply(True, name))      # 그 밖의 OS 에서는 아무것도 하지 않음
                return
            self.assertTrue(autostart.apply(True, name))
            # 등록된 내용: Windows 는 레지스트리의 명령 한 줄, macOS 는 로그인 항목 파일(plist) 글
            want = autostart.command() if sys.platform == "win32" else autostart._plist_text(name)
            self.assertEqual(autostart.current(name), want)
            self.assertFalse(autostart.apply(True, name))          # 이미 같으면 안 바꿈
            self.assertIn("--autostart", autostart.command())
        finally:
            autostart.apply(False, name)
        self.assertIsNone(autostart.current(name))
        self.assertFalse(autostart.apply(False, name))


class ShortcutTest(unittest.TestCase):
    """바탕화면 아이콘: 사용자 폴더를 임시 폴더로 바꿨으니 진짜 바탕화면이 아니라 그 안의 Desktop 에 만들어져야 함"""

    def setUp(self):
        import shortcut
        self.sc = shortcut
        shortcut.apply(False)
        if shortcut.path().exists():
            shortcut.path().unlink()

    tearDown = setUp

    def test_sandboxed_desktop(self):
        import shortcut
        self.assertEqual(os.path.normcase(str(shortcut.desktop_dir())), os.path.normcase(os.path.join(SANDBOX, "Desktop")))

    def test_spec_has_no_autostart_flag(self):
        sp = self.sc.spec()
        self.assertNotIn("--autostart", sp["args"])
        self.assertTrue(sp["icon"].lower().endswith((".ico", ".exe")), sp["icon"])

    @unittest.skipUnless(sys.platform == "win32", "바탕화면 아이콘은 Windows 에서만")
    def test_create_move_remove_and_user_deleted(self):
        sc = self.sc
        lnk = sc.path()
        self.assertEqual(sc.apply(True), "created")
        self.assertTrue(lnk.exists())
        self.assertEqual(sc.apply(True), "same")                      # 그대로면 PowerShell 을 다시 띄우지 않음
        real = sc.spec
        try:                                                          # exe 를 옮긴 것처럼: 아이콘이 가리키는 곳을 고침
            sc.spec = lambda: dict(real(), exe=real()["exe"] + "x")
            self.assertEqual(sc.apply(True), "updated")
        finally:
            sc.spec = real
        self.assertEqual(sc.apply(True), "updated")
        self.assertEqual(sc.apply(False), "removed")
        self.assertFalse(lnk.exists())
        self.assertEqual(sc.apply(True), "created")                   # 다시 켜면 다시 만듦
        lnk.unlink()                                                  # 사용자가 바탕화면에서 지움 → 다시 만들지 않음
        self.assertEqual(sc.apply(True), "gone")
        self.assertFalse(lnk.exists())
        self.assertEqual(sc.apply(True), "created")                   # 설정에서 다시 켜면 만듦

    @unittest.skipUnless(sys.platform == "win32", "바탕화면 아이콘은 Windows 에서만")
    def test_name_outside_the_system_codepage(self):
        """영어 윈도우에서 '모찌' 가 '??' 로 깨져 저장에 실패하던 문제: 한국어 윈도우에서도 재현되게 시스템 글자에 없는 이모지를 넣어 봄"""
        real = self.sc.NAME
        try:
            self.sc.NAME = "모찌🍡"
            self.assertEqual(self.sc.apply(True), "created")
            self.assertTrue(self.sc.path().exists())
            self.assertEqual([p.name for p in self.sc.path().parent.glob("mochi-tmp-*")], [])     # 임시 파일이 남지 않음
            self.assertEqual(self.sc.apply(False), "removed")
        finally:
            self.sc.NAME = real

    @unittest.skipUnless(sys.platform == "win32", "바탕화면 아이콘은 Windows 에서만")
    def test_turning_off_leaves_a_user_made_icon(self):
        lnk = self.sc.path()
        lnk.parent.mkdir(parents=True, exist_ok=True)
        lnk.write_bytes(b"user")                                      # 사용자가 직접 만든 같은 이름 파일
        self.assertEqual(self.sc.apply(False), "none")
        self.assertTrue(lnk.exists())

    def test_other_os_does_nothing(self):
        real = self.sc.WIN
        try:
            self.sc.WIN = False
            self.assertEqual(self.sc.apply(True), "none")
        finally:
            self.sc.WIN = real


if __name__ == "__main__":
    unittest.main(verbosity=2)
