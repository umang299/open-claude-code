"""ToolRegistry: the set of tools available in a session, looked up by name."""

from __future__ import annotations

from typing import Any

from occ.config import ShellKind
from occ.tools.base import Tool
from occ.tools.files import FILE_TOOLS
from occ.tools.shell import RunCommandTool
from occ.tools.web import WEB_TOOLS


def default_tools(shell_kind: ShellKind = "powershell") -> list[Tool]:
    """Every tool occ ships with, in the order the model sees them. `shell_kind` is
    ShellConfig.kind: it selects the run_command backend."""
    return [
        RunCommandTool(shell_kind),
        *(cls() for cls in FILE_TOOLS),
        *(cls() for cls in WEB_TOOLS),
    ]


class ToolRegistry:
    """Holds the tools for one session. Names must be unique."""

    def __init__(self, tools: list[Tool]) -> None:
        """Register `tools` in order (the order the model sees). Raises ValueError on a duplicate
        name."""
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            if tool.name in self._tools:
                raise ValueError(f"duplicate tool name: {tool.name!r}")
            self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        """Return the tool called `name`, or None if there is no such tool."""
        return self._tools.get(name)

    def names(self) -> list[str]:
        """Tool names in registration order, for error messages such as 'Available tools: ...'."""
        return list(self._tools)

    def schemas(self) -> list[dict[str, Any]]:
        """The OpenAI tool dicts for every tool, in registration order."""
        return [tool.schema() for tool in self._tools.values()]
