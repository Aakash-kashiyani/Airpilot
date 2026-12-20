"""Extensible tool registry (custom Python tools + declarative JSON/MCP-style command tools)."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


@dataclass(slots=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any]], str]


class ToolRegistry:
    """Allows plugins and power-users to expose fast direct tools alongside GUI actions."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self._register_builtins()

    def _register_builtins(self) -> None:
        import datetime

        self.register(
            ToolSpec(
                name="current_time",
                description="Return the local system date and time in ISO format.",
                parameters={"type": "object", "properties": {}},
                handler=lambda _args: datetime.datetime.now().astimezone().isoformat(),
            )
        )

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def list_tools(self) -> list[ToolSpec]:
        return list(self._tools.values())

    def tool_descriptions(self) -> str:
        if not self._tools:
            return "(no custom tools registered)"
        lines = []
        for t in self._tools.values():
            lines.append(f"- {t.name}: {t.description}")
        return "\n".join(lines)

    def execute(self, name: str, args: dict[str, Any]) -> str:
        spec = self._tools.get(name)
        if spec is None:
            return f"Unknown tool: {name}"
        try:
            return str(spec.handler(args or {}))
        except Exception as exc:
            return f"Tool '{name}' failed: {exc}"

    def load_json_tools(self, path: Path) -> int:
        """Load declarative shell/MCP-style tool definitions from ~/.airpilot/tools.json."""
        if not path.exists():
            return 0
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return 0
        loaded = 0
        for item in data.get("tools", []) if isinstance(data, dict) else []:
            name = str(item.get("name", "")).strip()
            cmd_template = str(item.get("command", "")).strip()
            if not name or not cmd_template:
                continue

            def _make_handler(template: str) -> Callable[[dict[str, Any]], str]:
                def _run(args: dict[str, Any]) -> str:
                    rendered = template.format(**{k: str(v) for k, v in args.items()})
                    proc = subprocess.run(rendered, shell=True, capture_output=True, text=True, timeout=20, errors="replace")
                    out = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
                    return out.strip()[:3000]

                return _run

            self.register(
                ToolSpec(
                    name=name,
                    description=str(item.get("description", cmd_template)),
                    parameters=dict(item.get("parameters") or {"type": "object", "properties": {}}),
                    handler=_make_handler(cmd_template),
                )
            )
            loaded += 1
        return loaded
