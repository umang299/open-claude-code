"""ToolRegistry: the set of tools available in a session, looked up by name."""

from __future__ import annotations

from typing import Any

from occ.tools.base import Tool
from occ.tools.files import FILE_TOOLS
from occ.tools.shell import RunCommandTool
from occ.tools.web import WEB_TOOLS


def default_tools() -> list[Tool]:
    """Create every tool occ ships with.

    Returns:
        New tool instances, in the order the model sees them: run_command, the file tools, then
        the web tools.
    """
    return [
        RunCommandTool(),
        *(cls() for cls in FILE_TOOLS),
        *(cls() for cls in WEB_TOOLS),
    ]


class ToolRegistry:
    """Holds the tools for one session. Names must be unique."""

    def __init__(self, tools: list[Tool]) -> None:
        """Register tools in order (the order the model sees).

        Args:
            tools: The tools, usually `default_tools()`.

        Raises:
            ValueError: Two tools have the same name.
        """
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            if tool.name in self._tools:
                raise ValueError(f"duplicate tool name: {tool.name!r}")
            self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        """Look up a tool by name.

        Args:
            name: The tool name the model called.

        Returns:
            The tool, or None if there is no such tool.
        """
        return self._tools.get(name)

    def tools(self) -> list[Tool]:
        """List the tools, for building a registry with one more (the skill tool).

        Returns:
            The tools in registration order.
        """
        return list(self._tools.values())

    def names(self) -> list[str]:
        """List the tool names, for the system prompt and 'Available tools: ...' errors.

        Returns:
            The names in registration order.
        """
        return list(self._tools)

    def schemas(self) -> list[dict[str, Any]]:
        """Build the tool schemas sent with every chat request.

        Returns:
            One OpenAI tool dict per tool, in registration order.
        """
        return [tool.schema() for tool in self._tools.values()]
