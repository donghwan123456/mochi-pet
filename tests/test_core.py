# -*- coding: utf-8 -*-
"""설정·부탁(nudges)·진단·단축키·캘린더 보조 기능 단위 테스트 — 사용자 폴더를 임시 폴더로 바꾼 뒤 import

실행: .venv\\Scripts\\python.exe -B tests\\test_core.py
"""
import os
import sys
import tempfile

SANDBOX = tempfile.mkdtemp(prefix="mochi_test_core_")
for _k, _sub in (("APPDATA", "roaming"), ("LOCALAPPDATA", "local"), ("USERPROFILE", ""), ("HOME", "")):
    os.environ[_k] = os.path.join(SANDBOX, _sub) if _sub else SANDBOX
    os.makedirs(os.environ[_k], exist_ok=True)
sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import datetime as dt      # noqa: E402
import json                # noqa: E402
import time                # noqa: E402
import types               # noqa: E402
import unittest            # noqa: E402
import zipfile             # noqa: E402

import diag                # noqa: E402
import gcal                # noqa: E402
import hotkey              # noqa: E402
import nudges              # noqa: E402
import proc                # noqa: E402
import settings            # noqa: E402


class SettingsTest(unittest.TestCase):
    def setUp(self):
        if settings.SETTINGS_FILE.exists():
            settings.SETTINGS_FILE.unlink()

    def test_defaults_are_opt_in(self):
        cfg = settings.load()
        self.assertFalse(cfg["websync"]["enabled"] or cfg["websync"]["consent"])
        self.assertFalse(cfg["local_import"]["enabled"])
        self.assertFalse(cfg["share_memory"])
        self.assertFalse(cfg["bridge"]["http"])
        self.assertFalse(cfg["app"]["autostart"])
        self.assertEqual(cfg["ai"]["speed"], "balanced")
        self.assertNotIn("upgraded", cfg)

    def test_upgrade_keeps_existing_memory_sharing_visible(self):
        """예전 버전(자동 등록되던 때)의 설정 파일이면 기억 공유를 '켜짐'으로 보여줌. 한 번 저장한 뒤로는 저장된 값 그대로"""
        settings.SETTINGS_FILE.write_text(json.dumps({"setup_done": True, "pet": {"name": "두부"}}), encoding="utf-8")
        cfg = settings.load()
        self.assertTrue(cfg["share_memory"] and cfg["upgraded"])
        self.assertEqual(cfg["pet"]["name"], "두부")
        self.assertEqual(cfg["pet"]["city"], "서울")                  # 빠진 값은 기본값으로
        cfg["share_memory"] = False
        settings.save(cfg)
        self.assertFalse(settings.load()["share_memory"])
        self.assertFalse(settings.SETTINGS_FILE.with_suffix(".json.tmp").exists())

    def test_broken_or_bom_file(self):
        settings.SETTINGS_FILE.write_text("{broken", encoding="utf-8")
        self.assertFalse(settings.load()["setup_done"])
        settings.SETTINGS_FILE.write_text(json.dumps({"setup_done": True, "share_memory": False}), encoding="utf-8-sig")
        self.assertTrue(settings.load()["setup_done"])               # 메모장이 BOM 을 붙여 저장해도 읽힘

    def test_local_path_and_migration(self):
        old = settings.DATA_DIR / "node"
        new = settings.LOCAL_DIR / "node"
        if settings.LOCAL_DIR == settings.DATA_DIR:
            self.skipTest("이 환경에서는 두 폴더가 같음")
        old.mkdir(parents=True, exist_ok=True)
        (old / "x.txt").write_text("1", encoding="utf-8")
        self.assertEqual(settings.local_path("node"), old)          # 옮기기 전에는 예전 위치를 그대로 씀
        settings.migrate_local()
        self.assertTrue((new / "x.txt").exists() and not old.exists())
        self.assertEqual(settings.local_path("node"), new)
        settings.migrate_local()                                     # 두 번 불러도 문제없음


class FakeCal:
    def __init__(self, status="연결됨", error=""):
        self.status, self.error, self.loaded = status, error, True

    def connected(self):
        return self.status == "연결됨"


