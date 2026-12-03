"""File tools (T1): paths, reads, read-before-write, CRLF and encoding, glob, grep, permissions."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from occ.config import OccConfig
from occ.permissions import PermissionManager
from occ.tools.base import Scope, ToolContext
from occ.tools.files import (
    EditFileArgs,
    EditFileTool,
    GlobArgs,
    GlobTool,
    GrepArgs,
    GrepTool,
    ReadFileArgs,
    ReadFileTool,
    WriteFileArgs,
    WriteFileTool,
    glob_to_regex,
    inside_project,
    is_binary,
    is_protected,
    read_text,
    resolve_path,
)


@pytest.fixture
def ctx(tmp_path: Path) -> ToolContext:
    return ToolContext(cwd=tmp_path, config=OccConfig(), project_root=tmp_path)


def write_bytes(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def read(ctx: ToolContext, path: str, **kwargs: int) -> str:
    result = ReadFileTool().run(ReadFileArgs(path=path, **kwargs), ctx)
    assert not result.is_error, result.output
    return result.output


# --- paths ----------------------------------------------------------------------------------


def test_relative_path_resolves_against_the_cwd(ctx: ToolContext, tmp_path: Path) -> None:
    sub = tmp_path / "sub"
    sub.mkdir()
    ctx.cwd = sub
    assert resolve_path("a.txt", ctx) == (sub / "a.txt").resolve()


def test_dotdot_escape_is_outside_the_project(ctx: ToolContext, tmp_path: Path) -> None:
    target = resolve_path("../../x.txt", ctx)
    assert inside_project(target, ctx) is False


def test_a_backslash_is_part_of_a_file_name_not_a_separator(
    ctx: ToolContext, tmp_path: Path
) -> None:
    target = resolve_path(r"..\..\x.txt", ctx)
    assert target == tmp_path / r"..\..\x.txt"
    assert inside_project(target, ctx) is True


def test_a_different_letter_case_is_a_different_path(ctx: ToolContext, tmp_path: Path) -> None:
    upper = str(tmp_path).upper()
    assert inside_project(Path(upper) / "a.txt", ctx) is False


def test_a_symlink_out_of_the_project_is_outside(ctx: ToolContext, tmp_path: Path) -> None:
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    (tmp_path / "link").symlink_to(outside)
    assert inside_project(resolve_path("link/secret.txt", ctx), ctx) is False


def test_protected_folders_are_detected(ctx: ToolContext, tmp_path: Path) -> None:
    assert is_protected(tmp_path / ".occ" / "permissions.json", ctx)
    assert is_protected(tmp_path / ".git" / "HEAD", ctx)
    assert is_protected(tmp_path / ".venv" / "x", ctx)
    assert not is_protected(tmp_path / "app" / "x.py", ctx)


# --- read_file ------------------------------------------------------------------------------


def test_read_window_has_the_right_header_and_no_line_numbers(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "n.txt", "".join(f"line {i}\n" for i in range(1, 11)).encode())

    output = read(ctx, "n.txt", offset=3, limit=2)

    lines = output.splitlines()
    assert lines[0] == "path: n.txt  lines 3-4 of 10  encoding: utf-8, LF"
    assert lines[1:] == ["line 3", "line 4"]


def test_crlf_file_is_reported_as_crlf(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "w.txt", b"one\r\ntwo\r\n")
    assert "encoding: utf-8, CRLF" in read(ctx, "w.txt").splitlines()[0]


def test_cp1252_file_is_read_correctly(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "c.txt", "café\n".encode("cp1252"))
    output = read(ctx, "c.txt")
    assert "café" in output
    assert "encoding: cp1252, LF" in output.splitlines()[0]


def test_binary_and_directory_inputs_give_errors(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "b.bin", b"abc\x00def")
    (tmp_path / "folder").mkdir()

    binary = ReadFileTool().run(ReadFileArgs(path="b.bin"), ctx)
    directory = ReadFileTool().run(ReadFileArgs(path="folder"), ctx)

    assert binary.is_error and "binary" in binary.output
    assert directory.is_error and "use glob to list a directory" in directory.output


def test_successful_read_records_the_mtime(ctx, tmp_path: Path) -> None:
    target = write_bytes(tmp_path / "r.txt", b"x\n")
    read(ctx, "r.txt")
    assert ctx.read_state[os.path.normcase(str(target.resolve()))] == target.stat().st_mtime_ns


# --- write_file -----------------------------------------------------------------------------


def test_new_file_creates_parent_folders(ctx, tmp_path: Path) -> None:
    result = WriteFileTool().run(WriteFileArgs(path="a/b/new.txt", content="hi\n"), ctx)
    assert not result.is_error
    assert (tmp_path / "a" / "b" / "new.txt").read_text(encoding="utf-8") == "hi\n"
    assert result.output == "wrote 1 lines to a\\b\\new.txt" or result.output.startswith("wrote 1")


def test_overwrite_without_reading_first_is_refused(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "f.txt", b"old\n")
    result = WriteFileTool().run(WriteFileArgs(path="f.txt", content="new\n"), ctx)
    assert result.is_error
    assert "read the file with read_file before overwriting it" in result.output
    assert (tmp_path / "f.txt").read_bytes() == b"old\n"


def test_overwrite_after_a_read_works(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "f.txt", b"old\n")
    read(ctx, "f.txt")
    result = WriteFileTool().run(WriteFileArgs(path="f.txt", content="new\n"), ctx)
    assert not result.is_error
    assert (tmp_path / "f.txt").read_bytes() == b"new\n"


def test_change_on_disk_after_reading_is_refused(ctx, tmp_path: Path) -> None:
    target = write_bytes(tmp_path / "f.txt", b"old\n")
    read(ctx, "f.txt")
    later = time.time() + 5
    os.utime(target, (later, later))  # the file changed after the model read it
    result = WriteFileTool().run(WriteFileArgs(path="f.txt", content="new\n"), ctx)
    assert result.is_error
    assert "changed on disk since you read it" in result.output


def test_overwrite_preview_is_a_diff(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "f.txt", b"a\nb\n")
    read(ctx, "f.txt")
    preview = WriteFileTool().preview(WriteFileArgs(path="f.txt", content="a\nc\n"), ctx)
    assert preview is not None
    assert "-b" in preview and "+c" in preview


def test_new_file_preview_shows_first_lines_and_a_count(ctx, tmp_path: Path) -> None:
    content = "".join(f"row {i}\n" for i in range(30))
    preview = WriteFileTool().preview(WriteFileArgs(path="big.txt", content=content), ctx)
    assert preview is not None
    assert preview.count("\n") <= 21  # header + 20 lines + the "more" line
    assert "more lines" in preview


def test_write_keeps_the_crlf_style_of_an_existing_file(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "crlf.txt", b"a\r\nb\r\n")
    read(ctx, "crlf.txt")
    WriteFileTool().run(WriteFileArgs(path="crlf.txt", content="x\ny\nz\n"), ctx)
    assert (tmp_path / "crlf.txt").read_bytes() == b"x\r\ny\r\nz\r\n"


# --- edit_file ------------------------------------------------------------------------------


def edit(ctx: ToolContext, path: str, old: str, new: str, replace_all: bool = False):  # type: ignore[no-untyped-def]
    return EditFileTool().run(
        EditFileArgs(path=path, old_string=old, new_string=new, replace_all=replace_all), ctx
    )


def test_unique_replacement_changes_only_that_text(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "s.py", b"DEBUG = True\nname = 'x'\n")
    read(ctx, "s.py")
    result = edit(ctx, "s.py", "DEBUG = True", "DEBUG = False")
    assert not result.is_error
    assert (tmp_path / "s.py").read_bytes() == b"DEBUG = False\nname = 'x'\n"


def test_not_found_and_multiple_matches_give_errors(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "m.txt", b"ab\nab\n")
    read(ctx, "m.txt")
    missing = edit(ctx, "m.txt", "zz", "y")
    many = edit(ctx, "m.txt", "ab", "y")
    assert missing.is_error and "was not found" in missing.output
    assert many.is_error and "appears 2 times" in many.output


def test_replace_all_replaces_every_match(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "m.txt", b"ab\nab\n")
    read(ctx, "m.txt")
    assert not edit(ctx, "m.txt", "ab", "cd", replace_all=True).is_error
    assert (tmp_path / "m.txt").read_bytes() == b"cd\ncd\n"


def test_same_old_and_new_is_an_error(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "m.txt", b"ab\n")
    read(ctx, "m.txt")
    assert edit(ctx, "m.txt", "ab", "ab").is_error


def test_crlf_file_stays_entirely_crlf_after_editing(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "doc.txt", b"first recieve line\r\nsecond line\r\nthird\r\n")
    read(ctx, "doc.txt")
    assert not edit(ctx, "doc.txt", "recieve", "receive").is_error
    data = (tmp_path / "doc.txt").read_bytes()
    assert data == b"first receive line\r\nsecond line\r\nthird\r\n"
    assert data.count(b"\n") == data.count(b"\r\n")


def test_bom_is_kept_after_editing(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "bom.txt", b"\xef\xbb\xbfhello world\n")
    read(ctx, "bom.txt")
    assert not edit(ctx, "bom.txt", "hello", "goodbye").is_error
    assert (tmp_path / "bom.txt").read_bytes() == b"\xef\xbb\xbfgoodbye world\n"


def test_output_diff_shows_the_change_and_is_capped(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "d.txt", b"keep\nold line\nkeep\n")
    read(ctx, "d.txt")
    result = edit(ctx, "d.txt", "old line", "new line")
    assert "-old line" in result.output and "+new line" in result.output
    assert len(result.output.splitlines()) <= 40


# --- glob -----------------------------------------------------------------------------------


def test_glob_skips_the_venv_folder(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "app" / "a.py", b"")
    write_bytes(tmp_path / ".venv" / "lib" / "x.py", b"")
    output = GlobTool().run(GlobArgs(pattern="**/*.py"), ctx).output
    assert "a.py" in output
    assert ".venv" not in output


def test_glob_lists_newest_first_and_caps_at_200(ctx, tmp_path: Path) -> None:
    base = time.time()
    for index in range(205):
        path = write_bytes(tmp_path / f"f{index:03}.txt", b"")
        os.utime(path, (base + index, base + index))
    lines = GlobTool().run(GlobArgs(pattern="*.txt"), ctx).output.splitlines()
    assert lines[0] == "f204.txt"
    assert len(lines) == 201
    assert lines[-1] == "(5 more not shown)"


def test_glob_reports_no_matches(ctx) -> None:
    assert GlobTool().run(GlobArgs(pattern="*.nothing"), ctx).output == "no matches"


def test_glob_regex_treats_star_as_one_folder_level() -> None:
    assert glob_to_regex("*.py").fullmatch("a.py")
    assert not glob_to_regex("*.py").fullmatch("sub/a.py")
    assert glob_to_regex("**/*.py").fullmatch("sub/deep/a.py")
    assert glob_to_regex("**/*.py").fullmatch("a.py")


# --- grep -----------------------------------------------------------------------------------


def test_grep_finds_the_line_number(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "app" / "s.py", b"import os\n\ndef load_settings():\n    pass\n")
    output = GrepTool().run(GrepArgs(pattern=r"def load_\w+"), ctx).output
    assert output == "app/s.py:3: def load_settings():"


def test_grep_ignore_case(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "t.txt", b"TODO: later\n")
    assert GrepTool().run(GrepArgs(pattern="todo"), ctx).output == "no matches"
    assert "t.txt:1:" in GrepTool().run(GrepArgs(pattern="todo", ignore_case=True), ctx).output


def test_grep_file_glob_filters_by_name(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "a.py", b"needle\n")
    write_bytes(tmp_path / "a.md", b"needle\n")
    output = GrepTool().run(GrepArgs(pattern="needle", file_glob="*.py"), ctx).output
    assert output == "a.py:1: needle"


def test_grep_invalid_regex_is_an_error(ctx) -> None:
    result = GrepTool().run(GrepArgs(pattern="("), ctx)
    assert result.is_error and "invalid regex" in result.output


def test_grep_skips_binary_and_big_files(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "bin.dat", b"needle\x00\x01")
    write_bytes(tmp_path / "big.txt", b"needle\n" * 200_000)  # over 1 MB
    assert GrepTool().run(GrepArgs(pattern="needle"), ctx).output == "no matches"


def test_grep_caps_at_100_matches(ctx, tmp_path: Path) -> None:
    write_bytes(tmp_path / "many.txt", b"hit\n" * 150)
    lines = GrepTool().run(GrepArgs(pattern="hit"), ctx).output.splitlines()
    assert len(lines) == 101
    assert lines[-1] == "(50 more matches not shown)"


# --- encoding helpers -----------------------------------------------------------------------


def test_read_text_and_binary_detection(tmp_path: Path) -> None:
    text_file = write_bytes(tmp_path / "x.txt", b"plain\r\n")
    assert read_text(text_file)[0] == "plain\n"
    assert is_binary(text_file) is False
    assert is_binary(write_bytes(tmp_path / "y.bin", b"\x00")) is True


# --- permissions ----------------------------------------------------------------------------


def test_reads_inside_need_no_permission_and_outside_do(ctx, tmp_path: Path) -> None:
    outside = tmp_path.parent / "elsewhere.txt"
    inside_args = ReadFileArgs(path="a.txt")
    outside_args = ReadFileArgs(path=str(outside))
    assert ReadFileTool().needs_permission(inside_args, ctx) is False
    assert ReadFileTool().needs_permission(outside_args, ctx) is True
    assert ReadFileTool().remember_scopes(outside_args, ctx) == frozenset()


def test_a_write_inside_is_remembered_for_the_session_only(ctx) -> None:
    args = WriteFileArgs(path="a.txt", content="x")
    assert WriteFileTool().needs_permission(args, ctx) is True
    assert WriteFileTool().remember_scopes(args, ctx) == frozenset({Scope.SESSION})


def test_a_write_to_the_occ_permissions_file_has_no_scopes_and_a_warning(ctx) -> None:
    args = WriteFileArgs(path=".occ/permissions.json", content="{}")
    assert WriteFileTool().remember_scopes(args, ctx) == frozenset()
    assert WriteFileTool().warning(args, ctx) is not None


def test_session_key_covers_write_and_edit_together(ctx, tmp_path: Path) -> None:
    from occ.permissions import Choice
    from tests.unit.test_permissions import Recorder

    ask = Recorder(Choice.SESSION)
    manager = PermissionManager(ask=ask, yolo=False)
    manager.check(WriteFileTool(), WriteFileArgs(path="a.txt", content="x"), ctx)
    later = manager.check(
        EditFileTool(), EditFileArgs(path="a.txt", old_string="x", new_string="y"), ctx
    )
    assert (later.allowed, later.reason) == (True, "session")
    assert len(ask.requests) == 1
