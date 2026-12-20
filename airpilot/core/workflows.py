"""Workflow recording, replay storage, and local JSONL audit log."""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from airpilot.core.config import APP_DIR
from airpilot.core.models import AgentAction, StepRecord


@dataclass
class SavedWorkflow:
    id: str
    name: str
    prompt: str
    created_at: float
    steps: list[dict[str, Any]] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    provider: str = ""
    model: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SavedWorkflow:
        return cls(
            id=str(data["id"]),
            name=str(data.get("name", data["id"])),
            prompt=str(data.get("prompt", "")),
            created_at=float(data.get("created_at", time.time())),
            steps=list(data.get("steps", [])),
            tags=list(data.get("tags", [])),
            provider=str(data.get("provider", "")),
            model=str(data.get("model", "")),
        )


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower().strip()).strip("-")
    return slug[:40] or "workflow"


class WorkflowStore:
    """Stores replayable action workflows in ~/.airpilot/workflows/."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = base_dir or (APP_DIR / "workflows")
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def save(
        self,
        name: str,
        prompt: str,
        actions: list[AgentAction],
        provider: str = "",
        model: str = "",
    ) -> SavedWorkflow:
        ts = time.time()
        wf_id = f"{_slugify(name)}-{int(ts)}"
        wf = SavedWorkflow(
            id=wf_id,
            name=name.strip() or prompt[:48] or wf_id,
            prompt=prompt,
            created_at=ts,
            steps=[a.to_dict() for a in actions],
            provider=provider,
            model=model,
        )
        path = self.base_dir / f"{wf_id}.json"
        path.write_text(json.dumps(wf.to_dict(), indent=2), encoding="utf-8")
        return wf

    def list_all(self) -> list[SavedWorkflow]:
        workflows: list[SavedWorkflow] = []
        for path in sorted(self.base_dir.glob("*.json"), reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                workflows.append(SavedWorkflow.from_dict(data))
            except Exception:
                continue
        workflows.sort(key=lambda w: w.created_at, reverse=True)
        return workflows

    def load(self, wf_id: str) -> SavedWorkflow | None:
        path = self.base_dir / f"{wf_id}.json"
        if not path.exists():
            return None
        return SavedWorkflow.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def delete(self, wf_id: str) -> bool:
        path = self.base_dir / f"{wf_id}.json"
        if path.exists():
            path.unlink()
            return True
        return False


class AuditLogger:
    """Appends structured action records to a daily JSONL audit file."""

    def __init__(self, base_dir: Path | None = None, enabled: bool = True) -> None:
        self.base_dir = base_dir or (APP_DIR / "audit")
        self.enabled = enabled
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _today_file(self) -> Path:
        stamp = time.strftime("%Y-%m-%d")
        return self.base_dir / f"audit-{stamp}.jsonl"

    def log(self, task_id: str, record: StepRecord, active_app: str = "") -> None:
        if not self.enabled:
            return
        payload = {
            "task_id": task_id,
            "timestamp": record.timestamp,
            "status": record.status,
            "note": record.note,
            "latency_ms": round(record.latency_ms, 1),
            "provider": record.provider,
            "model": record.model,
            "active_app": active_app,
            "action": record.action,
        }
        with self._today_file().open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload) + "\n")

    def recent(self, limit: int = 100) -> list[dict[str, Any]]:
        files = sorted(self.base_dir.glob("audit-*.jsonl"), reverse=True)
        items: list[dict[str, Any]] = []
        for path in files:
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except Exception:
                continue
            for line in reversed(lines):
                if not line.strip():
                    continue
                try:
                    items.append(json.loads(line))
                except Exception:
                    continue
                if len(items) >= limit:
                    return items
        return items
