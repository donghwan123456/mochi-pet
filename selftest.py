# -*- coding: utf-8 -*-
"""자가 점검: 배포 파일(exe / app)에 필요한 부품이 다 들어 있고 이 컴퓨터에서 동작하는지 창 없이 확인

  Mochi.exe --selftest 결과.json        (소스: python mochi.pyw --selftest 결과.json)

사용자 데이터는 건드리지 않음: 시작할 때 데이터 폴더를 임시 폴더로 돌려놓고 시험함.
결과는 JSON 파일로 남기고(창 없는 프로그램이라 화면 출력이 없음), 전부 통과하면 종료 코드 0.
"""
import json
import os
import platform
import sys
import tempfile
import traceback

MODULES = ("settings", "osapi", "proc", "diag", "ui", "characters", "sprite", "memory", "memory_import", "mcp_server",
           "reminders", "briefing", "dnd", "autostart", "shortcut", "hotkey", "nudges", "gcal", "weather", "bridge", "websync",
           "local_import", "integrations", "providers", "chat_ui", "setup_ui")

ICS = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//mochi//selftest//KO\r\nBEGIN:VEVENT\r\nUID:selftest-1\r\n"
       "DTSTART:20261201T010000Z\r\nDTEND:20261201T020000Z\r\nRRULE:FREQ=DAILY;COUNT=3\r\nSUMMARY:점검\r\n"
       "END:VEVENT\r\nBEGIN:VEVENT\r\nUID:selftest-2\r\nDTSTART;TZID=Asia/Seoul:20261205T090000\r\n"
       "DTEND;TZID=Asia/Seoul:20261205T100000\r\nSUMMARY:시간대 점검\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")


