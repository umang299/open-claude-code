"""The fallback XML parser, on the Phase 0 raw outputs and on edge cases."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from occ.llm.toolcall_parser import parse

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def content_of(fixture: str) -> str:
    """The part of a verbatim Phase 0 output that the server puts in `content`.

    The verbatim text includes the reasoning before </think> and the end-of-turn token.
    """
    text = (FIXTURES / fixture).read_text(encoding="utf-8")
    return text.split("</think>", 1)[1].replace("<|im_end|>", "")


def test_phase0_tc1_single_call_is_parsed() -> None:
    calls, text = parse(content_of("phase0_raw_tc1.txt"))

    assert [c.name for c in calls] == ["get_weather"]
    assert calls[0].arguments == {"city": "Paris"}
    assert calls[0].raw_arguments == json.dumps({"city": "Paris"}, ensure_ascii=False)
    assert calls[0].parse_error is None
    assert text == ""


def test_phase0_tc2_cdata_multiline_content_is_kept_exactly() -> None:
    calls, text = parse(content_of("phase0_raw_tc2.txt"))

    assert [c.name for c in calls] == ["write_file"]
    assert calls[0].arguments is not None
    assert calls[0].arguments["path"] == "hello.py"
    assert (
        calls[0].arguments["content"].startswith('print("Hello")\nfrom datetime import datetime\n')
    )
    assert text == ""


def test_phase0_tc4_two_calls_come_back_in_order() -> None:
    calls, _ = parse(content_of("phase0_raw_tc4.txt"))

    assert [c.arguments for c in calls] == [{"city": "Paris"}, {"city": "Tokyo"}]
    assert calls[0].id != calls[1].id  # each call gets its own id


def test_text_before_and_after_the_call_is_kept() -> None:
    text = (
        'Let me check. <function name="get_weather">'
        '<param name="city">Oslo</param></function> Done.'
    )

    calls, remainder = parse(text)

    assert [c.arguments for c in calls] == [{"city": "Oslo"}]
    assert "Let me check." in remainder
    assert "Done." in remainder
    assert "<function" not in remainder


def test_angle_brackets_and_quotes_inside_cdata_are_not_mangled() -> None:
    code = "if a < b && c > \"x\": print('&')"
    text = f'<function name="run"><param name="code"><![CDATA[{code}]]></param></function>'

    calls, _ = parse(text)

    assert calls[0].arguments == {"code": code}


def test_unclosed_function_gives_no_call_and_drops_the_broken_part() -> None:
    text = 'Working on it. <function name="get_weather"><param name="city">Paris</param>'

    calls, remainder = parse(text)

    assert calls == []
    assert remainder == "Working on it."


def test_empty_string_gives_no_calls_and_empty_text() -> None:
    assert parse("") == ([], "")


def test_plain_text_without_calls_is_returned_unchanged() -> None:
    assert parse("Paris is the capital.") == ([], "Paris is the capital.")


def test_multiline_plain_parameter_value_keeps_its_lines() -> None:
    text = '<function name="write"><param name="content">line one\nline two</param></function>'

    calls, _ = parse(text)

    assert calls[0].arguments == {"content": "line one\nline two"}


def test_unclosed_function_logs_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="occ.llm.toolcall_parser"):
        parse('<function name="x"><param name="a">1</param>')

    assert any("unclosed" in record.getMessage() for record in caplog.records)
