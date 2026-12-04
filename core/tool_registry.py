"""Tool registry: every capability JARVIS can use is a manifest + a handler.

Manifest: name, description, input JSON schema, risk tier, tags, scopes, timeout, profiles, required config.
Availability is explicit and explained (/tools). Nothing executes from here: execution is only possible through
core/tool_runner.run_tool, which enforces policy, approval, validation, timeouts and audit.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

RISKS = ("read", "low", "medium", "high", "forbidden")
PROFILES = ("render-free", "local-full")


@dataclass
class Tool:
    name: str
    description: str
    handler: Callable[[dict, Any], Awaitable[Any]]
    input_schema: dict = field(default_factory=lambda: {"type": "object", "properties": {}})
    risk: str = "read"
    tags: frozenset = frozenset()
    scopes: tuple = ()
    timeout_s: float = 10.0
    profiles: tuple = PROFILES
    requires_env: tuple = ()          # env var NAMES that must be set for the tool to be usable
    reversible: bool = False
    source: str = "builtin"           # builtin | http | openapi | mcp | plugin
    enabled: bool = True

    def __post_init__(self) -> None:
        if self.risk not in RISKS:
            raise ValueError(f"unknown risk tier {self.risk!r}")


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool, replace: bool = False) -> None:
        if tool.name in self._tools and not replace:
            raise ValueError(f"tool {tool.name!r} already registered")
        self._tools[tool.name] = tool

    def unregister(self, name: str) -> None:
        self._tools.pop(name, None)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def all(self) -> list[Tool]:
        return sorted(self._tools.values(), key=lambda t: t.name)

    @staticmethod
    def availability(tool: Tool, profile: str) -> tuple[bool, str]:
        if not tool.enabled:
            return False, "disabled by the owner"
        if tool.risk == "forbidden":
            return False, "forbidden by policy"
        if profile not in tool.profiles:
            return False, f"not available in the {profile} profile"
        missing = [n for n in tool.requires_env if not os.getenv(n, "").strip()]
        if missing:
            return False, "not configured (set " + ", ".join(missing) + ")"
        return True, ""

    def describe(self, profile: str) -> list[str]:
        out = []
        for t in self.all():
            ok, why = self.availability(t, profile)
            out.append(f"{'on ' if ok else 'off'} {t.name} [{t.risk}]: {t.description}" + ("" if ok else f" ({why})"))
        return out


def validate_args(schema: dict, args: Any) -> str | None:
    """Minimal JSON-schema subset (type/required/properties/enum/maxLength/minimum/maximum). Returns an error or None."""
    def check(sch: dict, val: Any, path: str) -> str | None:
        t = sch.get("type")
        types = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}
        if t in types:
            if isinstance(val, bool) and t in ("integer", "number"):
                return f"{path}: expected {t}"
            if not isinstance(val, types[t]):
                return f"{path}: expected {t}"
        if "enum" in sch and val not in sch["enum"]:
            return f"{path}: must be one of {sch['enum']}"
        if isinstance(val, str) and len(val) > sch.get("maxLength", 10_000):
            return f"{path}: too long"
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            if "minimum" in sch and val < sch["minimum"]:
                return f"{path}: below minimum"
            if "maximum" in sch and val > sch["maximum"]:
                return f"{path}: above maximum"
        if t == "object" or "properties" in sch:
            for req in sch.get("required", []):
                if req not in val:
                    return f"{path}.{req}: required"
            props = sch.get("properties", {})
            if sch.get("additionalProperties") is False:
                for k in val:
                    if k not in props:
                        return f"{path}.{k}: not allowed"
            for k, sub in props.items():
                if k in val:
                    err = check(sub, val[k], f"{path}.{k}")
                    if err:
                        return err
        return None
    return check(schema, args, "args")


REGISTRY = ToolRegistry()