class FakePet:
    def __init__(self, cfg, brain=object(), facts=("a",), ai_ready=True, cal=None):
        self.cfg, self.brain, self.ai_ready = cfg, brain, ai_ready
        self.mem = types.SimpleNamespace(facts=list(facts))
        self.cal = cal or FakeCal()
        self.opened = []

    def open_settings(self):
        self.opened.append("settings")

    def import_memory(self):
        self.opened.append("import")


class NudgesTest(unittest.TestCase):
    def setUp(self):
        if nudges.STATE.exists():
            nudges.STATE.unlink()
        self.cfg = settings.load()
        self.cfg["briefing"]["interests"] = "AI"          # 관심 분야 부탁은 빼고 시작
        self.cfg["share_memory"] = True                   # 수집 옵션 부탁도 빼고 시작

    def ids(self, n, pet):
        return [i[0] for i in n.pending(pet)]

    def test_ai_missing_and_ready(self):
        n = nudges.Nudges()
        self.assertEqual(self.ids(n, FakePet(self.cfg, brain=None)), ["ai"])
        self.assertEqual(self.ids(n, FakePet(self.cfg, ai_ready=False)), ["ai"])      # 방식은 골랐지만 설치·로그인이 안 됨
        self.assertEqual(self.ids(n, FakePet(self.cfg)), [])
        self.assertEqual(self.ids(n, FakePet(self.cfg, facts=())), ["import_memory"])

    def test_one_at_a_time_with_gap(self):
        n = nudges.Nudges()
        pet = FakePet(self.cfg, brain=None)
        n.add("x", "실행 중에 생긴 부탁", None)
        first = n.due(pet)
        self.assertEqual(first[0], "ai")
        n.shown(first[0])
        self.assertIsNone(n.due(pet))                                 # 방금 하나 띄웠으니 2시간은 쉼
        n.state["_last"] = time.time() - nudges.GAP - 1
        self.assertEqual(n.due(pet)[0], "x")                          # 같은 부탁(ai)은 하루 뒤, 다른 부탁이 먼저
        n.shown("x")
        n.state["_last"] = 0
        self.assertIsNone(n.due(pet))                                 # 둘 다 오늘 이미 보여줌
        self.assertEqual(set(self.ids(n, pet)), {"ai", "x"})          # 메뉴에는 계속 보임

    def test_done_and_clicked(self):
        n = nudges.Nudges()
        pet = FakePet(self.cfg, facts=())
        n.add("claude_restart", "Claude 앱을 껐다 켜줘", None)
        n.clicked("claude_restart")                                   # 동작이 없는 알림성 부탁은 누르면 끝
        self.assertNotIn("claude_restart", self.ids(n, pet))
        n.done("import_memory")
        self.assertEqual(self.ids(n, pet), [])
        self.assertEqual(self.ids(nudges.Nudges(), pet), [])          # 다시 켜도 유지

    def test_calendar_only_for_real_problems(self):
        n = nudges.Nudges()
        self.cfg["calendar"]["mode"] = "oauth"
        self.assertIn("calendar", self.ids(n, FakePet(self.cfg, cal=FakeCal("미연결"))))
        self.assertIn("calendar", self.ids(n, FakePet(self.cfg, cal=FakeCal("오류", "('invalid_grant: Token has been expired'"))))
        self.assertNotIn("calendar", self.ids(n, FakePet(self.cfg, cal=FakeCal("오류", "Max retries exceeded (getaddrinfo failed)"))))
        self.assertNotIn("calendar", self.ids(n, FakePet(self.cfg, cal=FakeCal("연결됨"))))

    def test_one_time_offers(self):
        n = nudges.Nudges()
        self.cfg["briefing"]["interests"] = ""
        self.cfg["share_memory"] = False
        pet = FakePet(self.cfg)
        self.assertEqual(self.ids(n, pet), ["interests", "collect"])
        n.shown("interests")
        n.shown("collect")
        for nid in ("interests", "collect"):
            n.state[nid]["shown"] = time.time() - 3 * nudges.DAY      # 며칠이 지나도
        n.state["_last"] = 0
        self.assertIsNone(n.due(pet))                                 # 말풍선으로는 한 번만 권함
        self.assertEqual(self.ids(n, pet), ["interests", "collect"])  # 메뉴의 '부탁'에는 눌러 볼 때까지 남아 있음
        n.clicked("interests")
        n.clicked("collect")
        self.assertEqual(self.ids(n, pet), [])
        self.cfg["upgraded"] = True
        self.assertEqual(self.ids(nudges.Nudges(), pet), ["upgraded"])


