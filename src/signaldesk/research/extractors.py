"""Static HTML extraction that keeps every finding tied to page text."""

from __future__ import annotations

import re
from typing import Literal
from urllib.parse import urldefrag, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup
from bs4.exceptions import FeatureNotFound, ParserRejectedMarkup
from pydantic import BaseModel, ConfigDict

from signaldesk.research.url_safety import URLSafetyError, origin_for_url

EvidenceCategory = Literal[
    "page_title",
    "meta_description",
    "heading",
    "company_description",
    "product_service",
    "business_activity",
    "project_property",
    "geographic_information",
    "page_content",
]

_MAX_FACTS_PER_PAGE = 24
_MAX_EXCERPT_LENGTH = 400
_CLUTTER_PATTERN = re.compile(
    r"(?:^|[-_\s])(cookie|navigation|navbar|menu|footer|header|"
    r"advert|social|share|subscribe|modal|popup)(?:$|[-_\s])",
    re.IGNORECASE,
)
_CATEGORY_TERMS: tuple[tuple[EvidenceCategory, tuple[str, ...]], ...] = (
    ("product_service", ("product", "service", "solution", "platform", "software")),
    (
        "business_activity",
        ("develop", "manufactur", "build", "design", "supply", "distribut", "operate"),
    ),
    (
        "project_property",
        ("project", "property", "construction", "real estate", "building", "development"),
    ),
    (
        "geographic_information",
        (
            "based in",
            "located in",
            "headquartered",
            "serving ",
            "serves ",
            "across ",
            "india",
            "thailand",
            "singapore",
            "malaysia",
            "indonesia",
            "vietnam",
            "philippines",
            "australia",
            "united states",
            "united kingdom",
            "canada",
            "germany",
            "france",
            "japan",
            "china",
            "united arab emirates",
            "uae",
            "location",
            "region",
        ),
    ),
)


class ExtractedFact(BaseModel):
    """A literal page excerpt with a non-inferential presentation category."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    category: EvidenceCategory
    text: str


class PageExtraction(BaseModel):
    """Useful page metadata and bounded source-backed text candidates."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str | None
    meta_description: str | None
    headings: tuple[str, ...]
    facts: tuple[ExtractedFact, ...]


class HTMLExtractionError(ValueError):
    """Raised when HTML cannot be processed by the configured parser."""


def extract_page(html: str) -> PageExtraction:
    """Extract metadata, headings, and concise literal text excerpts."""
    if not isinstance(html, str):
        raise HTMLExtractionError("The page content is not text.")

    try:
        soup = BeautifulSoup(html, "html.parser")
    except (FeatureNotFound, ParserRejectedMarkup) as exc:
        raise HTMLExtractionError("The HTML page could not be parsed.") from exc
    for element in soup.find_all(
        [
            "script",
            "style",
            "noscript",
            "svg",
            "iframe",
            "nav",
            "header",
            "footer",
            "aside",
            "form",
            "button",
            "input",
        ]
    ):
        element.decompose()
    clutter = []
    concealed = []
    for element in soup.find_all(True):
        role = element.get("role", "")
        classes = element.get("class") or []
        identity = " ".join(
            (str(element.get("id", "")), " ".join(str(value) for value in classes))
        )
        style = str(element.get("style", "")).replace(" ", "").lower()
        if (
            element.has_attr("hidden")
            or str(element.get("aria-hidden", "")).lower() == "true"
            or "display:none" in style
            or "visibility:hidden" in style
        ):
            concealed.append(element)
        if role in {"navigation", "banner", "contentinfo"} or _CLUTTER_PATTERN.search(
            identity
        ):
            clutter.append(element)
    for element in (*concealed, *clutter):
        if element.parent is not None:
            element.decompose()

    title = _clean_text(soup.title.get_text(" ", strip=True)) if soup.title else None
    if title and len(title) > 500:
        title = title[:499].rstrip() + "…"
    description_tag = soup.find(
        "meta",
        attrs={"name": re.compile(r"^description$", re.IGNORECASE)},
    )
    meta_description = (
        _clean_text(str(description_tag.get("content", "")))
        if description_tag
        else None
    )
    if not meta_description:
        meta_description = None

    headings = tuple(
        dict.fromkeys(
            text
            for heading in soup.find_all(["h1", "h2", "h3"])
            if (text := _clean_text(heading.get_text(" ", strip=True)))
        )
    )

    facts: list[ExtractedFact] = []
    seen: set[str] = set()

    def add_fact(category: EvidenceCategory, text: str | None) -> None:
        if not text:
            return
        excerpt = _bounded_excerpt(text)
        key = excerpt.casefold()
        if key in seen or len(facts) >= _MAX_FACTS_PER_PAGE:
            return
        seen.add(key)
        facts.append(ExtractedFact(category=category, text=excerpt))

    add_fact("page_title", title)
    add_fact("meta_description", meta_description)
    for heading in headings:
        add_fact("heading", heading)

    content_root = soup.find(["main", "article"]) or soup.body or soup
    content_blocks = content_root.find_all(["p", "li", "blockquote"])
    for element in content_blocks:
        text = _clean_text(element.get_text(" ", strip=True))
        if len(text) < 35:
            continue
        add_fact(_categorize(text), text)
    if not content_blocks:
        add_fact("company_description", _clean_text(content_root.get_text(" ", strip=True)))

    return PageExtraction(
        title=title or None,
        meta_description=meta_description,
        headings=headings,
        facts=tuple(facts),
    )


def extract_same_origin_links(
    html: str,
    page_url: str,
    *,
    max_links: int = 50,
) -> tuple[str, ...]:
    """Find bounded, same-origin HTML page links from the supplied page."""
    if max_links <= 0:
        return ()
    try:
        page_origin = origin_for_url(page_url)
    except URLSafetyError:
        return ()
    soup = BeautifulSoup(html, "html.parser")

    candidates: list[str] = []
    seen = {page_url}
    for link in soup.find_all("a", href=True):
        href = str(link.get("href", "")).strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        absolute_url = urldefrag(urljoin(page_url, href))[0]
        try:
            candidate_origin = origin_for_url(absolute_url)
        except URLSafetyError:
            continue
        candidate_parts = urlsplit(absolute_url)
        canonical_candidate = urlunsplit(
            (
                candidate_parts.scheme.lower(),
                urlsplit(candidate_origin).netloc,
                candidate_parts.path or "/",
                candidate_parts.query,
                "",
            )
        )
        if candidate_origin != page_origin or canonical_candidate in seen:
            continue
        if _looks_like_asset(canonical_candidate):
            continue
        seen.add(canonical_candidate)
        candidates.append(canonical_candidate)
        if len(candidates) >= max_links:
            break
    return tuple(candidates)


def _categorize(text: str) -> EvidenceCategory:
    normalized = text.casefold()
    for category, terms in _CATEGORY_TERMS:
        if any(term in normalized for term in terms):
            return category
    return "company_description"


def _clean_text(value: str) -> str:
    return " ".join(value.split()).strip()


def _bounded_excerpt(text: str) -> str:
    if len(text) <= _MAX_EXCERPT_LENGTH:
        return text
    return text[: _MAX_EXCERPT_LENGTH - 1].rstrip() + "…"


def _looks_like_asset(url: str) -> bool:
    path = urlsplit(url).path.lower()
    return path.endswith(
        (
            ".pdf",
            ".doc",
            ".docx",
            ".xls",
            ".xlsx",
            ".png",
            ".jpg",
            ".jpeg",
            ".gif",
            ".svg",
            ".webp",
            ".ico",
            ".zip",
            ".mp4",
            ".mp3",
        )
    )
