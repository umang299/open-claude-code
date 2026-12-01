"""File tools: read_file, write_file, edit_file, glob and grep (Phase 2, T1).

Rules that every tool here follows:
  - a relative path starts at the session's cwd; every path is resolve()d first, so '..' and links
    are followed before the containment check;
  - inside the project root, reads need no permission, and a write asks once per session;
    outside the project every call asks; the protected folders (.occ, .git, .venv) always ask,
    with a warning, and are never remembered;
  - write_file and edit_file may only change an existing file the model has read in this session
    and that has not changed on disk since (read-before-write);
  - line endings and encoding (UTF-8, UTF-8 with BOM, or cp1252) are kept when a file is changed.

Tools never raise for expected problems: they return an ERROR result the model can act on.
"""

from __future__ import annotations

import codecs
import difflib
import fnmatch
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, Field

from occ.tools.base import Scope, Tool, ToolContext, ToolResult, truncate

SKIP_DIRS: frozenset[str] = frozenset(
    {".git", ".venv", "venv", "node_modules", "__pycache__", ".local", ".occ"}
)
PROTECTED_DIRS: tuple[str, ...] = (".occ", ".git", ".venv")
BINARY_SNIFF_BYTES: int = 8192
GREP_MAX_FILE_BYTES: int = 1_000_000
GLOB_LIMIT: int = 200
GREP_LIMIT: int = 100
GREP_LINE_CHARS: int = 300
NEW_FILE_PREVIEW_LINES: int = 20
DIFF_LINES: int = 30
PROTECTED_WARNING: str = "this path is in a protected folder (.occ, .git or .venv)"


# --- shared helpers -------------------------------------------------------------------------


@dataclass(frozen=True)
class Encoding:
    """How a text file is stored: its codec, whether it starts with a BOM, and its line endings."""

    name: str  # "utf-8" or "cp1252"
    bom: bool
    crlf: bool

    def describe(self) -> str:
        """For the read_file header, e.g. 'utf-8 with BOM, CRLF'."""
        bom = " with BOM" if self.bom else ""
        return f"{self.name}{bom}, {'CRLF' if self.crlf else 'LF'}"


NEW_FILE_ENCODING: Encoding = Encoding("utf-8", bom=False, crlf=False)


def resolve_path(text: str, ctx: ToolContext) -> Path:
    """A relative path is taken from the cwd, then resolve()d (so '..' and symlinks are real)."""
    candidate = Path(text)
    if not candidate.is_absolute():
        candidate = ctx.cwd / candidate
    return candidate.resolve()


def _is_within(path: Path, root: Path) -> bool:
    """True if path is root or inside it. Case-insensitive on Windows (normcase)."""
    target = Path(os.path.normcase(str(path)))
    base = Path(os.path.normcase(str(root)))
    return target == base or target.is_relative_to(base)


def inside_project(path: Path, ctx: ToolContext) -> bool:
    """True if the resolved path is inside the project root."""
    assert ctx.project_root is not None
    return _is_within(path, ctx.project_root.resolve())


def is_protected(path: Path, ctx: ToolContext) -> bool:
    """True if the path is inside the project's .occ, .git or .venv folder."""
    assert ctx.project_root is not None
    root = ctx.project_root.resolve()
    return any(_is_within(path, root / name) for name in PROTECTED_DIRS)


def is_binary(path: Path) -> bool:
    """True if the first 8 KB contain a NUL byte."""
    with path.open("rb") as handle:
        return b"\x00" in handle.read(BINARY_SNIFF_BYTES)


def read_text(path: Path) -> tuple[str, Encoding]:
    """Read a text file. Returns the text with '\\n' line endings, and how the file was stored.

    Tries UTF-8 (with or without BOM), then cp1252. Raises ValueError if neither decodes.
    """
    raw = path.read_bytes()
    bom = raw.startswith(codecs.BOM_UTF8)
    try:
        text = raw[len(codecs.BOM_UTF8) :].decode("utf-8") if bom else raw.decode("utf-8")
        name = "utf-8"
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
        name, bom = "cp1252", False
    crlf_count = text.count("\r\n")
    crlf = crlf_count > 0 and crlf_count * 2 >= text.count("\n")
    return text.replace("\r\n", "\n"), Encoding(name, bom=bom, crlf=crlf)