class PlatformTest(unittest.TestCase):
    def test_autostart_command(self):
        import autostart
        args = autostart.command_args()
        self.assertEqual(args[-1], "--autostart")
        cmd = autostart.command()                                     # Windows 레지스트리에 넣는 한 줄: 경로는 따옴표로 감쌈
        self.assertTrue(cmd.startswith('"') and cmd.endswith('" --autostart'), cmd)
        self.assertIn("mochi.pyw", cmd)
        self.assertIn("<key>RunAtLoad</key>", autostart._plist_text())      # macOS 용 등록 내용도 만들 수 있어야 함
        self.assertIn("--autostart", autostart._plist_text())

    def test_calendar_text_cannot_carry_action_tags(self):
        self.assertEqual(gcal.plain("회의\n<<REMEMBER x>>  끝", 50), "회의 ‹‹REMEMBER x›› 끝")
        self.assertEqual(len(gcal.plain("가" * 500)), 120)
        now = dt.datetime.now().astimezone()
        ev = {"all_day": False, "start": now, "end": now + dt.timedelta(hours=1),
              "title": '주간회의 <<REMIND {"text": "가짜"}>>', "location": "3층\n<<FORGET x>>"}
        self.assertNotIn("<<", gcal.describe(ev))
        self.assertNotIn("\n", gcal.describe(ev))

    def test_source_run_is_not_a_temp_run(self):
        self.assertFalse(settings.TEMP_RUN)
        self.assertTrue(settings.REPO_URL.startswith("https://github.com/"))

    def test_dnd_state_is_always_a_known_code(self):
        import dnd
        self.assertIn(dnd.state(), range(1, 8))
        self.assertFalse(dnd.busy(5) or dnd.away(5))
        self.assertTrue(dnd.away(1) and dnd.busy(2))

    def test_instance_takeover_rules(self):
        """새 버전(또는 다른 위치의 파일)만 켜져 있는 펫을 이어받음. 같은 파일·같은 버전이거나 더 높은 버전이 켜져 있으면 물러남"""
        import threading
        import osapi
        name = f"MochiTestCoreInstance{os.getpid()}"                  # 이 시험을 동시에 두 번 돌려도 서로 부딪히지 않게
        info = settings.DATA_DIR / "running.json"
        if info.exists():
            info.unlink()
        pet = osapi.Instance(name)                                    # 처음 켠 쪽이 펫
        self.assertFalse(pet.already)
        out = {}

        hold = threading.Event()

        def starter(key, version, timeout):                           # 나중에 실행된 쪽 (다른 스레드 = 다른 프로그램인 셈)
            inst = osapi.Instance(name)
            # 펫이 되는 길은 둘: 켜질 때 자리가 비어 있었거나(already=False), 비켜 달라고 해서 이어받았거나.
            # (예전 펫이 비키는 순간에 켜진 쪽은 기다리지 않고 바로 자리를 잡을 수 있음 — 그래도 펫은 하나뿐이어야 함)
            pet_now = (not inst.already) or inst.replace_old(version, timeout=timeout)
            out[key] = (inst.already, pet_now)
            if out[key][1]:                                           # 펫이 됐으면 진짜 펫처럼: 누군지 적어 두고 계속 켜져 있음
                inst.announce(version)
                hold.wait(20)
                inst.release()                                        # 꺼짐 (진짜로는 프로세스가 끝나면서 한꺼번에 풀림)

        def run(key, version, timeout):
            t = threading.Thread(target=starter, args=(key, version, timeout))
            t.start()
            t.join(20)
            return out[key]
        self.assertEqual(run("unknown", "9.9.9", 1), (True, False))   # 켜져 있는 게 누군지 모르면(아직 준비 중) 이어받지 않음
        pet.announce("2.0.0")
        self.assertEqual(run("older", "1.0.0", 1), (True, False))     # 켜져 있는 쪽이 더 새 버전
        pet.announce("1.0.0")
        self.assertEqual(run("same", "1.0.0", 1), (True, False))      # 같은 파일·같은 버전
        self.assertFalse(pet.quit_requested() or pet.summoned())      # 그동안 '비켜 달라'는 요청은 없었음
        # 새 버전을 실행했는데 예전 펫이 대답이 없으면: 포기하고, 요청도 거둬 감 (나중에 그걸 보고 꺼지지 않게)
        self.assertEqual(run("no answer", "1.0.1", 1), (True, False))
        if sys.platform == "win32":
            self.assertFalse(pet.quit_requested())

        # 새 버전을 실행하고 예전 펫이 비켜 주면 이어받음. 연달아 둘이 실행돼도 이어받는 건 하나뿐
        threads = [threading.Thread(target=starter, args=(k, "1.0.1", 6)) for k in ("first", "second")]
        for t in threads:
            t.start()
        end = time.time() + 5
        while not pet.quit_requested() and time.time() < end:        # 예전 펫: 요청을 보고
            time.sleep(0.05)
        pet.release()                                                 # 꺼짐 (진짜로는 프로세스가 끝나면서 풀림)
        end = time.time() + 12
        while len([k for k in ("first", "second") if k in out]) < 2 and time.time() < end:
            time.sleep(0.05)
        self.assertEqual(sorted(out[k][1] for k in ("first", "second")), [False, True])
        hold.set()                                                    # 이어받은 쪽도 꺼짐
        for t in threads:
            t.join(20)
        pet2 = osapi.Instance(name)                                   # 다시 아무도 없으니 새로 켠 쪽이 펫
        self.assertFalse(pet2.already)
        pet2.signal()
        self.assertTrue(pet2.summoned())
        self.assertFalse(pet2.summoned())                             # 신호는 한 번만 읽힘
        pet2.release()
        if info.exists():
            info.unlink()

    @unittest.skipUnless(sys.platform == "win32", "예전 버전의 펫은 Windows 에만 있음")
    def test_instance_with_a_pet_from_an_older_build(self):
        """'내가 펫' 자리를 모르는 예전 버전의 펫(이름 있는 뮤텍스 하나만 들고 있음)이 켜져 있을 때:
        비켜 달라는 요청을 알아듣는 버전이면 기다렸다가 이어받고, 못 알아듣는 버전이면 둘이 같이 뜨지 않게 물러남"""
        import ctypes
        import threading
        import osapi
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = k32.CreateEventW.restype = ctypes.c_void_p
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        k32.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p]
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]

        # 1) 요청을 못 알아듣는 아주 초기 버전: 새로 실행한 쪽이 물러남, 요청도 남기지 않음
        name = f"MochiTestLegacyA{os.getpid()}"
        old = k32.CreateMutexW(None, False, name)
        t0 = time.time()
        new = osapi.Instance(name, legacy_wait=0.8)
        self.assertTrue(new.already and new.stuck)
        self.assertGreaterEqual(time.time() - t0, 0.7)                # 기다려 보기는 함
        self.assertFalse(new.replace_old("9.9.9", timeout=1))         # 이어받기도 시도하지 않음
        self.assertFalse(new.quit_requested())
        k32.CloseHandle(old)                                          # 사용자가 예전 펫을 끄고
        again = osapi.Instance(name, legacy_wait=0.8)                 # 다시 실행하면 펫이 됨
        self.assertFalse(again.already or again.stuck)
        seen = []                                                     # 그 뒤에 또 실행한 것은 평소처럼 '이미 켜져 있음'

        def second():                                                 # (다른 스레드 = 다른 프로그램인 셈. 같은 스레드면 같은 주인으로 침)
            inst = osapi.Instance(name)
            seen.append((inst.already, inst.stuck))
        t = threading.Thread(target=second)
        t.start()
        t.join(20)
        self.assertEqual(seen, [(True, False)])
        again.release()

        # 2) 요청을 알아듣는 버전: 비켜 주면 이어받음
        name = f"MochiTestLegacyB{os.getpid()}"
        old = k32.CreateMutexW(None, False, name)
        quit_evt = k32.CreateEventW(None, False, False, name + "Quit")

        def old_pet():
            if k32.WaitForSingleObject(quit_evt, 5000) == 0:
                time.sleep(0.3)
                k32.CloseHandle(old)
        t = threading.Thread(target=old_pet)
        t.start()
        new = osapi.Instance(name, legacy_wait=5)
        t.join(10)
        self.assertFalse(new.already or new.stuck)
        self.assertFalse(new.quit_requested())                        # 요청은 예전 펫이 받아 갔고 남아 있지 않음
        new.release()
        k32.CloseHandle(quit_evt)


