"""The eval's automatic permission policy (T4).

The eval runs the real tools, but nobody is there to answer prompts, so this policy decides:
  - file tools that change files are approved only when the path is inside the run's copy;
  - reads outside the copy are refused (the eval never needs them);
  - web_search and web_fetch are approved (the address checks still apply);
  - run_command is approved unless a risky pattern matches, in which case it is refused.

Nothing is ever saved as a project permission: the policy never reaches the store.

Attributes:
    FILE_WRITE_TOOLS: Tools that change files.
    FILE_READ_TOOLS: Tools that only read files.
    WEB_TOOLS: Tools that reach the web.
"""

from __future__ import annotations

from pydantic import BaseModel

from occ.permissions import PermissionDecision, PermissionManager, find_warning
from occ.tools.base import Tool, ToolContext
from occ.tools.files import inside_project, resolve_path

FILE_WRITE_TOOLS: frozenset[str] = frozenset({"write_file", "edit_file"})
FILE_READ_TOOLS: frozenset[str] = frozenset({"read_file", "glob", "grep"})
WEB_TOOLS: frozenset[str] = frozenset({"web_search", "web_fetch"})


class EvalPermissions(PermissionManager):
    """A PermissionManager with no prompt: every decision comes from the policy above."""

    def __init__(self) -> None:
        """Set up with no prompt, no yolo and no store, so nothing can be saved."""
        super().__init__(ask=None, yolo=False, store=None)

    def check(self, tool: Tool, args: BaseModel, ctx: ToolContext) -> PermissionDecision:
        """Decide by the policy in the module docstring.

        Args:
            tool: The tool being called.
            args: The validated arguments.
            ctx: The run's context (its project root is the run's copy).

        Returns:
            The decision. Refusals use 'denied_by_user', so the agent and the audit treat them
            exactly like a user's 'no'.
        """
        if not tool.needs_permission(args, ctx):
            return PermissionDecision(True, "no_permission_needed")
        if tool.name == "run_command":
            risky = find_warning(tool.risk_text(args)) is not None
            return PermissionDecision(not risky, "denied_by_user" if risky else "once")
        if tool.name in WEB_TOOLS:
            return PermissionDecision(True, "once")
        if tool.name in FILE_WRITE_TOOLS | FILE_READ_TOOLS:
            path_text = getattr(args, "path", None) or "."
            inside = inside_project(resolve_path(path_text, ctx), ctx)
            if tool.name in FILE_READ_TOOLS and getattr(args, "pattern", "").find("..") != -1:
                inside = False
            return PermissionDecision(inside, "once" if inside else "denied_by_user")
        return PermissionDecision(False, "denied_by_user")
