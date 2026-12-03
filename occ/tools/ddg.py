"""A small client for DuckDuckGo's HTML results page (the search behind web_search).

This is an unofficial endpoint: its page layout can change at any time. All knowledge of it lives
in this module, and tests/fixtures/ddg_*.html hold real pages to test the parsing against.
Parsing uses Python's built-in "html.parser", never lxml: occ keeps its dependencies pure Python.

Attributes:
    SEARCH_URL: The endpoint the query is POSTed to.
    UNAVAILABLE_MESSAGE: The error text when DuckDuckGo does not give a results page.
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
    """One search result.

    Attributes:
        title: The link text.
        url: The target URL, with DuckDuckGo's redirect unwrapped.
        snippet: The result's summary text ('' if there is none).
    """

    title: str
    url: str
    snippet: str


def unwrap_href(href: str) -> str:
    """Turn DuckDuckGo's redirect link (//duckduckgo.com/l/?uddg=<target>) into the target.

    Args:
        href: The result link's href.

    Returns:
        The target URL; a direct link is returned unchanged (made absolute if needed).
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
    """Read the results from a results page, in order, without adverts.

    Args:
        page: The HTML of the results page.
        max_results: The most results returned.

    Returns:
        The results; an empty list for a real "no results" page.

    Raises:
        SearchUnavailable: The page has no results and does not say so (a challenge page, or a
            layout this module no longer knows).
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
    """Check whether a page is a genuine "no results" page.

    Args:
        soup: The parsed page.

    Returns:
        True for a "no results" page; False for a challenge or a changed layout.
    """
    if soup.select_one(".no-results") is not None:
        return True
    return "no results" in soup.get_text(" ", strip=True).lower()


def search(query: str, *, user_agent: str, timeout_s: float, max_results: int) -> list[SearchHit]:
    """POST the query to DuckDuckGo and parse the results page.

    Args:
        query: The search text; the only thing sent.
        user_agent: The User-Agent header.
        timeout_s: The request timeout.
        max_results: The most results returned.

    Returns:
        The results (possibly empty).

    Raises:
        SearchUnavailable: A non-200 answer, or a page that is not a results page.
        httpx.HTTPError: A network error.
    """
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
