"""web_fetch (T2, close-out C1). No network: DNS is replaced and HTTP goes through respx.
The search client is tested in test_ddg.py."""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from occ.config import OccConfig
from occ.tools.base import Scope, ToolContext
from occ.tools.web import (
    UNTRUSTED_NOTE,
    WebFetchArgs,
    WebFetchTool,
    address_problem,
    html_to_markdown,
    normalize_url,
)

PUBLIC_IP = "93.184.216.34"
REAL_GETADDRINFO = socket.getaddrinfo


@pytest.fixture
def ctx(tmp_path: Path) -> ToolContext:
    return ToolContext(cwd=tmp_path, config=OccConfig())


@pytest.fixture
def public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Names ending in .example resolve to a public address. Everything else uses the real
    resolver, which handles IP literals and localhost without any network."""

    def fake(host: str, port: Any, *args: Any, **kwargs: Any) -> list[tuple[Any, ...]]:
        if host.endswith(".example"):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, port or 80))]
        return REAL_GETADDRINFO(host, port, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", fake)


# --- web_fetch: blocked addresses -----------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/file",
        "http://127.0.0.1/",
        "http://localhost/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://0.0.0.0/",
    ],
)
def test_local_and_private_addresses_are_blocked_before_any_request(
    url: str, ctx: ToolContext
) -> None:
    problem = WebFetchTool().validate(WebFetchArgs(url=url), ctx)
    assert problem is not None, url


def test_a_host_name_that_resolves_to_a_private_address_is_blocked(
    monkeypatch: pytest.MonkeyPatch, ctx: ToolContext
) -> None:
    def private(host: str, port: Any, *args: Any, **kwargs: Any) -> list[tuple[Any, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", 80))]

    monkeypatch.setattr(socket, "getaddrinfo", private)
    problem = address_problem("http://intranet.example/")
    assert problem is not None and "10.1.2.3" in problem


def test_one_bad_address_among_several_blocks_the_host(monkeypatch: pytest.MonkeyPatch) -> None:
    def mixed(host: str, port: Any, *args: Any, **kwargs: Any) -> list[tuple[Any, ...]]:
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, 80)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", mixed)
    assert address_problem("http://mixed.example/") is not None


def test_a_public_url_redirecting_to_loopback_is_blocked(
    public_dns: None, ctx: ToolContext
) -> None:
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://public.example/start").mock(
            return_value=httpx.Response(302, headers={"location": "http://127.0.0.1:8080/secret"})
        )
        loopback = mock.get("http://127.0.0.1:8080/secret").mock(
            return_value=httpx.Response(200, text="secret")
        )
        result = WebFetchTool().run(WebFetchArgs(url="https://public.example/start"), ctx)

    assert result.is_error
    assert "127.0.0.1" in result.output
    assert not loopback.called  # the request to the model server was never sent


def test_more_than_five_redirects_is_an_error(public_dns: None, ctx: ToolContext) -> None:
    with respx.mock(assert_all_called=False) as mock:
        for index in range(8):
            mock.get(f"https://hop{index}.example/").mock(
                return_value=httpx.Response(
                    302, headers={"location": f"https://hop{index + 1}.example/"}
                )
            )
        result = WebFetchTool().run(WebFetchArgs(url="https://hop0.example/"), ctx)
    assert result.is_error and "too many redirects" in result.output


# --- web_fetch: content ---------------------------------------------------------------------

ARTICLE = (
    "<html><head><title>Guide to Things</title></head><body>"
    "<article><h1>Heading Text</h1>"
    + "".join(
        f"<p>Paragraph {i}: this is a sentence about the subject with enough words to count "
        "as real article text for the extractor, so the main content is kept.</p>"
        for i in range(12)
    )
    + "</article></body></html>"
)


def test_html_becomes_markdown_with_the_heading_kept(public_dns: None, ctx: ToolContext) -> None:
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://page.example/").mock(
            return_value=httpx.Response(
                200, text=ARTICLE, headers={"content-type": "text/html; charset=utf-8"}
            )
        )
        result = WebFetchTool().run(WebFetchArgs(url="https://page.example/"), ctx)

    assert not result.is_error
    assert "Heading Text" in result.output
    assert "Paragraph 3" in result.output
    assert "<p>" not in result.output


def test_output_starts_with_url_title_and_the_untrusted_note(
    public_dns: None, ctx: ToolContext
) -> None:
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://page.example/").mock(
            return_value=httpx.Response(200, text=ARTICLE, headers={"content-type": "text/html"})
        )
        output = WebFetchTool().run(WebFetchArgs(url="https://page.example/"), ctx).output

    lines = output.splitlines()
    assert lines[0] == "URL: https://page.example/"
    assert lines[1] == "Title: Guide to Things"
    assert lines[2] == UNTRUSTED_NOTE
    assert lines[3] == "---"


def test_a_big_body_is_cut_and_says_so(public_dns: None, ctx: ToolContext) -> None:
    ctx.config.web.fetch_max_bytes = 1000
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://big.example/").mock(
            return_value=httpx.Response(
                200, text="word " * 2000, headers={"content-type": "text/plain"}
            )
        )
        output = WebFetchTool().run(WebFetchArgs(url="https://big.example/"), ctx).output
    assert "[page cut at 1,000 bytes]" in output


def test_a_pdf_is_refused_with_an_unsupported_type_error(
    public_dns: None, ctx: ToolContext
) -> None:
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://doc.example/a.pdf").mock(
            return_value=httpx.Response(
                200, content=b"%PDF-1.4", headers={"content-type": "application/pdf"}
            )
        )
        result = WebFetchTool().run(WebFetchArgs(url="https://doc.example/a.pdf"), ctx)
    assert result.is_error
    assert result.output == "ERROR: unsupported content type application/pdf"


def test_permission_key_and_scopes_for_a_fetch(ctx: ToolContext) -> None:
    tool = WebFetchTool()
    args = WebFetchArgs(url="https://Docs.Python.org/3/library/")
    assert tool.needs_permission(args, ctx) is True
    assert tool.permission_key(args, ctx) == "web_fetch:docs.python.org"
    assert tool.remember_scopes(args, ctx) == frozenset({Scope.SESSION, Scope.PROJECT})
    assert "host: docs.python.org" in tool.describe_call(args)


def test_a_scheme_is_added_when_the_model_leaves_it_out() -> None:
    assert normalize_url("example.com/page") == "https://example.com/page"
    assert normalize_url("ftp://example.com") == "ftp://example.com"


NOISY_PAGE = (
    "<html><head><title>Noisy</title><style>.x{color:red}</style></head><body>"
    "<header>SITE-HEADER</header><nav><a href='/a'>NAV-LINK</a></nav>"
    "<main><h1>Main Heading</h1><h2>Sub</h2>"
    "<p>Body with a <a href='https://docs.example/x'>docs link</a>.</p>"
    "<script>var SECRET_SCRIPT = 1;</script></main>"
    "<aside>SIDEBAR</aside><form>FORM-TEXT</form><footer>FOOTER-TEXT</footer></body></html>"
)


def test_html_extraction_drops_boilerplate_and_keeps_main_with_links() -> None:
    title, text = html_to_markdown(NOISY_PAGE)

    assert title == "Noisy"
    assert "# Main Heading" in text and "## Sub" in text
    assert "[docs link](https://docs.example/x)" in text
    for gone in ("SECRET_SCRIPT", "NAV-LINK", "SITE-HEADER", "SIDEBAR", "FORM-TEXT", "FOOTER-TEXT"):
        assert gone not in text, gone
    assert "color:red" not in text


def test_html_extraction_prefers_article_then_body_and_collapses_blank_lines() -> None:
    page = "<body><div>OUTSIDE</div><article><p>one</p>\n\n\n\n<p>two</p></article></body>"
    _, text = html_to_markdown(page)
    assert "OUTSIDE" not in text
    assert text == "one\n\ntwo"
    _, body_text = html_to_markdown("<body><div>plain body</div></body>")
    assert body_text == "plain body"
