"""Headless mode through Typer's CliRunner, with a fake model client (no GPU needed)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from occ import cli
from occ.config import OccConfig
from occ.llm.client import LLMError, ServerUnavailable
from occ.llm.types import AssistantTurn, ServerInfo
from tests.conftest import FakeLLM, call, turn

runner = CliRunner()


class FakeClient:
    """Stands in for LLMClient: the FakeLLM does the work, and the 'server' is up unless told."""

    source: FakeLLM | None = None
    unavailable: bool = False

    def __init__(self, server: Any, sampling: Any = None) -> None:
        self._source = FakeClient.source

    def server_info(self) -> ServerInfo:
        if FakeClient.unavailable:
            raise ServerUnavailable(
                "cannot connect to the model server at http://127.0.0.1:8080; "
                "start it with .\\scripts\\start_server.ps1"
            )
        return ServerInfo(model_alias="MiniCPM5-2B", n_ctx=16384)

    def stream_chat(self, messages: Any, tools: Any, **kwargs: Any) -> AssistantTurn:
        assert self._source is not None
        return self._source.stream_chat(messages, tools, **kwargs)

    def close(self) -> None:
        return None


@pytest.fixture
def fake_server(monkeypatch: pytest.MonkeyPatch, fake_llm: FakeLLM, tmp_path: Path) -> FakeLLM:
    """Point the CLI at the fake client, and keep the user's real config out of the test."""
    FakeClient.source = fake_llm
    FakeClient.unavailable = False
    monkeypatch.setattr(cli, "LLMClient", FakeClient)
    monkeypatch.setattr(cli, "default_user_config_path", lambda: tmp_path / "none.toml")
    monkeypatch.setattr(cli, "_home_dir", lambda: tmp_path)
    monkeypatch.setattr(cli, "install_exit_handlers", lambda: None)  # keep pytest's own handlers
    return fake_llm


def test_a_missing_bash_stops_occ_with_a_clear_message(
    monkeypatch: pytest.MonkeyPatch, fake_server: FakeLLM, tmp_path: Path
) -> None:
    project = tmp_path / "config.toml"
    project.write_text(f'[shell]\nexecutable = "{tmp_path}/no-bash"\n', encoding="utf-8")
    monkeypatch.setattr(cli, "default_project_config_path", lambda _cwd: project)
    result = runner.invoke(cli.app, ["-p", "hello"])
    assert result.exit_code == 1
    assert "bash not found" in result.stderr


def test_headless_stdout_holds_only_the_answer_and_exit_code_is_zero(
    fake_server: FakeLLM,
) -> None:
    fake_server.script(turn(content="There are 9 files."))

    result = runner.invoke(cli.app, ["-p", "how many files?"])

    assert result.exit_code == 0
    assert result.stdout.strip() == "There are 9 files."


@pytest.mark.slow
def test_headless_tool_activity_goes_to_stderr_not_stdout(fake_server: FakeLLM) -> None:
    fake_server.script(
        turn(tool_calls=[call("run_command", {"command": "echo hi-there"})]),
        turn(content="It printed hi-there."),
    )

    result = runner.invoke(cli.app, ["--yolo", "-p", "say hi"])

    assert result.exit_code == 0
    assert result.stdout.strip() == "It printed hi-there."
    assert "▶ run_command" in result.stderr
    assert "hi-there" in result.stderr


def test_headless_llm_error_exits_with_one_and_message_goes_to_stderr(
    fake_server: FakeLLM,
) -> None:
    fake_server.script(LLMError("the request exceeds the context size"))

    result = runner.invoke(cli.app, ["-p", "long"])

    assert result.exit_code == 1
    assert "the request exceeds the context size" in result.stderr
    assert "exceeds" not in result.stdout


def test_server_unavailable_prints_the_start_message_and_exits_with_one(
    fake_server: FakeLLM,
) -> None:
    FakeClient.unavailable = True

    result = runner.invoke(cli.app, ["-p", "hello"])

    assert result.exit_code == 1
    assert "start_server.ps1" in result.stderr


def test_bad_config_file_exits_with_one_and_names_the_key(
    monkeypatch: pytest.MonkeyPatch, fake_server: FakeLLM, tmp_path: Path
) -> None:
    project = tmp_path / "config.toml"
    project.write_text("[agent]\nmax_stepz = 3\n", encoding="utf-8")
    monkeypatch.setattr(cli, "default_project_config_path", lambda _cwd: project)

    result = runner.invoke(cli.app, ["-p", "hello"])

    assert result.exit_code == 1
    assert "agent.max_stepz" in result.stderr


def test_version_flag_still_prints_the_version() -> None:
    result = runner.invoke(cli.app, ["--version"])

    assert result.exit_code == 0
    assert result.stdout.strip() == "0.1.0"