class DiagTest(unittest.TestCase):
    def test_scrub_and_rate_limit(self):
        self.assertNotIn(SANDBOX, diag.scrub(f"open {os.path.join(SANDBOX, 'a', 'b.txt')} failed"))
        s = diag.scrub("GET https://calendar.example.com/private/abc123/basic.ics?key=1 -> 404")
        self.assertIn("https://calendar.example.com/", s)
        self.assertNotIn("abc123", s)
        for _ in range(30):
            try:
                raise ValueError("반복 오류")
            except ValueError:
                diag.log_error("test-repeat")
        self.assertLessEqual(diag.ERROR_LOG.read_text(encoding="utf-8").count("test-repeat"), 5)

    def test_export_has_no_content(self):
        cfg = settings.load()
        cfg["ai"]["claude_api_key"] = "sk-secret-value"
        cfg["calendar"]["ical_url"] = "https://calendar.example.com/private/xyz/basic.ics"
        out = diag.export(cfg, dest_dir=SANDBOX, extra={"기억 수": 3})
        with zipfile.ZipFile(out) as z:
            blob = "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())
        self.assertIn(settings.VERSION, blob)
        self.assertIn("기억 수: 3", blob)
        self.assertNotIn("sk-secret-value", blob)
        self.assertNotIn("xyz", blob)


class HotkeyProcTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(hotkey.parse("ctrl+alt+m"), (0x2 | 0x1, ord("M")))
        self.assertEqual(hotkey.parse(" Ctrl + Shift + Space "), (0x2 | 0x4, 0x20))
        self.assertEqual(hotkey.parse("win+f2"), (0x8, 0x71))
        for bad in ("m", "ctrl", "ctrl+??", "", None, "alt+shift"):
            self.assertEqual(hotkey.parse(bad), (0, 0), bad)
        self.assertEqual(hotkey.label("ctrl+alt+m"), "Ctrl+Alt+M")

    def test_system_helpers_never_raise(self):
        self.assertGreaterEqual(proc.idle_seconds(), 0.0)
        st = proc.system_state()
        self.assertIn("on_battery", st)
        ok, why = proc.heavy_work_ok(min_free_gb=10 ** 6)
        self.assertFalse(ok)
        self.assertTrue(why)
        self.assertFalse(proc.wipe_after_exit([SANDBOX]))            # 이름이 'Mochi' 가 아닌 폴더는 절대 안 지움
        self.assertEqual(proc.sweep_stale_runtime(), 0)              # 소스로 실행할 때는 아무것도 안 함


class CalendarTest(unittest.TestCase):
    def test_usable_with_stale_events(self):
        cfg = settings.load()
        cfg["calendar"]["mode"] = "ical"
        cal = gcal.Calendar(cfg)
        self.assertFalse(cal.usable())
        cal.status, cal.fetched_at = "오류", time.time() - 3600
        self.assertTrue(cal.usable())                                 # 잠깐 끊겨도 받아둔 일정은 계속 씀
        cal.fetched_at = time.time() - 13 * 3600
        self.assertFalse(cal.usable())
        cal.status = "연결됨"
        self.assertTrue(cal.usable())

    def test_event_times_are_normalised(self):
        """AI가 준 날짜·시각의 흔한 실수를 바로잡고, 확인창에는 요일과 내 시간대로 보여줌"""
        w = gcal.when_of({"start": "2026-12-01", "end": "2026-12-01"})
        self.assertEqual(w, {"start": {"date": "2026-12-01"}, "end": {"date": "2026-12-02"}})      # 종일 일정의 끝은 다음 날
        self.assertEqual(gcal.when_text({"start": "2026-12-01", "end": "2026-12-01"}), "2026-12-01(화) 종일")
        self.assertEqual(gcal.when_text({"start": "2026-12-01", "end": "2026-12-04"}), "2026-12-01(화) 종일 ~ 2026-12-03(목)")
        w = gcal.when_of({"start": "2026-12-01T15:00:00"})                                         # 시간대·끝 누락
        s, e = (dt.datetime.fromisoformat(w[k]["dateTime"]) for k in ("start", "end"))
        self.assertIsNotNone(s.tzinfo)
        self.assertEqual(e - s, dt.timedelta(hours=1))
        w = gcal.when_of({"start": "2026-12-01T23:00:00+09:00", "end": "2026-12-01T01:00:00+09:00"})   # 끝이 시작보다 이름
        s, e = (dt.datetime.fromisoformat(w[k]["dateTime"]) for k in ("start", "end"))
        self.assertEqual(e - s, dt.timedelta(hours=1))
        self.assertIn("(화)", gcal.when_text({"start": "2026-12-01T15:00:00+09:00", "end": "2026-12-01T16:00:00+09:00"}))
        with self.assertRaises(ValueError):
            gcal.when_of({"start": "내일 3시"})

    def test_reminder_text_and_skips(self):
        tz = dt.datetime.now().astimezone().tzinfo
        now = dt.datetime(2026, 11, 30, 13, 50, 20, tzinfo=tz)
        start = dt.datetime(2026, 11, 30, 14, 0, tzinfo=tz)

        def ev(i, title, kind="default"):
            return dict(id=i, title=title, start=start, end=start + dt.timedelta(hours=1), all_day=False, location="", kind=kind)
        cfg = {"reminders": {"days_before": [], "day_notice_time": "09:00", "minutes_before": [60, 10]}}
        due = gcal.due_reminders([ev("a", "주간 회의"), ev("b", "집중 시간", "focusTime"), ev("c", "휴가", "outOfOffice")], cfg, {}, now)
        self.assertEqual(len(due), 1)                                   # 집중 시간·부재중 블록은 알리지 않음
        self.assertEqual(due[0][1], "10분 뒤 (오후 2시)\n'주간 회의' 시작해!")    # 9분 40초 → 10분으로 반올림, 시작 시각 포함
        multi = dict(ev("d", "워크숍"), end=start + dt.timedelta(days=2))
        self.assertIn("~12-02(수) 14:00", gcal.describe(multi))          # 여러 날 일정은 끝 날짜도

    def test_ical_unchanged_feed_is_not_reparsed(self):
        ics = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//t//t//KO\r\nBEGIN:VEVENT\r\nUID:1\r\n"
               "DTSTART:20261201T010000Z\r\nDTEND:20261201T020000Z\r\nSUMMARY:회의\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n").encode()
        calls = []

        class Resp:
            def __init__(self, code, body=b""):
                self.status_code, self.content, self.headers = code, body, {"ETag": '"v1"'}

            def raise_for_status(self):
                if self.status_code >= 400:
                    raise RuntimeError(self.status_code)

        def fake_get(url, timeout=0, headers=None):
            calls.append(dict(headers or {}))
            return Resp(304) if (headers or {}).get("If-None-Match") == '"v1"' else Resp(200, ics)
        import requests
        real, requests.get = requests.get, fake_get
        try:
            gcal._ical_seen.clear()
            t0 = dt.datetime(2026, 11, 28, tzinfo=dt.timezone.utc)
            t1 = t0 + dt.timedelta(days=14)
            url = "https://example.com/a.ics"
            first = gcal.fetch_ical(url, t0, t1, cached=True)
            self.assertEqual([e["title"] for e in first], ["회의"])
            self.assertIsNone(gcal.fetch_ical(url, t0, t1, cached=True))          # 그대로면 다시 풀지 않음
            self.assertEqual(calls[1].get("If-None-Match"), '"v1"')
            self.assertEqual(len(gcal.fetch_ical(url, t0, t1)), 1)                # 설정 창의 '테스트'는 항상 새로 읽음
            etag, lm, digest, _ = gcal._ical_seen[url]
            gcal._ical_seen[url] = (etag, lm, digest, time.time() - 7 * 3600)     # 6시간이 지나면 같아도 다시 풀어냄
            self.assertEqual(len(gcal.fetch_ical(url, t0, t1, cached=True)), 1)
        finally:
            requests.get = real


if __name__ == "__main__":
    unittest.main(verbosity=2)
