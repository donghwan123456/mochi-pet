# -*- coding: utf-8 -*-
"""펫의 부탁: 자동으로 못 하는 일을 사용자에게 가끔, 한 번에 하나씩만 요청

- 같은 부탁은 하루에 한 번, 부탁끼리는 최소 2시간 간격 (처음 쓰는 날 말풍선이 줄줄이 뜨지 않게)
- 말풍선은 몇 분 뒤 스스로 사라지고, 그 뒤에는 오른쪽 클릭 메뉴의 '부탁: ...'에서 다시 볼 수 있음
"""
import json
import os
import re
import time

import settings

STATE = settings.DATA_DIR / "nudges.json"
DAY = 86400
GAP = 2 * 3600          # 부탁과 부탁 사이 최소 간격
ONE_TIME = ("upgraded", "interests", "collect")     # 말풍선으로는 한 번만 띄우는 부탁 (그 뒤엔 메뉴에만)


class Nudges:
    def __init__(self):
        try:
            self.state = json.loads(STATE.read_text(encoding="utf-8"))
            if not isinstance(self.state, dict):
                self.state = {}
        except Exception:
            self.state = {}
        self.dynamic = {}     # id → (text, action)  실행 중에 생기는 부탁 (예: 웹 로그인 풀림, 다운로드된 기억 파일)

    def _save(self):
        try:
            tmp = STATE.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, STATE)
        except Exception:
            pass

    def _rec(self, nid):
        r = self.state.get(nid)
        if not isinstance(r, dict):
            r = self.state[nid] = {}
        return r

    def add(self, nid, text, action=None):
        self.dynamic[nid] = (text, action)

    def clear(self, nid):
        self.dynamic.pop(nid, None)

    def done(self, nid):
        """해결됨: 일주일 동안 다시 묻지 않음 (실행 중에 생긴 부탁이면 목록에서도 뺌)"""
        self._rec(nid)["done"] = time.time()
        self.dynamic.pop(nid, None)
        self._save()

    def shown(self, nid):
        """말풍선으로 보여줌"""
        now = time.time()
        self._rec(nid)["shown"] = now
        self.state["_last"] = now
        self._save()

    def clicked(self, nid):
        """사용자가 부탁을 눌러서 처리하러 감. 동작이 없는 알림성 부탁은 이걸로 끝"""
        self._rec(nid)["shown"] = self._rec(nid)["clicked"] = time.time()
        item = self.dynamic.get(nid)
        if item is not None and item[1] is None:
            self.dynamic.pop(nid, None)
        self._save()

    def _is_done(self, nid, now):
        d = self.state.get(nid, {}).get("done") if isinstance(self.state.get(nid), dict) else None
        return bool(d) and now - d < 7 * DAY

    def pending(self, pet):
        """[(id, text, action)] — 지금 조건이 맞는 부탁들 (오른쪽 클릭 메뉴용, 표시 주기와 무관)"""
        now = time.time()
        return [(nid, text, action) for nid, text, action in self.evaluate(pet) if not self._is_done(nid, now)]

    def due(self, pet):
        """지금 말풍선으로 띄울 부탁 하나. 없으면 None"""
        now = time.time()
        if now - float(self.state.get("_last") or 0) < GAP:
            return None
        for nid, text, action in self.evaluate(pet):
            s = self.state.get(nid) if isinstance(self.state.get(nid), dict) else {}
            if self._is_done(nid, now) or now - float(s.get("shown") or 0) < DAY:
                continue
            if nid in ONE_TIME and s.get("shown"):
                continue                # 말풍선으로는 한 번만. 그 뒤로는 누를 때까지 오른쪽 클릭 메뉴의 '부탁'에 남아 있음
            return nid, text, action
        return None

    def _open(self, nid):
        """한 번만 묻는 부탁이 아직 살아 있는지: 사용자가 눌러 볼 때까지"""
        r = self.state.get(nid)
        return not (isinstance(r, dict) and r.get("clicked"))

    def evaluate(self, pet):
        cfg = pet.cfg
        items = []
        if settings.TEMP_RUN:           # 압축 파일 안에서 바로 실행함: 그 위치는 곧 사라져서 자동 실행 등이 동작하지 않음
            items.append(("temp_run", "압축 파일 안에서 바로 실행됐어!\nMochi를 바탕화면 같은 곳에 꺼내 놓고 다시 실행해줘", None))
        ai_missing = pet.brain is None or getattr(pet, "ai_ready", None) is False
        if ai_missing:
            items.append(("ai", "AI가 아직 연결 안 됐어.\n설정에서 로그인해줘!", pet.open_settings))
        cal = cfg.get("calendar", {}).get("mode", "none")
        if cal != "none" and not pet.cal.connected() and getattr(pet.cal, "loaded", True):
            err = (pet.cal.error or "").lower()
            if pet.cal.status == "미연결":
                items.append(("calendar", "캘린더가 아직 연결 안 됐어.\n설정에서 연결해줘!", pet.open_settings))
            elif any(k in err for k in ("invalid_grant", "expired", "revoked")) \
                    or re.search(r"(?<![0-9a-z])(401|403|404)(?![0-9a-z])", err):
                # (숫자는 따로 떨어진 것만: 인터넷이 끊겼을 때의 오류 글에는 주소·메모리 번지가 섞여 있어 '…a40390' 같은 데서 걸림)
                # 인터넷이 잠깐 끊긴 오류는 부탁하지 않음 (알아서 다시 시도함). 로그인 만료·주소 오류만
                items.append(("calendar", "캘린더 연결이 풀렸어.\n설정에서 다시 연결해줘!", pet.open_settings))
        if cfg.get("upgraded") and self._open("upgraded"):       # 예전 버전에서 올라온 사람에게 한 번
            share = "지금 '다른 AI 앱과 기억 공유'가 켜져 있어." if cfg.get("share_memory") else "기억 공유는 꺼져 있어."
            items.append(("upgraded", f"업데이트로 바뀐 게 있어!\n{share} 설정 → 기억 모으기에서 켜고 끌 수 있어",
                          pet.open_settings))
        if not ai_missing and not pet.mem.facts and not self._is_done("import_memory", time.time()):
            items.append(("import_memory", "ChatGPT/Claude에 쌓인 기억을 1분이면 옮겨올 수 있어.\n클릭하면 가져오기 창 열게!",
                          pet.import_memory))
        br = cfg.get("briefing", {})
        if not ai_missing and br.get("enabled", True) and not (br.get("interests") or "").strip() \
                and self._open("interests"):                                             # 한 번만 물어봄
            items.append(("interests", "관심 분야를 알려주면 아침마다 그날 소식을 브리핑해줄게!\n(설정 → 아침 브리핑)",
                          pet.open_settings))
        if not ai_missing and not cfg.get("upgraded") and not cfg.get("share_memory") \
                and not cfg.get("local_import", {}).get("enabled") and self._open("collect"):
            items.append(("collect", "다른 AI 앱에서 한 얘기도 기억할 수 있어!\n(설정 → 기억 모으기에서 골라줘)", pet.open_settings))
        for nid, (text, action) in list(self.dynamic.items()):
            items.append((nid, text, action))
        return items
