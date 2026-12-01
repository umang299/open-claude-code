"""Live client tests: they need llama-server running. Run with OCC_LIVE=1 (see README)."""

from __future__ import annotations

import pytest

from occ.config import ServerConfig
from occ.llm.client import LLMClient

pytestmark = pytest.mark.live

WEATHER_TOOL = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get current weather for a city.",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    },
}


def test_server_info_reports_the_16k_context() -> None:
    with LLMClient(ServerConfig()) as client:
        info = client.server_info()

    assert info.n_ctx == 16384


def test_tc1_streamed_returns_one_get_weather_call() -> None:
    messages = [{"role": "user", "content": "What's the weather in Paris?"}]
    with LLMClient(ServerConfig()) as client:
        turn = client.stream_chat(
            messages,
            [WEATHER_TOOL],
            thinking=False,
            on_text=lambda _t: None,
            on_reasoning=lambda _t: None,
        )

    assert [c.name for c in turn.tool_calls] == ["get_weather"]
    assert turn.tool_calls[0].arguments is not None
    assert "paris" in str(turn.tool_calls[0].arguments.get("city", "")).lower()
