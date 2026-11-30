# -*- coding: utf-8 -*-
"""경로와 사용자 설정"""
import copy
import json
import os
import sys
from pathlib import Path

VERSION = "1.0.1"
HOMEPAGE = "https://donghwan123456.github.io/mochi-pet/"
REPO_URL = "https://github.com/donghwan123456/mochi-pet"       # 새 버전 받는 곳·문의(Issues)
UPDATE_URL = HOMEPAGE + "version.json"      # {"version": "1.0.1", "url": "받는 곳", "notes": "바뀐 점"} — 하루 한 번 확인
FROZEN = getattr(sys, "frozen", False)
RES_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))   # 번들 리소스
APP_DIR = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent
# 사용자 데이터 위치.  Windows: %APPDATA%\Mochi  /  macOS: ~/Library/Application Support/Mochi  /  그 밖: ~/.config/Mochi
if sys.platform == "win32":
    DATA_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "Mochi"
elif sys.platform == "darwin":
    DATA_DIR = Path.home() / "Library" / "Application Support" / "Mochi"
else:
    DATA_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "Mochi"
DATA_DIR.mkdir(parents=True, exist_ok=True)
WORK_DIR = DATA_DIR / "workspace"      # CLI 에이전트 작업 폴더 (CLAUDE.md / AGENTS.md)
WORK_DIR.mkdir(exist_ok=True)
SETTINGS_FILE = DATA_DIR / "settings.json"
# 덩치 큰 폴더(포터블 Node 약 1GB, 동기화용 브라우저 프로필)는 로밍되지 않는 %LOCALAPPDATA% 에 둠.
# (회사 PC의 로밍 프로필은 %APPDATA% 를 로그인·로그아웃 때마다 통째로 복사함). 다른 OS 는 데이터 폴더와 같은 곳
LOCAL_DIR = (Path(os.environ.get("LOCALAPPDATA") or DATA_DIR.parent) / "Mochi") if sys.platform == "win32" else DATA_DIR
BIG_DIRS = ("node", "browser-profile")


def _temp_run():
    """압축 파일 안에서 바로 실행됐는지 (탐색기·압축 프로그램은 임시 폴더에 풀어서 실행함). 그 위치는 곧 사라지므로
    자동 실행처럼 '이 파일의 위치'를 다른 곳에 적어두는 일은 하지 않고, 꺼내서 실행하라고 안내함"""
    if not FROZEN:
        return False
    try:
        import tempfile
        exe = Path(sys.executable).resolve()
        return Path(tempfile.gettempdir()).resolve() in exe.parents or "AppTranslocation" in exe.parts
    except Exception:
        return False


TEMP_RUN = _temp_run()


def local_path(name):
    """큰 폴더의 위치. 새 위치(LOCAL_DIR)가 기본이고, 예전 버전이 DATA_DIR 에 만든 것만 있으면 그걸 그대로 씀"""
    new, old = LOCAL_DIR / name, DATA_DIR / name
    return old if (old.exists() and not new.exists()) else new


def migrate_local():
    """예전 위치의 큰 폴더를 새 위치로 옮김 (같은 드라이브라 이름만 바뀌어 즉시 끝남).
    펫 시작 때 한 번, 다른 모듈을 import 하기 전에 호출. 사용 중이라 못 옮기면 예전 위치를 계속 씀"""
    if LOCAL_DIR == DATA_DIR:
        return
    for name in BIG_DIRS:
        old, new = DATA_DIR / name, LOCAL_DIR / name
        try:
            if old.exists() and not new.exists():
                LOCAL_DIR.mkdir(parents=True, exist_ok=True)
                os.rename(old, new)
        except OSError:
            pass

PROVIDERS = {
    "claude_cli": "Claude (구독 로그인)",
    "claude_api": "Claude (API 키)",
    "codex_cli": "ChatGPT (구독 로그인)",
    "openai_api": "OpenAI (API 키)",
}

