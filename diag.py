# -*- coding: utf-8 -*-
"""진단: 창 없이 도는 프로그램이라 오류가 눈에 안 보이니 파일에 남기고, 필요하면 한 번에 묶어 내보냄

- log_error(where): 지금 처리 중인 예외를 error.log 에 (한 번 실행에 위치마다 5건, 전체 80건까지. 파일은 약 200KB에서 교체)
- log(msg): 정보 한 줄 (예: 답변 속도 숫자). 대화 내용·기억·일정 제목은 절대 적지 않음
- export(...): error.log + 환경 정보(info.txt)를 zip 하나로. 사용자 폴더 경로와 주소는 가려서 적음
"""
import datetime as dt
import os
import platform
import re
import sys
import threading
import traceback
import zipfile
from pathlib import Path

import settings

ERROR_LOG = settings.DATA_DIR / "error.log"
OLD_LOG = settings.DATA_DIR / "error.old.log"
_lock = threading.Lock()
_count = {}
_total = 0


def scrub(text):
    """개인 정보가 섞일 수 있는 부분을 가림: 사용자 홈 경로 → ~, 주소는 호스트까지만"""
    text = str(text)
    for home in {str(Path.home()), os.environ.get("USERPROFILE", "")}:
        if home and len(home) > 3:
            text = text.replace(home, "~").replace(home.replace("\\", "/"), "~").replace(home.replace("\\", "\\\\"), "~")
    return re.sub(r"(https?://[^/\s'\"]+)[^\s'\"]*", r"\1/…", text)


def _write(line):
    try:
        with _lock:
            if ERROR_LOG.exists() and ERROR_LOG.stat().st_size > 200_000:
                os.replace(ERROR_LOG, OLD_LOG)
            with ERROR_LOG.open("a", encoding="utf-8") as f:
                f.write(line)
    except Exception:
        pass


def log(msg):
    _write(f"{dt.datetime.now().isoformat(timespec='seconds')} {scrub(msg)}\n")


def log_error(where="", exc_info=None):
    global _total
    n = _count[where] = _count.get(where, 0) + 1
    _total += 1
    if n > 5 or _total > 80:            # 같은 오류가 매 프레임 반복돼도 파일을 채우지 않게
        return
    try:
        text = "".join(traceback.format_exception(*exc_info)) if exc_info else traceback.format_exc()
    except Exception:
        text = "(오류 내용을 읽지 못함)"
    _write(f"--- {dt.datetime.now().isoformat(timespec='seconds')} {where}\n{scrub(text)}\n")


def install_hooks():
    """잡히지 않은 예외(메인·작업 스레드)도 파일에 남김"""
    sys.excepthook = lambda *info: log_error("uncaught", info)
    threading.excepthook = lambda a: log_error(f"thread {getattr(a.thread, 'name', '')}",
                                               (a.exc_type, a.exc_value, a.exc_traceback))


def _size(p):
    try:
        if p.is_dir():
            return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
        return p.stat().st_size
    except OSError:
        return 0


def info_text(cfg, extra=None):
    """환경 요약. 내용(대화·기억·일정·키)은 넣지 않고 종류·개수·크기만"""
    ai = cfg.get("ai", {})
    cal = cfg.get("calendar", {})
    ws = cfg.get("websync", {})
    lines = [
        f"모찌 버전: {settings.VERSION} ({'exe' if settings.FROZEN else '소스'})",
        f"시각: {dt.datetime.now().isoformat(timespec='seconds')}",
        f"OS: {platform.platform()}",
        f"Python: {platform.python_version()}",
        f"AI 연결 방식: {ai.get('provider') or '없음'} / 속도: {ai.get('speed')}",
        f"캘린더 방식: {cal.get('mode')}",
        f"웹 대화 가져오기: {'켜짐' if ws.get('enabled') and ws.get('consent') else '꺼짐'} (주기 {ws.get('interval_min')}분)",
        f"로컬 기록에서 기억: {'켜짐' if cfg.get('local_import', {}).get('enabled') else '꺼짐'} / "
        f"기억 공유: {'켜짐' if cfg.get('share_memory') else '꺼짐'}",
        f"자동 실행: {cfg.get('app', {}).get('autostart')} / 방해 금지: {cfg.get('app', {}).get('hide_on_fullscreen')} / "
        f"캡처 제외: {cfg.get('app', {}).get('hide_from_capture')} / 단축키: {cfg.get('app', {}).get('hotkey') or '없음'}",
    ]
    for k, v in (extra or {}).items():
        lines.append(f"{k}: {v}")
    lines.append("")
    lines.append("데이터 폴더 (이름과 크기만):")
    for base in {settings.DATA_DIR, settings.LOCAL_DIR}:
        try:
            for p in sorted(base.iterdir()):
                lines.append(f"  {p.name}{'/' if p.is_dir() else ''}  {_size(p) / 1024:,.0f} KB")
        except OSError:
            pass
    return scrub("\n".join(lines))


def export(cfg, dest_dir=None, extra=None):
    """진단 묶음(zip)을 만들어 그 경로를 돌려줌. 기본 위치는 바탕화면"""
    dest = Path(dest_dir) if dest_dir else Path.home() / "Desktop"
    if not dest.exists():
        dest = Path.home()
    out = dest / f"Mochi-진단-{dt.datetime.now().strftime('%Y%m%d-%H%M')}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("info.txt", info_text(cfg, extra))
        for p in (ERROR_LOG, OLD_LOG):
            if p.exists():
                try:
                    z.writestr(p.name, scrub(p.read_text(encoding="utf-8", errors="replace")))
                except OSError:
                    pass
    return out
