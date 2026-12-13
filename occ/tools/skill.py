"""The `skill` tool: returns a skill's instructions and folder so the model can follow them.

Reading instructions changes nothing, so the tool never asks for permission. Anything a skill
asks for (running its script, writing a file) goes through the normal tools and their
permission prompts. The tool is registered only when at least one skill is loaded: no skills
means no tool and no index, so the token cost is zero. Guide section 3.4.

Attributes:
    DESCRIPTION: The tool description sent to the model on every request.
    MAX_FOLDER_ENTRIES: How many folder entries the output lists.
    MAX_NAMES_IN_ERROR: How many skill names an unknown-name error lists.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, Field

from occ.skills.loader import SKILL_FILE
from occ.skills.model import Skill
from occ.skills.registry import SkillRegistry
from occ.tools.base import Tool, ToolContext, ToolResult

DESCRIPTION: str = (
    "Load the instructions of a skill listed under 'Skills' in your instructions. "
    "Call it before doing a task that matches a skill."
)
MAX_FOLDER_ENTRIES: int = 20
MAX_NAMES_IN_ERROR: int = 15


# Arguments of skill. A comment, not a docstring: pydantic would copy a docstring into the schema
# the model reads on every request (occ/tools/README.md, "The Args docstring trap").
class SkillArgs(BaseModel):  # noqa: D101 - a docstring would be sent to the model
    name: str = Field(description="the skill's name")


class SkillTool(Tool):
    """Returns one skill's instructions, its folder and the files in it."""

    name: ClassVar[str] = "skill"
    description: ClassVar[str] = DESCRIPTION
    Args: ClassVar[type[BaseModel]] = SkillArgs

    def __init__(self, registry: SkillRegistry) -> None:
        """Serve the skills of one session.

        Args:
            registry: The session's skills.
        """
        self._registry = registry

    def needs_permission(self, args: BaseModel, ctx: ToolContext) -> bool:
        """Never ask: reading instructions changes nothing.

        Args:
            args: The call's arguments.
            ctx: The session.

        Returns:
            False.
        """
        return False

    def describe_call(self, args: BaseModel) -> str:
        """Summarise the call for the UI.

        Args:
            args: The call's arguments.

        Returns:
            'skill <name>'.
        """
        assert isinstance(args, SkillArgs)
        return f"skill {args.name}"

    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        """Return the skill's header and body, or an error naming the available skills.

        Args:
            args: The call's arguments.
            ctx: The session (for the output limit).

        Returns:
            The result. The name is matched exactly after trimming spaces, a leading '/' and
            letter case, since small models often add them.
        """
        assert isinstance(args, SkillArgs)
        wanted = args.name.strip().lstrip("/").strip().lower()
        skill = self._registry.get(wanted)
        if skill is None:
            names = self._registry.names()
            listed = ", ".join(names[:MAX_NAMES_IN_ERROR])
            if len(names) > MAX_NAMES_IN_ERROR:
                listed += f", and {len(names) - MAX_NAMES_IN_ERROR} more"
            return ToolResult(
                f'ERROR: there is no skill called "{args.name}". Available skills: {listed}',
                is_error=True,
            )
        header = [
            f"Skill: {skill.name}   (source: {skill.source})",
            f"Folder: {skill.folder}",
            f"Files in folder: {_folder_listing(skill.folder)}",
            "Use the folder path above for any file or script this skill mentions.",
            "---",
        ]
        return ToolResult("\n".join(header) + "\n" + skill_body(skill, self.output_limit(ctx)))


def skill_body(skill: Skill, max_chars: int) -> str:
    """A skill's body as the model sees it: cut at `max_chars`, with a pointer to the rest.

    The start is kept (instructions are read in order), cut at a line break when one is near.

    Args:
        skill: The skill.
        max_chars: The most body characters to keep (agent.tool_output_limits["skill"]).

    Returns:
        The body, or its start followed by a note saying how to read the rest.
    """
    body = skill.body
    if len(body) <= max_chars:
        return body
    head = body[:max_chars]
    newline = head.rfind("\n")
    if newline >= max_chars * 0.8:  # do not throw away more than a fifth to end on a line
        head = head[:newline]
    path = skill.folder / SKILL_FILE
    return (
        head.rstrip()
        + f"\n[... rest of SKILL.md not shown; read it with read_file {path} if needed]"
    )


def slash_command_message(skill: Skill, request: str, max_chars: int) -> str:
    """The user message `/<skill-name> [arguments]` sends: the skill's instructions inline.

    It is an ordinary user message, so the history stays append-only and the model does not
    need to call the `skill` tool.

    Args:
        skill: The skill the user ran.
        request: What the user typed after the skill name (may be empty).
        max_chars: The body is cut like the tool's output.

    Returns:
        The message text (guide T4).
    """
    return (
        f'Use the skill "{skill.name}" for this request. Its instructions are below.\n'
        f"Skill folder: {skill.folder}\n"
        "<skill>\n"
        f"{skill_body(skill, max_chars)}\n"
        "</skill>\n"
        "\n"
        f"Request: {request.strip() or '(no further details)'}"
    )


def _folder_listing(folder: Path) -> str:
    """List a skill folder's entries (not recursive), sorted, folders marked with '/'.

    Args:
        folder: The skill folder.

    Returns:
        The first `MAX_FOLDER_ENTRIES` names joined with ', ', plus a count of the rest.
    """
    try:
        entries = sorted(folder.iterdir(), key=lambda entry: entry.name)
    except OSError as exc:
        return f"(cannot list the folder: {exc.strerror or exc})"
    names = [entry.name + ("/" if entry.is_dir() else "") for entry in entries]
    listed = ", ".join(names[:MAX_FOLDER_ENTRIES])
    if len(names) > MAX_FOLDER_ENTRIES:
        listed += f", and {len(names) - MAX_FOLDER_ENTRIES} more"
    return listed
