"""Self-learning skill memory: caches successful goals/actions for <5ms instant recall and injects learned hints."""

from __future__ import annotations

import difflib
import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from airpilot.core.config import APP_DIR
from airpilot.core.models import ActionType, AgentAction

SAFE_REPLAY_ACTIONS = {
    ActionType.OPEN_APP,
    ActionType.HOTKEY,
    ActionType.KEY,
    ActionType.TYPE,
    ActionType.WAIT,
    ActionType.CLIPBOARD_SET,
    ActionType.TOOL_CALL,
}


def normalize_goal(goal: str) -> str:
    txt = re.sub(r"[!?,.;:\"'`~@#$%^&*()\[\]{}<>/\\|_+=—–\-।॥،؟…]+", " ", goal.lower())
    txt = re.sub(r"\s+", " ", txt).strip()
    for prefix in (
        "please ",
        "kindly ",
        "plz ",
        "can you ",
        "could you ",
        "would you ",
        "hey airpilot ",
        "airpilot ",
        "bhai ",
        "bro ",
        "zara ",
        "कृपया ",
        "भाई ",
    ):
        if txt.startswith(prefix):
            txt = txt[len(prefix) :].strip()
    return txt


_INTENT_SYNONYMS: dict[str, str] = {
    "naya": "new",
    "nayi": "new",
    "naye": "new",
    "नया": "new",
    "नई": "new",
    "nueva": "new",
    "nouveau": "new",
    "टैब": "tab",
    "tabs": "tab",
    "pestaña": "tab",
    "band": "close",
    "kat": "close",
    "बंद": "close",
    "cerrar": "close",
    "fermer": "close",
    "reopen": "reopen",
    "restore": "reopen",
    "snap": "split",
    "baaye": "left",
    "baya": "left",
    "daaye": "right",
    "daya": "right",
    "स्क्रीनशॉट": "screenshot",
    "capture": "screenshot",
    "private": "incognito",
    "download": "downloads",
    "url": "address",
    "clipboard": "clipboard",
    "copied": "clipboard",
    "sab": "all",
    "everything": "all",
    "saara": "all",
    "agla": "next",
    "pichla": "previous",
    "prev": "previous",
    "reload": "refresh",
    "dup": "duplicate",
}

_STOP_INTENT_WORDS = {
    "a", "an", "the", "my", "to", "in", "on", "of", "for", "with", "this", "that", "it",
    "open", "take", "show", "focus", "go", "kholo", "khol", "chalao", "chalu", "karo", "kar",
    "lo", "le", "do", "de", "dikhao", "batao", "pe", "par", "mein", "me", "and", "or",
    "select", "switch", "window", "screen", "current", "browser", "please", "plz", "pls",
}


def canonical_intent_tokens(text: str) -> set[str]:
    """Normalize multilingual phrasing into canonical desktop intent tokens for cross-language recall."""
    norm = normalize_goal(text)
    tokens: set[str] = set()
    for raw_w in norm.split():
        mapped = _INTENT_SYNONYMS.get(raw_w, raw_w)
        if mapped in _STOP_INTENT_WORDS or len(mapped) < 2:
            continue
        tokens.add(mapped)
    return tokens


@dataclass
class LearnedSkill:
    key: str
    goal: str
    active_app: str
    actions: list[dict[str, Any]]
    success_count: int = 1
    fail_count: int = 0
    last_used: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LearnedSkill:
        return cls(
            key=str(data["key"]),
            goal=str(data.get("goal", "")),
            active_app=str(data.get("active_app", "")),
            actions=list(data.get("actions", [])),
            success_count=int(data.get("success_count", 1)),
            fail_count=int(data.get("fail_count", 0)),
            last_used=float(data.get("last_used", time.time())),
        )


