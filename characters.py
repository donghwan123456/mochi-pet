# -*- coding: utf-8 -*-
"""캐릭터 목록: 기본 캐릭터(characters/<id>/) + 사용자가 추가한 캐릭터(%APPDATA%\\Mochi\\characters\\<id>/)"""
import json
import re
import time
from pathlib import Path

from settings import DATA_DIR, resource

USER_DIR = DATA_DIR / "characters"
ORDER = ["mochi", "keoni", "muneo", "meongi", "nyangi", "yaguni", "ilgaemi", "nenebot"]
DEFAULT_VOICE = "다정하고 귀여운 반말. 짧게, 느낌표를 자주 써."


def _read(sub, user):
    info = sub / "info.json"
    if not info.exists():
        return None
    try:
        c = json.loads(info.read_text(encoding="utf-8"))
    except Exception:
        return None
    # 모양이 어긋난 캐릭터 하나(이름이 없거나 형식이 다름) 때문에 펫 전체가 안 켜지는 일이 없게 그 캐릭터만 건너뜀
    if not isinstance(c, dict) or not isinstance(c.get("name"), str) or not c["name"].strip():
        return None
    if not isinstance(c.get("sprite") or "", str):
        return None
    for k in ("tagline", "story", "traits"):        # 글이어야 할 칸에 null·숫자가 들어 있으면 빈 글로
        if not isinstance(c.get(k), str):
            c[k] = ""
    if not isinstance(c.get("voice"), str) or not c["voice"].strip():
        c["voice"] = DEFAULT_VOICE
    if not isinstance(c.get("lines"), dict):
        c.pop("lines", None)
    c["id"] = sub.name
    c["user"] = user
    c["dir"] = str(sub)
    c["sprite_path"] = str(sub / c["sprite"]) if c.get("sprite") else None
    c.setdefault("tagline", "")
    c.setdefault("story", "")
    c.setdefault("traits", "")
    c.setdefault("voice", DEFAULT_VOICE)
    c.setdefault("pixel", False)
    return c


def load_all():
    out = []
    base = resource("characters")
    if base.exists():
        for sub in base.iterdir():
            c = _read(sub, False)
            if c:
                out.append(c)
    if USER_DIR.exists():
        for sub in sorted(USER_DIR.iterdir()):
            c = _read(sub, True)
            if c:
                out.append(c)

    def key(c):
        return (ORDER.index(c["id"]) if c["id"] in ORDER else 50 + c["user"], c["name"])
    out.sort(key=key)
    return out


def get(cid):
    allc = load_all()
    for c in allc:
        if c["id"] == cid:
            return c
    if allc:
        return allc[0]
    # 캐릭터 폴더를 하나도 읽지 못한 경우에도 (코드로 그리는) 기본 모찌로 계속 동작
    return {"id": "mochi", "name": "모찌", "user": False, "dir": "", "sprite_path": None, "tagline": "", "story": "",
            "traits": "", "voice": DEFAULT_VOICE, "pixel": False}


def add_custom(image_path, name=None, story=""):
    """사용자 이미지를 새 캐릭터로 저장. 반환: id"""
    from sprite import clean_image
    im = clean_image(image_path)
    stem = Path(image_path).stem
    name = (name or stem)[:12]
    cid = "user_" + re.sub(r"[^a-z0-9]+", "", stem.lower())[:12] + "_" + str(int(time.time()))[-5:]
    d = USER_DIR / cid
    d.mkdir(parents=True, exist_ok=True)
    im.save(d / "sprite.png")
    pixel = max(im.size) <= 96
    info = {"name": name, "tagline": "내가 추가한 캐릭터",
            "story": story or f"'{stem}' 이미지로 만든 나만의 캐릭터예요.",
            "traits": "", "voice": DEFAULT_VOICE, "sprite": "sprite.png", "pixel": pixel}
    (d / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return cid


def update_custom(cid, **fields):
    d = USER_DIR / cid
    info = d / "info.json"
    if not info.exists():
        return
    data = json.loads(info.read_text(encoding="utf-8"))
    data.update({k: v for k, v in fields.items() if v is not None})
    info.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def remove_custom(cid):
    import shutil
    d = USER_DIR / cid
    if d.exists() and d.parent == USER_DIR:
        shutil.rmtree(d, ignore_errors=True)
