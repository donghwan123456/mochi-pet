# -*- coding: utf-8 -*-
"""대화 기록 + 기억(사실) 저장"""
import datetime as dt
import json

from settings import DATA_DIR

FACTS = DATA_DIR / "memory.json"
LOG = DATA_DIR / "chat_log.jsonl"
MAX_FACTS = 200


class Memory:
    def __init__(self):
        try:
            self.facts = json.loads(FACTS.read_text(encoding="utf-8"))
        except Exception:
            self.facts = []
        self.recent = []            # [(role, text)]  AI 문맥용
        self.history = []           # [{"t","role","text"}] 대화창 표시용
        self._load_recent()

    def _load_recent(self):
        try:
            lines = LOG.read_text(encoding="utf-8").splitlines()[-300:]
        except Exception:
            return
        for line in lines:
            try:
                d = json.loads(line)
                self.history.append(d)
            except Exception:
                pass
        self.recent = [(d["role"], d["text"]) for d in self.history[-40:]]

    def log(self, role, text):
        item = {"t": dt.datetime.now().isoformat(timespec="seconds"), "role": role, "text": text}
        self.recent.append((role, text))
        self.recent = self.recent[-40:]
        self.history.append(item)
        self.history = self.history[-300:]
        with LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")

    def remember(self, fact):
        fact = fact.strip().strip('"').strip()
        if not fact or fact in self.facts:
            return False
        self.facts.append(fact)
        self.facts = self.facts[-MAX_FACTS:]
        self._save()
        return True

    def forget(self, fact):
        if fact in self.facts:
            self.facts.remove(fact)
            self._save()

    def clear(self):
        self.facts = []
        self.recent = []
        self.history = []
        self._save()
        try:
            LOG.unlink()
        except Exception:
            pass

    def _save(self):
        FACTS.write_text(json.dumps(self.facts, ensure_ascii=False, indent=1), encoding="utf-8")

    def context(self, turns=6):
        out = []
        if self.facts:
            out.append("기억하고 있는 것:")
            out += [f"- {f}" for f in self.facts[-60:]]
        if self.recent:
            out.append("최근 대화:")
            for role, text in self.recent[-turns * 2:]:
                who = "사용자" if role == "user" else "나"
                out.append(f"{who}: {text[:200]}")
        return "\n".join(out) if out else "(기억하는 것 없음, 첫 대화)"
