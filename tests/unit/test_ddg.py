"""The DuckDuckGo client and web_search (close-out C1): saved pages and respx, no network.

tests/fixtures/ddg_results.html and ddg_challenge.html are real pages saved from
https://html.duckduckgo.com/html/ (per-request tokens replaced).
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from occ.config import OccConfig
from occ.tools import ddg
from occ.tools.base import ToolContext
from occ.tools.web import WebSearchArgs, WebSearchTool

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
RESULTS_PAGE = (FIXTURES / "ddg_results.html").read_text(encoding="utf-8")
CHALLENGE_PAGE = (FIXTURES / "ddg_challenge.html").read_text(encoding="utf-8")
NO_RESULTS_PAGE = (FIXTURES / "ddg_no_results.html").read_text(encoding="utf-8")


def result_block(href: str, title: str, snippet: str, extra_class: str = "") -> str:
    return (
        f'<div class="result results_links {extra_class}">'
        f'<h2><a class="result__a" href="{href}">{title}</a></h2>'
        f'<a class="result__snippet" href="{href}">{snippet}</a></div>'
    )


@pytest.fixture
def ctx(tmp_path: Path) -> ToolContext:
    return ToolContext(cwd=tmp_path, config=OccConfig())


def test_the_saved_page_gives_direct_links_with_titles_and_snippets() -> None:
    hits = ddg.parse_results(RESULTS_PAGE, 10)

    assert len(hits) == 10
    assert hits[0].url == "https://www.python.org/downloads/"
    assert "Python" in hits[0].title
    assert hits[0].snippet
    assert all(hit.url.startswith("http") for hit in hits)


def test_max_results_caps_the_list() -> None:
    assert len(ddg.parse_results(RESULTS_PAGE, 3)) == 3


def test_a_direct_href_and_a_uddg_redirect_href_are_both_read() -> None:
    redirect = "//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fa%3Fb%3D1&rut=abc"
    page = result_block("https://direct.example/x", "Direct", "first") + result_block(
        redirect, "Wrapped", "second snippet"
    )

    hits = ddg.parse_results(page, 5)

    assert [h.url for h in hits] == ["https://direct.example/x", "https://example.org/a?b=1"]
    assert [h.snippet for h in hits] == ["first", "second snippet"]


def test_adverts_are_skipped() -> None:
    page = result_block(
        "https://duckduckgo.com/y.js?ad_domain=x", "Ad", "buy", "result--ad"
    ) + result_block("https://real.example/", "Real", "text")
    assert [h.title for h in ddg.parse_results(page, 5)] == ["Real"]


def test_a_real_no_results_page_gives_an_empty_list() -> None:
    assert ddg.parse_results(NO_RESULTS_PAGE, 5) == []


def test_a_challenge_page_is_an_error() -> None:
    with pytest.raises(ddg.SearchUnavailable):
        ddg.parse_results(CHALLENGE_PAGE, 5)


def run_search(ctx: ToolContext, response: httpx.Response, query: str = "python") -> tuple:
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(ddg.SEARCH_URL).mock(return_value=response)
        result = WebSearchTool().run(WebSearchArgs(query=query, max_results=2), ctx)
    return result, route


def test_web_search_posts_the_query_with_the_configured_user_agent(ctx: ToolContext) -> None:
    result, route = run_search(ctx, httpx.Response(200, text=RESULTS_PAGE), "python downloads")

    assert not result.is_error
    assert result.output.splitlines()[0].startswith("1. ")
    assert "   https://www.python.org/downloads/" in result.output
    assert "3. " not in result.output  # max_results=2
    request = route.calls.last.request
    assert parse_qs(request.content.decode()) == {"q": ["python downloads"]}
    assert request.headers["user-agent"] == ctx.config.web.user_agent


@pytest.mark.parametrize(
    "response",
    [httpx.Response(202, text=CHALLENGE_PAGE), httpx.Response(200, text=CHALLENGE_PAGE)],
    ids=["non-200", "challenge-with-200"],
)
def test_a_refusal_or_challenge_is_an_error_result(
    ctx: ToolContext, response: httpx.Response
) -> None:
    result, _ = run_search(ctx, response)
    assert result.is_error
    assert result.output == f"ERROR: {ddg.UNAVAILABLE_MESSAGE}"


def test_a_network_error_is_an_error_result_not_a_crash(ctx: ToolContext) -> None:
    with respx.mock(assert_all_called=False) as mock:
        mock.post(ddg.SEARCH_URL).mock(side_effect=httpx.ConnectTimeout("timed out"))
        result = WebSearchTool().run(WebSearchArgs(query="x"), ctx)
    assert result.is_error and "web search failed: ConnectTimeout" in result.output


def test_no_results_is_reported_as_such(ctx: ToolContext) -> None:
    result, _ = run_search(ctx, httpx.Response(200, text=NO_RESULTS_PAGE))
    assert (result.output, result.is_error) == ("no results", False)


@pytest.mark.parametrize(("asked", "sent"), [(0, 1), (50, 10), (3, 3)])
def test_max_results_is_clamped(
    ctx: ToolContext, monkeypatch: pytest.MonkeyPatch, asked: int, sent: int
) -> None:
    seen: list[int] = []

    def fake(query: str, **kwargs: object) -> list[ddg.SearchHit]:
        seen.append(int(kwargs["max_results"]))  # type: ignore[call-overload]
        return []

    monkeypatch.setattr(ddg, "search", fake)
    WebSearchTool().run(WebSearchArgs(query="x", max_results=asked), ctx)
    assert seen == [sent]


def test_search_needs_no_permission(ctx: ToolContext) -> None:
    assert WebSearchTool().needs_permission(WebSearchArgs(query="x"), ctx) is False
