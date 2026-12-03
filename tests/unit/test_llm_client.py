"""LLMClient over HTTP, with respx standing in for llama-server (no GPU needed)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from occ.config import SamplingConfig, ServerConfig
from occ.llm.client import LLMClient, LLMError, ServerUnavailable, read_api_key

BASE = "http://127.0.0.1:8080"
CHAT_URL = f"{BASE}/v1/chat/completions"


def chunk(
    delta: dict[str, Any] | None = None,
    finish: str | None = None,
    usage: dict[str, int] | None = None,
) -> dict[str, Any]:
    """One SSE chunk in the OpenAI streaming shape."""
    body: dict[str, Any] = {"id": "x", "object": "chat.completion.chunk", "choices": []}
    if delta is not None or finish is not None:
        body["choices"] = [{"index": 0, "delta": delta or {}, "finish_reason": finish}]
    if usage is not None:
        body["usage"] = usage
    return body


def sse(*chunks: dict[str, Any]) -> bytes:
    """Encode chunks as the body of a streamed response, ending with [DONE]."""
    lines = [f"data: {json.dumps(c)}\n\n" for c in chunks]
    lines.append("data: [DONE]\n\n")
    return "".join(lines).encode("utf-8")


def make_client(sampling: SamplingConfig | None = None) -> LLMClient:
    return LLMClient(ServerConfig(base_url=BASE), sampling)


def tool_fragment(index: int, **kwargs: Any) -> dict[str, Any]:
    """A tool_calls fragment: {'index': n, ...}; kwargs are id, name and arguments."""
    function: dict[str, Any] = {}
    if "name" in kwargs:
        function["name"] = kwargs["name"]
    if "arguments" in kwargs:
        function["arguments"] = kwargs["arguments"]
    fragment: dict[str, Any] = {"index": index, "function": function}
    if "id" in kwargs:
        fragment["id"] = kwargs["id"]
    return fragment


def run_stream(client: LLMClient, **kwargs: Any) -> tuple[Any, list[str], list[str]]:
    """Call stream_chat with a fixed message, recording what on_text and on_reasoning get."""
    texts: list[str] = []
    reasoning: list[str] = []
    turn = client.stream_chat(
        [{"role": "user", "content": "hi"}],
        kwargs.pop("tools", []),
        thinking=kwargs.pop("thinking", True),
        on_text=texts.append,
        on_reasoning=reasoning.append,
    )
    return turn, texts, reasoning


def test_text_only_streaming_gives_content_and_calls_on_text() -> None:
    body = sse(
        chunk({"content": "Hel"}),
        chunk({"content": "lo"}),
        chunk({}, finish="stop"),
    )
    with respx.mock(base_url=BASE) as router:
        router.post("/v1/chat/completions").mock(return_value=httpx.Response(200, content=body))
        turn, texts, _ = run_stream(make_client())

    assert turn.content == "Hello"
    assert texts == ["Hel", "lo"]
    assert turn.tool_calls == []
    assert turn.finish_reason == "stop"


def test_reasoning_is_separated_from_visible_text() -> None:
    body = sse(
        chunk({"reasoning_content": "Think first. "}),
        chunk({"reasoning_content": "Okay."}),
        chunk({"content": "Answer."}),
        chunk({}, finish="stop"),
    )
    with respx.mock(base_url=BASE) as router:
        router.post("/v1/chat/completions").mock(return_value=httpx.Response(200, content=body))
        turn, texts, reasoning = run_stream(make_client())

    assert turn.reasoning == "Think first. Okay."
    assert reasoning == ["Think first. ", "Okay."]
    assert turn.content == "Answer."
    assert texts == ["Answer."]


def test_tool_call_arguments_split_across_three_chunks_are_joined() -> None:
    body = sse(
        chunk(
            {"tool_calls": [tool_fragment(0, id="call_a", name="get_weather", arguments='{"ci')]}
        ),
        chunk({"tool_calls": [tool_fragment(0, arguments='ty": "Par')]}),
        chunk({"tool_calls": [tool_fragment(0, arguments='is"}')]}),
        chunk({}, finish="tool_calls"),
    )
    with respx.mock(base_url=BASE) as router:
        router.post("/v1/chat/completions").mock(return_value=httpx.Response(200, content=body))
        turn, _, _ = run_stream(make_client())

    assert len(turn.tool_calls) == 1
    call = turn.tool_calls[0]
    assert call.id == "call_a"
    assert call.name == "get_weather"
    assert call.raw_arguments == '{"city": "Paris"}'
    assert call.arguments == {"city": "Paris"}
    assert call.parse_error is None
    assert turn.finish_reason == "tool_calls"


def test_two_tool_calls_with_different_indexes_stay_separate() -> None:
    body = sse(
        chunk(
            {
                "tool_calls": [
                    tool_fragment(
                        0, id="call_1", name="get_weather", arguments='{"city": "Paris"}'
                    ),
                    tool_fragment(
                        1, id="call_2", name="get_weather", arguments='{"city": "Tokyo"}'
                    ),
                ]
            }
        ),
        chunk({}, finish="tool_calls"),
    )
    with respx.mock(base_url=BASE) as router:
        router.post("/v1/chat/completions").mock(return_value=httpx.Response(200, content=body))
        turn, _, _ = run_stream(make_client())

    assert [c.id for c in turn.tool_calls] == ["call_1", "call_2"]
    assert [c.arguments for c in turn.tool_calls] == [{"city": "Paris"}, {"city": "Tokyo"}]


def test_invalid_json_arguments_give_parse_error_not_an_exception() -> None:
    body = sse(
        chunk({"tool_calls": [tool_fragment(0, id="call_x", name="run", arguments='{"a": ')]}),
        chunk({}, finish="tool_calls"),
    )
    with respx.mock(base_url=BASE) as router:
        router.post("/v1/chat/completions").mock(return_value=httpx.Response(200, content=body))
        turn, _, _ = run_stream(make_client())

    call = turn.tool_calls[0]
    assert call.arguments is None
    assert call.parse_error  # the decoder's message
    assert call.raw_arguments == '{"a": '


def test_usage_comes_from_the_final_chunk() -> None:
    body = sse(
        chunk({"content": "ok"}),
        chunk({}, finish="stop"),
        chunk(None, usage={"prompt_tokens": 228, "completion_tokens": 73}),
    )
    with respx.mock(base_url=BASE) as router:
        router.post("/v1/chat/completions").mock(return_value=httpx.Response(200, content=body))
        turn, _, _ = run_stream(make_client())

    assert turn.usage is not None
    assert (turn.usage.prompt_tokens, turn.usage.completion_tokens) == (228, 73)
    assert turn.finish_reason == "stop"  # the last non-null finish_reason is kept


def test_raw_function_text_in_content_triggers_the_fallback_parser() -> None:
    text = 'Checking. <function name="get_weather"><param name="city">Oslo</param></function>'
    body = sse(chunk({"content": text}), chunk({}, finish="stop"))
    with respx.mock(base_url=BASE) as router:
        router.post("/v1/chat/completions").mock(return_value=httpx.Response(200, content=body))
        turn, _, _ = run_stream(make_client())

    assert [c.arguments for c in turn.tool_calls] == [{"city": "Oslo"}]
    assert "<function" not in turn.content
    assert turn.content == "Checking."


def test_http_400_becomes_llm_error_with_the_server_message() -> None:
    error = {"error": {"code": 400, "message": "the request exceeds the context size", "type": "x"}}
    with respx.mock(base_url=BASE) as router:
        router.post("/v1/chat/completions").mock(return_value=httpx.Response(400, json=error))
        with pytest.raises(LLMError) as info:
            run_stream(make_client())

    assert str(info.value) == "the request exceeds the context size"
    assert not isinstance(info.value, ServerUnavailable)


def test_connection_refused_raises_server_unavailable_with_start_hint() -> None:
    with respx.mock(base_url=BASE) as router:
        router.post("/v1/chat/completions").mock(side_effect=httpx.ConnectError("refused"))
        with pytest.raises(ServerUnavailable) as info:
            run_stream(make_client())

    assert "scripts/start_server.sh" in str(info.value)


def test_read_timeout_raises_llm_error_saying_timed_out() -> None:
    with respx.mock(base_url=BASE) as router:
        router.post("/v1/chat/completions").mock(side_effect=httpx.ReadTimeout("slow"))
        with pytest.raises(LLMError, match="timed out"):
            run_stream(make_client())


def test_keyboard_interrupt_during_streaming_propagates() -> None:
    body = sse(chunk({"content": "partial"}), chunk({}, finish="stop"))

    def interrupt(_text: str) -> None:
        raise KeyboardInterrupt

    with respx.mock(base_url=BASE) as router:
        router.post("/v1/chat/completions").mock(return_value=httpx.Response(200, content=body))
        with pytest.raises(KeyboardInterrupt):
            make_client().stream_chat(
                [], [], thinking=False, on_text=interrupt, on_reasoning=lambda _t: None
            )


def test_api_key_header_is_sent_only_when_the_env_var_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = sse(chunk({"content": "ok"}), chunk({}, finish="stop"))

    monkeypatch.setenv("OCC_API_KEY", "secret-123")
    with respx.mock(base_url=BASE) as router:
        route = router.post("/v1/chat/completions").mock(
            return_value=httpx.Response(200, content=body)
        )
        run_stream(make_client())
        assert route.calls[0].request.headers["Authorization"] == "Bearer secret-123"

    monkeypatch.delenv("OCC_API_KEY")
    with respx.mock(base_url=BASE) as router:
        route = router.post("/v1/chat/completions").mock(
            return_value=httpx.Response(200, content=body)
        )
        run_stream(make_client())
        assert "Authorization" not in route.calls[0].request.headers


def test_the_api_key_is_read_from_the_key_file_when_the_env_var_is_unset(
    tmp_path: Path,
) -> None:
    key_file = tmp_path / "api_key"
    key_file.write_text("# occ key\n\n  file-key-456  \n", encoding="utf-8")
    key_file.chmod(0o600)
    cfg = ServerConfig(base_url=BASE, api_key_file=str(key_file))
    assert read_api_key(cfg) == "file-key-456"


def test_the_key_file_wins_over_the_env_var_like_the_server_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Regression (2026-12-03): occ preferred OCC_API_KEY while start_server.sh preferred the file,
    so a stale OCC_API_KEY from Windows (WSLENV) gave HTTP 401 on every request."""
    key_file = tmp_path / "api_key"
    key_file.write_text("file-key\n", encoding="utf-8")
    monkeypatch.setenv("OCC_API_KEY", "env-key")
    assert read_api_key(ServerConfig(api_key_file=str(key_file))) == "file-key"
    assert "differs" in caplog.text
    assert "file-key" not in caplog.text and "env-key" not in caplog.text  # never log a key