DEFAULTS = {
    "setup_done": False,
    "pet": {"name": "모찌", "character": "mochi", "city": "서울"},
    "app": {
        "autostart": False,            # 윈도우 로그인 시 자동 실행 (사용자가 켜야 함)
        "desktop_icon": True,          # 바탕화면에 모찌 아이콘 (Windows, 첫 설정에서 기본 켜짐. 지우면 꺼짐으로 바뀜)
        "hide_on_fullscreen": True,    # 전체화면 앱·발표·게임 중에는 숨기기 (방해 금지)
        "hide_from_capture": False,    # 화면 공유·녹화·캡처에 펫과 대화창이 안 찍히게 (일정 제목 등이 남에게 보이지 않도록)
        "hotkey": "ctrl+alt+m",        # 어디서든 대화창 열기/닫기 (비우면 끔)
        "check_updates": True,         # 하루 한 번 새 버전 확인 (버전 번호만 받아옴)
    },
    "briefing": {
        "enabled": True,               # 하루 한 번 일정·날씨 브리핑 (AI 호출 없음)
        "interests": "",               # 관심 분야 (쉼표 구분). 있으면 AI + 웹 검색으로 그날 소식 브리핑
    },
    "ai": {
        "provider": "",
        "speed": "balanced",           # fast | balanced | smart  → 모델·생각 깊이 조합 (providers.py)
        "claude_api_key": "",
        "claude_model": "",            # API 키 방식에서만 쓰는 직접 지정 (비우면 speed 에 맞춰 자동)
        "openai_api_key": "",
        "openai_model": "",
        "claude_cmd": "",
        "codex_cmd": "",
    },
    "calendar": {
        "mode": "none",          # none | oauth | ical
        "ical_url": "",
        "calendars": ["primary"],
        "lookahead_days": 14,
        "refresh_minutes": 5,
    },
    # 웹(ChatGPT/Claude) 대화 자동 가져오기: 실험 기능. 두 서비스 약관이 자동 접속을 금지하므로
    # 사용자가 안내문을 읽고 직접 켜고(enabled) 동의(consent)한 경우에만 돌아감
    "websync": {
        "enabled": False,
        "consent": False,
        "sites": ["chatgpt", "claude"],
        "interval_min": 240,
        "limit": 10,
        "last": 0,
    },
    "local_import": {"enabled": False},    # 이 PC의 Claude Code / Codex 기록에서 기억 뽑기 (연결된 AI로 전송됨 → 동의 필요)
    "share_memory": False,                 # 다른 AI 앱(Claude 앱·Claude Code·Codex)에 기억 도구(MCP) 등록
    "bridge": {"http": False},             # 브라우저 확장용 로컬 수신 포트 (개발용, 기본 꺼짐)
    "reminders": {
        "days_before": [2, 1, 0],
        "day_notice_time": "09:00",
        "minutes_before": [60, 10],
    },
}


def _same_kind(a, b):
    def num(x):
        return isinstance(x, (int, float)) and not isinstance(x, bool)
    return (num(a) and num(b)) or type(a) is type(b)


def _merge(base, over):
    """기본값 위에 저장된 값을 덮음. 종류가 다른 값(글자여야 할 곳에 숫자, 묶음이어야 할 곳에 null 등)은 버리고 기본값을 씀
    → 손으로 고쳤거나 깨진 설정 파일 때문에 펫이 아예 안 켜지는 일을 막음"""
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        elif k in out and out[k] is not None and not _same_kind(out[k], v):
            continue
        else:
            out[k] = v
    return out


def load():
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}
    cfg = _merge(DEFAULTS, data)
    # 예전 버전에서 올라온 설정: 그때는 기억 공유(MCP 등록)가 묻지 않고 자동으로 됐으므로, 지금 상태를 그대로 '켜짐'으로 보여줌
    # (끄면 등록을 해제함). 새로 설치한 사람은 기본 꺼짐.
    if data.get("setup_done") and "share_memory" not in data:
        cfg["share_memory"] = True
        cfg["upgraded"] = True         # 한 번 안내하기 위한 표시
    # 예전 버전이 기본값으로 넣어두던 모델 이름은 사용자가 고른 게 아니므로 비움 → '답변 속도' 설정이 적용됨
    if "speed" not in (data.get("ai") if isinstance(data.get("ai"), dict) else {}):
        if cfg["ai"].get("claude_model") == "claude-opus-5-5":
            cfg["ai"]["claude_model"] = ""
        if cfg["ai"].get("openai_model") == "gpt-5.5":
            cfg["ai"]["openai_model"] = ""
    return cfg


def save(cfg):
    """임시 파일에 쓰고 교체 → 쓰는 도중 꺼져도 설정 파일이 깨지지 않음"""
    tmp = SETTINGS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, SETTINGS_FILE)


def resource(name):
    """번들된 리소스 → 없으면 앱 폴더"""
    for base in (RES_DIR, APP_DIR):
        p = base / name
        if p.exists():
            return p
    return RES_DIR / name