def test_no_think_option_overrides_the_default(
    monkeypatch: pytest.MonkeyPatch, fake_server: FakeLLM
) -> None:
    captured: dict[str, OccConfig] = {}
    original = cli._build_agent

    def spy(client: Any, registry: Any, cfg: OccConfig, *args: Any) -> Any:
        captured["cfg"] = cfg
        return original(client, registry, cfg, *args)

    monkeypatch.setattr(cli, "_build_agent", spy)
    fake_server.script(turn(content="ok"))

    runner.invoke(cli.app, ["--no-think", "-p", "hi"])

    assert captured["cfg"].agent.thinking is False


# --- skills (Phase 3 T2/T3) -------------------------------------------------------------------


def _project_with_a_skill(root: Path) -> Path:
    skill = root / ".occ" / "skills" / "release-notes" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text(
        "---\nname: release-notes\ndescription: Write release notes.\n---\n1. Do it.\n",
        encoding="utf-8",
    )
    return root


def _system_prompt(fake: FakeLLM) -> str:
    return str(fake.requests[0]["messages"][0]["content"])


def test_headless_skips_project_skills_without_the_flag_and_says_so(
    monkeypatch: pytest.MonkeyPatch, fake_server: FakeLLM, tmp_path: Path
) -> None:
    monkeypatch.chdir(_project_with_a_skill(tmp_path / "proj"))
    fake_server.script(turn(content="done"))

    result = runner.invoke(cli.app, ["-p", "write release notes for 1.2"])

    assert result.exit_code == 0
    assert "skipped 1 project skill in .occ/skills (not trusted)" in result.stderr
    assert "--trust-project-skills" in result.stderr
    assert "release-notes" not in _system_prompt(fake_server)
    assert result.stdout.strip() == "done"


def test_headless_loads_project_skills_with_the_flag(
    monkeypatch: pytest.MonkeyPatch, fake_server: FakeLLM, tmp_path: Path
) -> None:
    monkeypatch.chdir(_project_with_a_skill(tmp_path / "proj"))
    fake_server.script(turn(content="done"))

    result = runner.invoke(cli.app, ["--trust-project-skills", "-p", "write release notes for 1.2"])

    assert result.exit_code == 0
    assert "skipped" not in result.stderr
    assert "- release-notes: Write release notes." in _system_prompt(fake_server)
    tools = [tool["function"]["name"] for tool in fake_server.requests[0]["tools"]]
    assert tools[-1] == "skill"
    assert not (tmp_path / "trusted_projects.json").exists()  # the flag does not store trust


def test_repl_asks_about_project_skills_without_the_flag(
    monkeypatch: pytest.MonkeyPatch, fake_server: FakeLLM, tmp_path: Path
) -> None:
    monkeypatch.chdir(_project_with_a_skill(tmp_path / "proj"))

    result = runner.invoke(cli.app, [], input="n\n/exit\n")

    assert result.exit_code == 0
    assert "Load them?" in result.stdout
    assert "skills 2" in result.stdout  # the two built-in skills only


def test_repl_loads_project_skills_with_the_flag_without_asking(
    monkeypatch: pytest.MonkeyPatch, fake_server: FakeLLM, tmp_path: Path
) -> None:
    monkeypatch.chdir(_project_with_a_skill(tmp_path / "proj"))

    result = runner.invoke(cli.app, ["--trust-project-skills"], input="/exit\n")

    assert result.exit_code == 0
    assert "Load them?" not in result.stdout
    assert "skills 3" in result.stdout  # the project skill and the two built-in skills
    assert not (tmp_path / "trusted_projects.json").exists()  # the flag does not store trust


def test_skill_problems_are_shown_once_on_stderr(
    monkeypatch: pytest.MonkeyPatch, fake_server: FakeLLM, tmp_path: Path
) -> None:
    user_skill = tmp_path / "home" / ".occ" / "skills" / "broken" / "SKILL.md"
    user_skill.parent.mkdir(parents=True)
    user_skill.write_text("no frontmatter here", encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    fake_server.script(turn(content="ok"))

    result = runner.invoke(cli.app, ["-p", "hi"])

    assert result.exit_code == 0
    assert result.stderr.count("skill problem:") == 1
    assert "no frontmatter" in result.stderr


def test_skills_disabled_in_the_config_means_no_skill_tool(
    monkeypatch: pytest.MonkeyPatch, fake_server: FakeLLM, tmp_path: Path
) -> None:
    project = tmp_path / "config.toml"
    project.write_text("[skills]\nenabled = false\n", encoding="utf-8")
    monkeypatch.setattr(cli, "default_project_config_path", lambda _cwd: project)
    monkeypatch.chdir(tmp_path)
    fake_server.script(turn(content="ok"))

    runner.invoke(cli.app, ["-p", "hi"])

    tools = [tool["function"]["name"] for tool in fake_server.requests[0]["tools"]]
    assert "skill" not in tools
    assert "Skills (" not in _system_prompt(fake_server)