def test_the_env_var_is_used_when_there_is_no_key_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OCC_API_KEY", "env-key")
    assert read_api_key(ServerConfig(api_key_file=str(tmp_path / "none"))) == "env-key"


def test_a_missing_key_file_means_no_key(tmp_path: Path) -> None:
    assert read_api_key(ServerConfig(api_key_file=str(tmp_path / "none"))) is None


def test_a_rejected_key_gives_a_clear_error_not_a_crash() -> None:
    """Regression (2026-12-03): /props answered 401 and occ crashed with KeyError."""
    with respx.mock(base_url=BASE) as router:
        router.get("/health").mock(return_value=httpx.Response(200, json={"status": "ok"}))
        router.get("/props").mock(
            return_value=httpx.Response(401, json={"error": {"message": "Invalid API Key"}})
        )
        with pytest.raises(LLMError) as info:
            make_client().server_info()
    assert "HTTP 401" in str(info.value) and "~/.occ/api_key" in str(info.value)


def test_a_rejected_key_during_chat_gives_the_same_hint() -> None:
    with respx.mock(base_url=BASE) as router:
        router.post("/v1/chat/completions").mock(return_value=httpx.Response(401, json={}))
        with pytest.raises(LLMError) as info:
            run_stream(make_client())
    assert "HTTP 401" in str(info.value)


