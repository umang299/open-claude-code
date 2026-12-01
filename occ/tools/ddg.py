"""A small client for DuckDuckGo's HTML results page (the search behind web_search).

This is an unofficial endpoint: its page layout can change at any time. All knowledge of it lives
in this module, and tests/fixtures/ddg_*.html hold real pages to test the parsing against.
Parsing uses Python's built-in "html.parser", never lxml: occ has no native dependencies of its
own (Windows Smart App Control blocks unsigned native files).
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import httpx
from bs4 import BeautifulSoup

SEARCH_URL: str = "https://html.duckduckgo.com/html/"
UNAVAILABLE_MESSAGE: str = (
    "search is temporarily unavailable (DuckDuckGo refused the request); "
    "try web_fetch on a known site"
)
_DDG_HOSTS: frozenset[str] = frozenset({"duckduckgo.com", "html.duckduckgo.com"})


class SearchUnavailable(Exception):
    """DuckDuckGo did not give a results page: a refusal, a challenge, or a changed layout."""


@dataclass(frozen=True)
class SearchHit:
    """One search result: the link text, the target URL (redirects unwrapped), the snippet."""

    title: str
    url: str
    snippet: str


def unwrap_href(href: str) -> str:
    """Turn DuckDuckGo's redirect link (//duckduckgo.com/l/?uddg=<target>) into the target.

    A direct link is returned unchanged.
    """
    if href.startswith("//"):
        href = "https:" + href
    elif href.startswith("/"):
        href = "https://duckduckgo.com" + href
    parts = urlsplit(href)
    if (parts.hostname or "") in _DDG_HOSTS and parts.path.rstrip("/") == "/l":
        target = parse_qs(parts.query).get("uddg")
        if target:
            return target[0]
    return href


def parse_results(page: str, max_results: int) -> list[SearchHit]:
    """The results on a page, in order, without adverts, at most max_results of them.

    Returns [] for a real "no results" page. Raises SearchUnavailable for a page that has no
    results and does not say so (a challenge page, or a layout this module no longer knows).
    """
    soup = BeautifulSoup(page, "html.parser")
    hits: list[SearchHit] = []
    for link in soup.select("a.result__a"):
        if len(hits) >= max_results:
            break
        container = link.find_parent(class_="result")
        if container is not None and "result--ad" in container.get("class", []):
            continue
        url = unwrap_href(str(link.get("href", "")))
        if urlsplit(url).scheme not in ("http", "https") or "/y.js" in url:
            continue  # not a web page, or an advert tracking link
        snippet = container.select_one(".result__snippet") if container is not None else None
        hits.append(
            SearchHit(
                title=" ".join(link.get_text(" ", strip=True).split()),
                url=url,
                snippet=" ".join(snippet.get_text(" ", strip=True).split()) if snippet else "",
            )
        )
    if not hits and not _says_no_results(soup):
        raise SearchUnavailable(UNAVAILABLE_MESSAGE)
    return hits


def _says_no_results(soup: BeautifulSoup) -> bool:
    """True if the page is a genuine "no results" page (not a challenge or a changed layout)."""
    if soup.select_one(".no-results") is not None:
        return True
    return "no results" in soup.get_text(" ", strip=True).lower()


def search(query: str, *, user_agent: str, timeout_s: float, max_results: int) -> list[SearchHit]:
    """POST the query and parse the page. Raises SearchUnavailable or httpx.HTTPError."""
    response = httpx.post(
        SEARCH_URL,
        data={"q": query},
        headers={"User-Agent": user_agent},
        timeout=timeout_s,
        follow_redirects=True,
    )
    if response.status_code != 200:
        raise SearchUnavailable(UNAVAILABLE_MESSAGE)
    return parse_results(response.text, max_results)