def run(argv):
    out_path = None
    if "--selftest" in argv:
        i = argv.index("--selftest")
        if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
            out_path = argv[i + 1]
    # 사용자 데이터 보호: 여기서부터의 모든 파일 작업은 임시 폴더 안에서
    sandbox = tempfile.mkdtemp(prefix="mochi_selftest_")
    for k in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME"):
        os.environ[k] = sandbox
    isolated = None
    try:        # 실제 펫과 같은 조건으로 시험: 다른 프로그램에 펫의 임시 폴더를 물려주지 않는 설정을 먼저 적용
        import proc
        isolated = proc.isolate_bundle()
    except Exception:
        pass
    checks = []

    def check(name, fn):
        try:
            detail = fn()
            checks.append({"name": name, "ok": True, "detail": str(detail or "")[:200]})
        except BaseException as e:      # noqa: BLE001  (SystemExit 포함: 부품 하나가 프로그램을 끝내버려도 기록)
            checks.append({"name": name, "ok": False,
                           "detail": (type(e).__name__ + ": " + str(e))[:300] + " | " + traceback.format_exc().strip().splitlines()[-2][:160]})

    def imports():
        import importlib
        for m in MODULES:
            importlib.import_module(m)
        return f"{len(MODULES)} modules"

    def resources():
        import settings
        need = ["prompts/system.md", "prompts/export_memory.md", "characters/mochi/info.json"]
        missing = [n for n in need if not settings.resource(n).exists()]
        if missing:
            raise FileNotFoundError(", ".join(missing))
        import characters
        chars = characters.load_all()
        if len(chars) < 8:
            raise RuntimeError(f"캐릭터 {len(chars)}개뿐")
        return f"{len(chars)} characters, data dir sandboxed={str(settings.DATA_DIR).startswith(sandbox)}"

    def prompt():
        import copy
        import providers
        import settings
        text = providers.system_prompt(copy.deepcopy(settings.DEFAULTS))
        for tag in ("<<REMEMBER", "<<REMIND", "<<ADD_EVENT", "<<FORGET"):
            if tag not in text:
                raise RuntimeError(f"{tag} 설명이 없음")
        return f"{len(text)} chars"

    def ical():
        import datetime as dt
        import icalendar
        import recurring_ical_events
        cal = icalendar.Calendar.from_ical(ICS.encode("utf-8"))
        t0 = dt.datetime(2026, 11, 30, tzinfo=dt.timezone.utc)
        evs = recurring_ical_events.of(cal).between(t0, t0 + dt.timedelta(days=10))
        if len(evs) != 4:
            raise RuntimeError(f"일정 {len(evs)}개 (반복 3 + 시간대 1 = 4개여야 함)")
        # 시간대 자료(tzdata)가 같이 들어 있는지: 서울 09:00 = UTC 00:00
        seoul = [e for e in evs if str(e.get("UID")) == "selftest-2"][0]["DTSTART"].dt
        if seoul.astimezone(dt.timezone.utc).hour != 0:
            raise RuntimeError(f"시간대 변환이 틀림: {seoul!r}")
        import gcal
        if not hasattr(gcal, "fetch_ical"):
            raise RuntimeError("gcal.fetch_ical 없음")
        return "icalendar " + getattr(icalendar, "__version__", "?") + ", tz ok"

    def google():
        from googleapiclient.discovery import build
        import google_auth_oauthlib.flow  # noqa: F401
        svc = build("calendar", "v3", developerKey="selftest", cache_discovery=False)      # 네트워크 없이, 들어 있는 설명 문서로
        if not hasattr(svc, "events"):
            raise RuntimeError("calendar v3 설명 문서가 없음")
        return "calendar v3 ok"

    def sdks():
        import anthropic
        import openai
        import requests
        import websocket  # noqa: F401
        return f"anthropic {anthropic.__version__}, openai {openai.__version__}, requests {requests.__version__}"

    def memory_roundtrip():
        import memory
        m = memory.Memory(load_log=False)
        if not m.remember("자가 점검용 사실 하나"):
            raise RuntimeError("remember 실패")
        m.remember("자동으로 모은 사실", auto=True)
        m2 = memory.Memory(load_log=False)
        if "자가 점검용 사실 하나" not in m2.facts or not m2.auto_facts:
            raise RuntimeError("다시 읽기 실패")
        m2.forget("자가 점검용 사실 하나")
        return "explicit + auto stores ok"

    def reminders_roundtrip():
        import reminders
        clean, added, _, errors = reminders.process('맞춰놨어! <<REMIND {"text": "점검", "in_minutes": 5}>>')
        if clean != "맞춰놨어!" or len(added) != 1 or errors:
            raise RuntimeError(f"{clean!r} {added} {errors}")
        return "tag → reminders.json ok"

    def mcp():
        import mcp_server
        r = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = [t["name"] for t in r["result"]["tools"]]
        if names != ["remember", "recall", "list_memories", "forget"]:
            raise RuntimeError(str(names))
        return "4 tools"

    def helper():
        """(Windows 배포 파일만) 같이 묶인 작은 기억 도구 exe 가 들어 있고, 실제로 떠서 응답하는지"""
        import subprocess
        import time
        import settings
        if not (settings.FROZEN and sys.platform == "win32"):
            return "skipped (source run or not Windows)"
        exe = settings.resource("mcp/MochiMemory.exe")
        if not exe.exists():
            raise FileNotFoundError("mcp/MochiMemory.exe 가 묶음에 없음")
        req = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
               "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "selftest", "version": "1"}}}
        t0 = time.time()
        p = subprocess.Popen([str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out, _ = p.communicate((json.dumps(req) + "\n").encode("utf-8"), timeout=90)
        reply = json.loads(out.decode("utf-8").splitlines()[0])
        if "result" not in reply:
            raise RuntimeError(f"initialize 응답이 이상함: {str(reply)[:120]}")
        return f"{exe.stat().st_size // 1024} KB, answered in {time.time() - t0:.1f}s, exit {p.returncode}"

    def ai_tools():
        """AI 연결 도구를 찾고 띄우는 부품이 이 환경에서 동작하는지 (설치 여부는 PC마다 다르므로 '없음'도 통과. AI 호출은 하지 않음)"""
        import copy
        import providers
        import settings
        cfg = copy.deepcopy(settings.DEFAULTS)
        found = {}
        for key in ("claude_cli", "codex_cli"):
            cls = providers.CLASSES[key]
            found[key] = bool(cls.cmd(cfg))
        env = providers.clean_env() if hasattr(providers, "clean_env") else {}
        leaked = [k for k in env if k.upper().startswith(("ANTHROPIC_", "OPENAI_", "CLAUDE_CODE_"))
                  and k.upper() != "CLAUDE_CODE_GIT_BASH_PATH"]
        if leaked:
            raise RuntimeError(f"다른 AI 설정이 섞여 들어감: {leaked[:5]}")
        return f"claude={'found' if found['claude_cli'] else 'not installed'}, codex={'found' if found['codex_cli'] else 'not installed'}"

    def system():
        import dnd
        import osapi
        import proc
        import settings
        leak = proc.inherited_dll_dir()
        if settings.FROZEN and sys.platform == "win32" and (not isolated or leak):
            raise RuntimeError(f"펫의 임시 폴더가 다른 프로그램에 물려짐 (isolated={isolated}, dir={leak!r})")
        return (f"dnd={dnd.state()} idle={proc.idle_seconds():.0f}s battery={proc.system_state()['on_battery']} "
                f"typing={osapi.typing_now()} mouse={osapi.mouse_down()} isolated={isolated}")

    def window():
        """창을 화면에 보이지 않게 만들어 그리기까지 해봄 (Tk·이미지 부품 확인)"""
        import tkinter as tk
        import characters
        import osapi
        import sprite
        root = tk.Tk()
        try:
            root.withdraw()
            bg = osapi.setup_pet_window(root)
            root.withdraw()
            c = tk.Canvas(root, width=120, height=120, bg=bg, highlightthickness=0)
            c.pack()
            n = 0
            for info in characters.load_all():
                if info.get("sprite_path"):
                    sp = sprite.Sprite(info["sprite_path"], 1.0, pixel=bool(info.get("pixel")))
                    img, w, h = sp.frame(1.0, 1.0, False)
                    c.create_image(60, 110, image=img, anchor="s")
                    n += 1
            c.create_text(60, 20, text="가나다 abc", font=(osapi.FONT, -13, "bold"))
            root.update_idletasks()
            area = osapi.work_area(root)
            return f"tk {root.tk.call('info', 'patchlevel')}, {n} sprites, work area {area}, bg {bg}"
        finally:
            root.destroy()

    for name, fn in (("modules import", imports), ("bundled resources", resources), ("system prompt", prompt),
                     ("ical parsing", ical), ("google calendar client", google), ("ai sdks", sdks),
                     ("memory files", memory_roundtrip), ("reminder tags", reminders_roundtrip), ("mcp tools", mcp),
                     ("memory helper exe", helper), ("ai tool lookup", ai_tools), ("system probes", system),
                     ("window + sprites", window)):
        check(name, fn)

    version = "?"
    try:
        import settings
        version = settings.VERSION
    except Exception:
        pass
    result = {"ok": all(c["ok"] for c in checks), "version": version, "frozen": bool(getattr(sys, "frozen", False)),
              "platform": platform.platform(), "python": platform.python_version(), "checks": checks}
    text = json.dumps(result, ensure_ascii=False, indent=1)
    try:
        if out_path:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(text)
        else:
            print(text)
    except Exception:
        pass
    try:
        import shutil
        shutil.rmtree(sandbox, ignore_errors=True)
    except Exception:
        pass
    return 0 if result["ok"] else 1