def test_the_default_key_file_is_in_the_home_folder(_isolated_home: Path) -> None:
    (_isolated_home / ".occ").mkdir()
    (_isolated_home / ".occ" / "api_key").write_text("home-key\n", encoding="utf-8")
    assert read_api_key(ServerConfig()) == "home-key"


def test_request_body_carries_config_and_omits_empty_tools() -> None:
    body = sse(chunk({"content": "ok"}), chunk({}, finish="stop"))
    sampling = SamplingConfig(temperature=0.7, top_p=0.9, min_p=0.05, max_tokens=512)
    with respx.mock(base_url=BASE) as router:
        route = router.post("/v1/chat/completions").mock(
            return_value=httpx.Response(200, content=body)
        )
        run_stream(make_client(sampling), thinking=False)
        sent = json.loads(route.calls[0].request.content)

    assert sent["stream"] is True
    assert sent["stream_options"] == {"include_usage": True}
    assert sent["chat_template_kwargs"] == {"enable_thinking": False}
    assert (sent["temperature"], sent["top_p"], sent["min_p"], sent["max_tokens"]) == (
        0.7,
        0.9,
        0.05,
        512,
    )
    assert "tools" not in sent


def test_server_info_reads_health_then_props() -> None:
    props = {
        "model_alias": "MiniCPM5-2B",
        "default_generation_settings": {"n_ctx": 16384},
    }
    with respx.mock(base_url=BASE) as router:
        router.get("/health").mock(return_value=httpx.Response(200, json={"status": "ok"}))
        router.get("/props").mock(return_value=httpx.Response(200, json=props))
        info = make_client().server_info()

    assert info.model_alias == "MiniCPM5-2B"
    assert info.n_ctx == 16384