def write_text(path: Path, text: str, like: Encoding | None) -> None:
    """Write text (with '\\n' line endings) in the style of `like`; a new file is UTF-8, LF.

    Raises ValueError if the text cannot be stored in the file's encoding.
    """
    enc = like or NEW_FILE_ENCODING
    if enc.crlf:
        text = text.replace("\n", "\r\n")
    try:
        data = text.encode("cp1252" if enc.name == "cp1252" else "utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"the text has characters that {enc.name} cannot store: {exc}") from exc
    if enc.bom and enc.name == "utf-8":
        data = codecs.BOM_UTF8 + data
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def display_path(path: Path, ctx: ToolContext) -> str:
    """The path as shown to the model: relative to the project root when inside it."""
    assert ctx.project_root is not None
    root = ctx.project_root.resolve()
    if _is_within(path, root):
        relative = os.path.relpath(path, root)
        return "." if relative == os.curdir else relative
    return str(path)


def _state_key(path: Path) -> str:
    return os.path.normcase(str(path))


def record_read(path: Path, ctx: ToolContext) -> None:
    """Remember the file's modification time as the model last saw it."""
    ctx.read_state[_state_key(path)] = path.stat().st_mtime_ns


def read_before_write_problem(path: Path, ctx: ToolContext) -> str | None:
    """Why the file may not be changed yet, or None. Only existing files need a prior read."""
    if path.is_dir():
        return f"{path.name} is a directory, not a file"
    if not path.exists():
        return None
    recorded = ctx.read_state.get(_state_key(path))
    if recorded is None:
        return "read the file with read_file before overwriting it"
    if recorded != path.stat().st_mtime_ns:
        return "the file changed on disk since you read it; read it again with read_file"
    return None


def _cap_lines(lines: list[str], limit: int) -> str:
    if len(lines) <= limit:
        return "\n".join(lines)
    return "\n".join([*lines[:limit], f"… ({len(lines) - limit} more lines)"])


def _diff(old: str, new: str, name: str) -> list[str]:
    """Unified diff lines between two texts, without the line terminators."""
    return list(
        difflib.unified_diff(
            old.splitlines(), new.splitlines(), fromfile=name, tofile=name, lineterm="", n=3
        )
    )


def _walk_files(base: Path) -> Iterator[tuple[str, Path]]:
    """Every file under base, skipping SKIP_DIRS, as (path relative to base, full path)."""
    if base.is_file():
        yield base.name, base
        return
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            full = Path(dirpath) / name
            yield os.path.relpath(full, base), full


def _scope_path(text: str | None, ctx: ToolContext) -> Path:
    return resolve_path(text or ".", ctx)


def _error(message: str) -> ToolResult:
    return ToolResult(f"ERROR: {message}", is_error=True)


def _protected_warning(path_text: str, ctx: ToolContext) -> str | None:
    return PROTECTED_WARNING if is_protected(resolve_path(path_text, ctx), ctx) else None


# --- read_file -------------------------------------------------------------------------------


# Args models get comments, not docstrings: pydantic would send a docstring to the model as the
# schema description (occ/tools/README.md, "The Args docstring trap").
class ReadFileArgs(BaseModel):
    path: str = Field(description="file path, relative to the working directory or absolute")
    offset: int = Field(default=1, description="first line to read, 1-based")
    limit: int = Field(default=400, description="number of lines")


class ReadFileTool(Tool):
    """Reads a window of lines from a text file, with a header that says what was shown."""

    name: ClassVar[str] = "read_file"
    description: ClassVar[str] = (
        "Read lines of a text file. Returns a header line, then the text without line numbers."
    )
    Args: ClassVar[type[BaseModel]] = ReadFileArgs

    def needs_permission(self, args: BaseModel, ctx: ToolContext) -> bool:
        """Free inside the project; a read outside it asks (with no 'always')."""
        assert isinstance(args, ReadFileArgs)
        return not inside_project(resolve_path(args.path, ctx), ctx)

    def permission_key(self, args: BaseModel, ctx: ToolContext) -> str:
        """Shared by read_file, glob and grep."""
        return "files:read"

    def describe_call(self, args: BaseModel) -> str:
        """'read_file <path>'."""
        assert isinstance(args, ReadFileArgs)
        return f"read_file {args.path}"

    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        """Return a header line and the requested lines, and record the read (read-before-write).

        Directories, missing files, binary files and undecodable text are ERROR results.
        """
        assert isinstance(args, ReadFileArgs)
        target = resolve_path(args.path, ctx)
        if target.is_dir():
            return _error(f"{args.path} is a directory; use glob to list a directory")
        if not target.is_file():
            return _error(f"file not found: {args.path}")
        if is_binary(target):
            return _error(f"{args.path} is a binary file; read_file only reads text files")
        try:
            text, enc = read_text(target)
        except (OSError, ValueError) as exc:
            return _error(f"cannot read {args.path}: {exc}")
        record_read(target, ctx)

        lines = text.split("\n") if text else []
        if text.endswith("\n"):
            lines = lines[:-1]
        total = len(lines)
        start = max(1, args.offset)
        end = min(total, start + max(1, args.limit) - 1)
        window = lines[start - 1 : end] if start <= total else []
        if window:
            header_range = f"{start}-{end}"
            body = "\n".join(window)
        else:
            header_range = "0-0"
            body = "(no lines in this range)"
        header = (
            f"path: {display_path(target, ctx)}  lines {header_range} of {total}  "
            f"encoding: {enc.describe()}"
        )
        return ToolResult(truncate(f"{header}\n{body}", self.output_limit(ctx)))


# --- write_file ------------------------------------------------------------------------------


# (comment, not docstring: see ReadFileArgs)
class WriteFileArgs(BaseModel):
    path: str = Field(description="file path, relative to the working directory or absolute")
    content: str = Field(description="the complete new content of the file")


class WriteFileTool(Tool):
    """Creates or overwrites a whole file. An existing file must have been read first."""

    name: ClassVar[str] = "write_file"
    description: ClassVar[str] = (
        "Create a file or overwrite a whole file with new content. "
        "Read an existing file with read_file first."
    )
    Args: ClassVar[type[BaseModel]] = WriteFileArgs

    def needs_permission(self, args: BaseModel, ctx: ToolContext) -> bool:
        """Every write asks."""
        return True

    def permission_key(self, args: BaseModel, ctx: ToolContext) -> str:
        """Shared with edit_file: one 'this session' approval covers both."""
        return "files:edit"

    def remember_scopes(self, args: BaseModel, ctx: ToolContext) -> frozenset[Scope]:
        """'This session' only inside the project and outside the protected folders."""
        assert isinstance(args, WriteFileArgs)
        target = resolve_path(args.path, ctx)
        if inside_project(target, ctx) and not is_protected(target, ctx):
            return frozenset({Scope.SESSION})
        return frozenset()

    def warning(self, args: BaseModel, ctx: ToolContext) -> str | None:
        """A warning for .occ, .git and .venv."""
        assert isinstance(args, WriteFileArgs)
        return _protected_warning(args.path, ctx)

    def describe_call(self, args: BaseModel) -> str:
        """'write_file <path> (N lines)'."""
        assert isinstance(args, WriteFileArgs)
        return f"write_file {args.path} ({len(args.content.splitlines())} lines)"

    def validate(self, args: BaseModel, ctx: ToolContext) -> str | None:
        """Read-before-write, checked before the user is asked."""
        assert isinstance(args, WriteFileArgs)
        return read_before_write_problem(resolve_path(args.path, ctx), ctx)

    def preview(self, args: BaseModel, ctx: ToolContext) -> str | None:
        """For the prompt: the first lines of a new file, or a diff of an overwrite."""
        assert isinstance(args, WriteFileArgs)
        target = resolve_path(args.path, ctx)
        new_lines = args.content.replace("\r\n", "\n").splitlines()
        if not target.exists():
            head = f"new file {display_path(target, ctx)} ({len(new_lines)} lines)"
            shown = [f"+ {line}" for line in new_lines]
            return head + "\n" + _cap_lines(shown, NEW_FILE_PREVIEW_LINES)
        try:
            old_text, _ = read_text(target)
        except (OSError, ValueError):
            return None
        diff = _diff(old_text, args.content.replace("\r\n", "\n"), display_path(target, ctx))
        return _cap_lines(diff, DIFF_LINES) if diff else "(no change)"

    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        """Write the whole file, keeping an existing file's encoding, BOM and line endings."""
        assert isinstance(args, WriteFileArgs)
        target = resolve_path(args.path, ctx)
        problem = read_before_write_problem(target, ctx)
        if problem is not None:
            return _error(problem)
        like: Encoding | None = None
        if target.exists():
            try:
                _, like = read_text(target)
            except (OSError, ValueError) as exc:
                return _error(f"cannot read the existing file {args.path}: {exc}")
        content = args.content.replace("\r\n", "\n")
        try:
            write_text(target, content, like)
        except (OSError, ValueError) as exc:
            return _error(f"cannot write {args.path}: {exc}")
        record_read(target, ctx)
        return ToolResult(f"wrote {len(content.splitlines())} lines to {display_path(target, ctx)}")


# --- edit_file -------------------------------------------------------------------------------


# (comment, not docstring: see ReadFileArgs)
class EditFileArgs(BaseModel):
    path: str = Field(description="file path, relative to the working directory or absolute")
    old_string: str = Field(description="exact text to replace, copied from read_file output")
    new_string: str = Field(description="the text to put in its place")
    replace_all: bool = Field(default=False, description="replace every occurrence")


def _plan_edit(text: str, args: EditFileArgs) -> tuple[str | None, str, int]:
    """Return (error or None, the new text, number of replacements). Pure: changes nothing."""
    old = args.old_string.replace("\r\n", "\n")
    new = args.new_string.replace("\r\n", "\n")
    if old == "":
        return "old_string must not be empty", text, 0
    count = text.count(old)
    if count == 0:
        return (
            "old_string was not found. Copy it exactly from read_file output, including spaces.",
            text,
            0,
        )
    if count > 1 and not args.replace_all:
        return (
            f"old_string appears {count} times. Include more surrounding lines to make it "
            "unique, or set replace_all.",
            text,
            0,
        )
    if args.replace_all:
        return None, text.replace(old, new), count
    return None, text.replace(old, new, 1), 1


class EditFileTool(Tool):
    """Replaces text in an existing file the model has read. Keeps the file's line endings."""

    name: ClassVar[str] = "edit_file"
    description: ClassVar[str] = (
        "Replace exact text in an existing file. Read the file with read_file first. "
        "old_string must match exactly."
    )
    Args: ClassVar[type[BaseModel]] = EditFileArgs

    def needs_permission(self, args: BaseModel, ctx: ToolContext) -> bool:
        """Every edit asks."""
        return True

    def permission_key(self, args: BaseModel, ctx: ToolContext) -> str:
        """Shared with write_file: one 'this session' approval covers both."""
        return "files:edit"

    def remember_scopes(self, args: BaseModel, ctx: ToolContext) -> frozenset[Scope]:
        """'This session' only inside the project and outside the protected folders."""
        assert isinstance(args, EditFileArgs)
        target = resolve_path(args.path, ctx)
        if inside_project(target, ctx) and not is_protected(target, ctx):
            return frozenset({Scope.SESSION})
        return frozenset()

    def warning(self, args: BaseModel, ctx: ToolContext) -> str | None:
        """A warning for .occ, .git and .venv."""
        assert isinstance(args, EditFileArgs)
        return _protected_warning(args.path, ctx)

    def describe_call(self, args: BaseModel) -> str:
        """'edit_file <path>' (the prompt shows the diff from preview())."""
        assert isinstance(args, EditFileArgs)
        return f"edit_file {args.path}"

    def validate(self, args: BaseModel, ctx: ToolContext) -> str | None:
        """Refuse before asking: no change, not a file, not read or changed since, or an
        old_string that is missing or not unique."""
        assert isinstance(args, EditFileArgs)
        if args.old_string == args.new_string:
            return "old_string and new_string are the same; there is nothing to change"
        target = resolve_path(args.path, ctx)
        if not target.is_file():
            if target.is_dir():
                return f"{args.path} is a directory, not a file"
            return f"file not found: {args.path}; use write_file to create a new file"
        problem = read_before_write_problem(target, ctx)
        if problem is not None:
            return problem
        try:
            text, _ = read_text(target)
        except (OSError, ValueError) as exc:
            return f"cannot read {args.path}: {exc}"
        error, _, _ = _plan_edit(text, args)
        return error

    def preview(self, args: BaseModel, ctx: ToolContext) -> str | None:
        """For the prompt: the diff the edit would make, computed without writing."""
        assert isinstance(args, EditFileArgs)
        target = resolve_path(args.path, ctx)
        try:
            text, _ = read_text(target)
        except (OSError, ValueError):
            return None
        error, new_text, _ = _plan_edit(text, args)
        if error is not None:
            return None
        diff = _diff(text, new_text, display_path(target, ctx))
        return _cap_lines(diff, DIFF_LINES) if diff else "(no change)"

    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        """Check again (the file may have changed while the user decided), edit, write back in
        the file's own style, and return the diff."""
        assert isinstance(args, EditFileArgs)
        problem = self.validate(args, ctx)
        if problem is not None:
            return _error(problem)
        target = resolve_path(args.path, ctx)
        try:
            text, enc = read_text(target)
        except (OSError, ValueError) as exc:
            return _error(f"cannot read {args.path}: {exc}")
        error, new_text, count = _plan_edit(text, args)
        if error is not None:
            return _error(error)
        try:
            write_text(target, new_text, enc)
        except (OSError, ValueError) as exc:
            return _error(f"cannot write {args.path}: {exc}")
        record_read(target, ctx)
        diff = _diff(text, new_text, display_path(target, ctx))
        body = _cap_lines(diff, DIFF_LINES)
        return ToolResult(
            truncate(
                f"edited {display_path(target, ctx)}: {count} replacement(s)\n{body}",
                self.output_limit(ctx),
            )
        )


# --- glob ------------------------------------------------------------------------------------


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Turn a glob such as '**/*.py' into a regex that must match the whole relative path.

    '*' stays inside one folder, '**' crosses folders, '?' is one character, '[...]' is a class.
    Matching is case-insensitive on Windows, like the file system.
    """
    text = pattern.replace("\\", "/")
    parts: list[str] = []
    i = 0
    while i < len(text):
        if text.startswith("**/", i):
            parts.append("(?:.*/)?")
            i += 3
        elif text.startswith("**", i):
            parts.append(".*")
            i += 2
        elif text[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif text[i] == "?":
            parts.append("[^/]")
            i += 1
        elif text[i] == "[" and text.find("]", i + 1) != -1:
            close = text.find("]", i + 1)
            body = text[i + 1 : close]
            if body.startswith("!"):
                body = "^" + body[1:]
            parts.append(f"[{body}]")
            i = close + 1
        else:
            parts.append(re.escape(text[i]))
            i += 1
    flags = re.IGNORECASE if os.name == "nt" else 0
    return re.compile("".join(parts), flags)


# (comment, not docstring: see ReadFileArgs)
class GlobArgs(BaseModel):
    pattern: str = Field(description="glob pattern, for example **/*.py")
    path: str | None = Field(default=None, description="folder to search (default: working dir)")


class GlobTool(Tool):
    """Lists files whose relative path matches a glob, newest first."""

    name: ClassVar[str] = "glob"
    description: ClassVar[str] = (
        "List files matching a glob pattern such as **/*.py, newest first. "
        "Skips .git, .venv and similar folders."
    )
    Args: ClassVar[type[BaseModel]] = GlobArgs

    def needs_permission(self, args: BaseModel, ctx: ToolContext) -> bool:
        """Free inside the project, unless the pattern climbs out with '..'."""
        assert isinstance(args, GlobArgs)
        base = _scope_path(args.path, ctx)
        escapes = ".." in args.pattern.replace("\\", "/").split("/")
        return escapes or not inside_project(base, ctx)

    def permission_key(self, args: BaseModel, ctx: ToolContext) -> str:
        """Shared by read_file, glob and grep."""
        return "files:read"

    def describe_call(self, args: BaseModel) -> str:
        """'glob <pattern> in <folder>'."""
        assert isinstance(args, GlobArgs)
        return f"glob {args.pattern} in {args.path or '.'}"

    def validate(self, args: BaseModel, ctx: ToolContext) -> str | None:
        """Absolute patterns are refused: the folder goes in `path`."""
        assert isinstance(args, GlobArgs)
        if Path(args.pattern).is_absolute() or args.pattern.startswith(("/", "\\")):
            return "pattern must be relative, for example **/*.py"
        return None

    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        """Matching paths relative to the folder, newest first, at most GLOB_LIMIT."""
        assert isinstance(args, GlobArgs)
        problem = self.validate(args, ctx)
        if problem is not None:
            return _error(problem)
        base = _scope_path(args.path, ctx)
        if not base.is_dir():
            return _error(f"not a directory: {args.path or '.'}")
        regex = glob_to_regex(args.pattern)
        found: list[tuple[float, str]] = []
        for rel, full in _walk_files(base):
            rel_posix = rel.replace(os.sep, "/")
            if regex.fullmatch(rel_posix):
                found.append((full.stat().st_mtime, rel))
        if not found:
            return ToolResult("no matches")
        found.sort(key=lambda item: (-item[0], item[1]))
        shown = [rel for _, rel in found[:GLOB_LIMIT]]
        lines = shown[:]
        if len(found) > GLOB_LIMIT:
            lines.append(f"({len(found) - GLOB_LIMIT} more not shown)")
        return ToolResult(truncate("\n".join(lines), self.output_limit(ctx)))


# --- grep ------------------------------------------------------------------------------------


# (comment, not docstring: see ReadFileArgs)
class GrepArgs(BaseModel):
    pattern: str = Field(description="Python regular expression to search for")
    path: str | None = Field(default=None, description="folder or file to search")
    file_glob: str | None = Field(default=None, description="only files with this name, e.g. *.py")
    ignore_case: bool = Field(default=False, description="ignore upper and lower case")


class GrepTool(Tool):
    """Searches text files for a regex. Output: file:line: text, at most 100 matches."""

    name: ClassVar[str] = "grep"
    description: ClassVar[str] = (
        "Search text files for a Python regex. Returns file:line: text for each match."
    )
    Args: ClassVar[type[BaseModel]] = GrepArgs

    def needs_permission(self, args: BaseModel, ctx: ToolContext) -> bool:
        """Free inside the project; a search outside it asks."""
        assert isinstance(args, GrepArgs)
        return not inside_project(_scope_path(args.path, ctx), ctx)

    def permission_key(self, args: BaseModel, ctx: ToolContext) -> str:
        """Shared by read_file, glob and grep."""
        return "files:read"

    def describe_call(self, args: BaseModel) -> str:
        """The pattern and the folder, e.g. grep 'TODO' in src."""
        assert isinstance(args, GrepArgs)
        return f"grep {args.pattern!r} in {args.path or '.'}"

    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        """'file:line: text' for each match, at most GREP_LIMIT; binary and big files skipped."""
        assert isinstance(args, GrepArgs)
        try:
            regex = re.compile(args.pattern, re.IGNORECASE if args.ignore_case else 0)
        except re.error as exc:
            return _error(f"invalid regex: {exc}")
        base = _scope_path(args.path, ctx)
        if not base.exists():
            return _error(f"not found: {args.path or '.'}")

        results: list[str] = []
        total = 0
        for rel, full in _walk_files(base):
            if args.file_glob and not fnmatch.fnmatch(full.name, args.file_glob):
                continue
            try:
                if full.stat().st_size > GREP_MAX_FILE_BYTES or is_binary(full):
                    continue
                text, _ = read_text(full)
            except (OSError, ValueError):
                continue
            for number, line in enumerate(text.split("\n"), start=1):
                if regex.search(line):
                    total += 1
                    if len(results) < GREP_LIMIT:
                        results.append(f"{rel}:{number}: {line[:GREP_LINE_CHARS]}")
        if total == 0:
            return ToolResult("no matches")
        if total > GREP_LIMIT:
            results.append(f"({total - GREP_LIMIT} more matches not shown)")
        return ToolResult(truncate("\n".join(results), self.output_limit(ctx)))


FILE_TOOLS: tuple[type[Tool], ...] = (ReadFileTool, WriteFileTool, EditFileTool, GlobTool, GrepTool)