class SkillMemory:
    """Learns from every completed run so repeated commands replay in <5ms without waiting on an LLM."""

    def __init__(self, path: Path | None = None, max_skills: int = 250, seed_defaults: bool = True) -> None:
        self.path = path or (APP_DIR / "learned_skills.json")
        self.max_skills = max_skills
        self._skills: dict[str, LearnedSkill] = {}
        self._load()
        if seed_defaults:
            self._seed_builtin_skills()

    def _seed_builtin_skills(self) -> None:
        """Pre-train common everyday desktop workflows (adds missing presets without overwriting user skills)."""
        presets = [
            ("take a screenshot", [{"action": "hotkey", "keys": ["win", "shift", "s"], "label": "Screenshot tool"}]),
            ("screenshot lo", [{"action": "hotkey", "keys": ["win", "shift", "s"], "label": "Screenshot tool"}]),
            ("split window left", [{"action": "hotkey", "keys": ["win", "left"], "label": "Snap left"}]),
            ("split window right", [{"action": "hotkey", "keys": ["win", "right"], "label": "Snap right"}]),
            ("open task manager", [{"action": "hotkey", "keys": ["ctrl", "shift", "esc"], "label": "Task Manager"}]),
            ("open emoji picker", [{"action": "hotkey", "keys": ["win", "."], "label": "Emoji picker"}]),
            ("reopen closed tab", [{"action": "hotkey", "keys": ["ctrl", "shift", "t"], "label": "Reopen tab"}]),
            ("focus address bar", [{"action": "hotkey", "keys": ["ctrl", "l"], "label": "Focus URL bar"}]),
            ("address bar pe jao", [{"action": "hotkey", "keys": ["ctrl", "l"], "label": "Focus URL bar"}]),
            ("open new incognito window", [{"action": "hotkey", "keys": ["ctrl", "shift", "n"], "label": "Incognito window"}]),
            ("open downloads", [{"action": "hotkey", "keys": ["ctrl", "j"], "label": "Downloads"}]),
            ("open browser history", [{"action": "hotkey", "keys": ["ctrl", "h"], "label": "History"}]),
            ("open clipboard history", [{"action": "hotkey", "keys": ["win", "v"], "label": "Clipboard history"}]),
            ("open action center", [{"action": "hotkey", "keys": ["win", "a"], "label": "Quick Settings"}]),
            ("open notifications", [{"action": "hotkey", "keys": ["win", "n"], "label": "Notifications"}]),
            ("switch to next tab", [{"action": "hotkey", "keys": ["ctrl", "tab"], "label": "Next tab"}]),
            ("switch to previous tab", [{"action": "hotkey", "keys": ["ctrl", "shift", "tab"], "label": "Previous tab"}]),
            ("refresh page", [{"action": "hotkey", "keys": ["f5"], "label": "Refresh"}]),
            ("select all and copy", [
                {"action": "hotkey", "keys": ["ctrl", "a"], "label": "Select all"},
                {"action": "hotkey", "keys": ["ctrl", "c"], "label": "Copy"},
            ]),
            ("select everything and copy", [
                {"action": "hotkey", "keys": ["ctrl", "a"], "label": "Select all"},
                {"action": "hotkey", "keys": ["ctrl", "c"], "label": "Copy"},
            ]),
            ("duplicate current tab", [
                {"action": "hotkey", "keys": ["ctrl", "l"], "label": "Select URL"},
                {"action": "hotkey", "keys": ["alt", "enter"], "label": "Open in new tab"},
            ]),
        ]
        added = False
        for goal, acts in presets:
            norm = normalize_goal(goal)
            key = f"{norm}||"
            if key not in self._skills:
                self._skills[key] = LearnedSkill(key=key, goal=norm, active_app="", actions=acts, success_count=2)
                added = True
        if added:
            self._save()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            dirty = False
            for item in raw if isinstance(raw, list) else []:
                sk = LearnedSkill.from_dict(item)
                # Purge poisoned/incomplete cached actions (e.g. open_app with empty text)
                if any(
                    (a.get("action") == "open_app" and not str(a.get("text", "")).strip())
                    or (a.get("action") == "type" and not str(a.get("text", "")))
                    or (a.get("action") == "hotkey" and not a.get("keys"))
                    for a in sk.actions
                ):
                    dirty = True
                    continue
                self._skills[sk.key] = sk
            if dirty:
                self._save()
        except Exception:
            self._skills = {}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            ordered = sorted(self._skills.values(), key=lambda s: (s.success_count, s.last_used), reverse=True)[: self.max_skills]
            self.path.write_text(json.dumps([s.to_dict() for s in ordered], indent=2), encoding="utf-8")
        except Exception:
            pass

    def is_cacheable(self, actions: list[AgentAction]) -> bool:
        """Only cache deterministic valid sequences (reject incomplete empty open_app/type/hotkey)."""
        if not actions or len(actions) > 8:
            return False
        for a in actions:
            if a.action not in SAFE_REPLAY_ACTIONS:
                return False
            if a.action == ActionType.OPEN_APP and not a.text.strip():
                return False
            if a.action == ActionType.TYPE and not a.text:
                return False
            if a.action == ActionType.HOTKEY and not a.keys:
                return False
            if a.action == ActionType.KEY and not a.key.strip():
                return False
        return True

    def learn(self, goal: str, active_app: str, actions: list[AgentAction]) -> bool:
        if not self.is_cacheable(actions):
            return False
        norm = normalize_goal(goal)
        if len(norm) < 3:
            return False
        key = f"{norm}||{active_app.lower().strip()}"
        existing = self._skills.get(key)
        serialized = [a.to_dict() for a in actions]
        if existing is not None:
            existing.actions = serialized
            existing.success_count += 1
            existing.fail_count = 0
            existing.last_used = time.time()
        else:
            self._skills[key] = LearnedSkill(
                key=key,
                goal=norm,
                active_app=active_app.lower().strip(),
                actions=serialized,
            )
        self._save()
        return True

    def recall(self, goal: str, active_app: str = "", min_similarity: float = 0.88) -> list[AgentAction] | None:
        norm = normalize_goal(goal)
        if not norm or not self._skills:
            return None
        app_low = active_app.lower().strip()

        # 1. Exact match (app-specific first, then app-agnostic)
        for cand_key in (f"{norm}||{app_low}", f"{norm}||"):
            sk = self._skills.get(cand_key)
            if sk and sk.fail_count == 0:
                sk.last_used = time.time()
                return [AgentAction.from_dict(a) for a in sk.actions]

        # 2. High-confidence fuzzy match
        best: LearnedSkill | None = None
        best_score = 0.0
        for sk in self._skills.values():
            if sk.fail_count > 0:
                continue
            if sk.active_app and app_low and sk.active_app != app_low:
                # App-agnostic open_app/hotkey skills still match across windows
                if not all(a.get("action") in {"open_app", "hotkey"} for a in sk.actions):
                    continue
            ratio = difflib.SequenceMatcher(None, norm, sk.goal).ratio()
            if ratio >= min_similarity and ratio > best_score:
                best = sk
                best_score = ratio
        if best is not None:
            best.last_used = time.time()
            return [AgentAction.from_dict(a) for a in best.actions]

        # 3. Cross-language canonical intent match (e.g. Hindi "naya incognito kholo" -> "open new incognito window")
        goal_tokens = canonical_intent_tokens(norm)
        if goal_tokens:
            best_intent: LearnedSkill | None = None
            best_jaccard = 0.0
            for sk in self._skills.values():
                if sk.fail_count > 0:
                    continue
                if sk.active_app and app_low and sk.active_app != app_low:
                    if not all(a.get("action") in {"open_app", "hotkey"} for a in sk.actions):
                        continue
                sk_tokens = canonical_intent_tokens(sk.goal)
                if not sk_tokens:
                    continue
                union = goal_tokens | sk_tokens
                jaccard = len(goal_tokens & sk_tokens) / len(union)
                if jaccard >= 0.85 and jaccard > best_jaccard:
                    best_intent = sk
                    best_jaccard = jaccard
            if best_intent is not None:
                best_intent.last_used = time.time()
                return [AgentAction.from_dict(a) for a in best_intent.actions]
        return None

    def mark_failed(self, goal: str, active_app: str = "") -> None:
        norm = normalize_goal(goal)
        for key, sk in list(self._skills.items()):
            if sk.goal == norm and (not sk.active_app or sk.active_app == active_app.lower().strip()):
                sk.fail_count += 1
        self._save()

    def relevant_hints(self, goal: str, limit: int = 3) -> str:
        norm = normalize_goal(goal)
        if not norm or not self._skills:
            return ""
        scored: list[tuple[float, LearnedSkill]] = []
        for sk in self._skills.values():
            if sk.fail_count > 0:
                continue
            r = difflib.SequenceMatcher(None, norm, sk.goal).ratio()
            if r >= 0.45:
                scored.append((r, sk))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        lines = []
        for _r, sk in scored[:limit]:
            steps = " -> ".join(f"{a.get('action')}({a.get('text') or a.get('keys') or ''})" for a in sk.actions[:4])
            lines.append(f"- '{sk.goal}': {steps}")
        return "\n".join(lines)
