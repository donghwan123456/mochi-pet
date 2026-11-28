# -*- coding: utf-8 -*-
"""경로와 사용자 설정"""
import copy
import json
import os
import sys
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
RES_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))   # 번들 리소스
APP_DIR = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "Mochi"           # 사용자 데이터
DATA_DIR.mkdir(parents=True, exist_ok=True)
WORK_DIR = DATA_DIR / "workspace"      # CLI 에이전트 작업 폴더 (CLAUDE.md / AGENTS.md)
WORK_DIR.mkdir(exist_ok=True)
SETTINGS_FILE = DATA_DIR / "settings.json"

PROVIDERS = {
    "claude_cli": "Claude (구독 로그인)",
    "claude_api": "Claude (API 키)",
    "codex_cli": "ChatGPT (구독 로그인)",
    "openai_api": "OpenAI (API 키)",
}

DEFAULTS = {
    "setup_done": False,
    "pet": {"name": "모찌", "character": "mochi"},
    "ai": {
        "provider": "",
        "claude_api_key": "",
        "claude_model": "claude-opus-5-5",
        "openai_api_key": "",
        "openai_model": "gpt-5.5",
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
    "reminders": {
        "days_before": [2, 1, 0],
        "day_notice_time": "09:00",
        "minutes_before": [60, 10],
    },
}


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load():
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    return _merge(DEFAULTS, data)


def save(cfg):
    SETTINGS_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def resource(name):
    """번들된 리소스 → 없으면 앱 폴더"""
    for base in (RES_DIR, APP_DIR):
        p = base / name
        if p.exists():
            return p
    return RES_DIR / name
