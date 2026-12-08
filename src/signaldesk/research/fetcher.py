"""Bounded Requests-based fetcher honoring robots.txt and same-origin limits."""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import requests
from pydantic import BaseModel, ConfigDict, Field, field_validator

from signaldesk.research.extractors import extract_same_origin_links
from signaldesk.research.url_safety import (
    URLSafetyError,
    ValidatedURL,
    validate_public_url,
)

logger = logging.getLogger("signaldesk.research")

FetchStatus = Literal[
    "fetched",
    "blocked_by_robots",
    "rejected_url",
    "too_large",
    "timeout",
    "http_error",
    "parse_error",
]


@dataclass(frozen=True, slots=True)
class FetcherConfig:
    connect_timeout_seconds: float = 3.0
    read_timeout_seconds: float = 5.0
    max_response_bytes: int = 1_000_000
    max_robots_bytes: int = 128_000
    max_pages_per_run: int = 5
    max_candidate_links: int = 50
    user_agent: str = "SignalDeskResearchBot/1.0 (+public website research)"

    def __post_init__(self) -> None:
        if self.connect_timeout_seconds <= 0 or self.read_timeout_seconds <= 0:
            raise ValueError("Request timeouts must be positive.")
        if min(
            self.max_response_bytes,
            self.max_robots_bytes,
            self.max_pages_per_run,
            self.max_candidate_links,
        ) <= 0:
            raise ValueError("Research limits must be positive.")
        if not self.user_agent.strip():
            raise ValueError("A descriptive User-Agent is required.")


class FetchResult(BaseModel):
    """Structured outcome for one page request."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str = Field(max_length=2048)
    final_url: str | None = Field(default=None, max_length=2048)
    fetch_status: FetchStatus
    http_status: int | None = None
    content_type: str | None = Field(default=None, max_length=200)
    fetched_at: datetime
    page_title: str | None = Field(default=None, max_length=500)
    content_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    error_message: str | None = Field(default=None, max_length=240)
    html: str | None = Field(default=None, exclude=True, repr=False)

    @field_validator("fetched_at")
    @classmethod
    def require_aware_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Fetch timestamps must include a timezone.")
        return value.astimezone(timezone.utc)


class WebsiteFetcher:
    """Fetch a small set of public HTML pages without following redirects."""

    def __init__(
        self,
        *,
        config: FetcherConfig | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.config = config or FetcherConfig()
        self.session = session or requests.Session()
        self.session.trust_env = False
        if isinstance(self.session, requests.Session):
            self.session.auth = None
            self.session.proxies.clear()
            self.session.cookies.clear()

    def fetch_website(self, website_url: str) -> tuple[FetchResult, ...]:
        """Fetch the supplied site and a bounded set of same-origin links."""
        try:
            homepage = validate_public_url(website_url)
        except URLSafetyError as exc:
            return (self._result(website_url, "rejected_url", str(exc)),)

        robots, robots_error = self._load_robots(homepage)
        if robots is None:
            return (
                self._result(
                    homepage.url,
                    "http_error",
                    f"robots.txt could not be checked: {robots_error}",
                ),
            )

        if not robots.can_fetch(self.config.user_agent, homepage.url):
            return (
                self._result(
                    homepage.url,
                    "blocked_by_robots",
                    "The homepage is disallowed by robots.txt.",
                ),
            )

        results: list[FetchResult] = [self._fetch_page(homepage)]
        if results[0].fetch_status != "fetched" or self.config.max_pages_per_run == 1:
            return tuple(results)

        links = extract_same_origin_links(
            results[0].html or "",
            homepage.url,
            max_links=self.config.max_candidate_links,
        )
        for link in links:
            if len(results) >= self.config.max_pages_per_run:
                break
            try:
                candidate = validate_public_url(link)
            except URLSafetyError:
                results.append(self._result(link, "rejected_url", "URL validation failed."))
                continue
            if candidate.origin != homepage.origin:
                continue
            if not robots.can_fetch(self.config.user_agent, candidate.url):
                results.append(
                    self._result(
                        candidate.url,
                        "blocked_by_robots",
                        "The page is disallowed by robots.txt.",
                    )
                )
                continue
            results.append(self._fetch_page(candidate))
        return tuple(results)

    def _load_robots(
        self,
        homepage: ValidatedURL,
    ) -> tuple[RobotFileParser | None, str | None]:
        robots_url = urlunsplit(
            (homepage.scheme, urlsplit(homepage.origin).netloc, "/robots.txt", "", "")
        )
        try:
            safe_robots_url = validate_public_url(robots_url)
        except URLSafetyError as exc:
            return None, str(exc)
        if safe_robots_url.origin != homepage.origin:
            return None, "robots.txt resolved outside the supplied origin."

        response: requests.Response | None = None
        try:
            response = self._request(safe_robots_url.url)
            if 300 <= response.status_code < 400:
                return None, "robots.txt redirects are not followed."
            if response.status_code in {404, 410}:
                parser = RobotFileParser()
                parser.parse([])
                return parser, None
            if response.status_code in {401, 403}:
                parser = RobotFileParser()
                parser.parse(["User-agent: *", "Disallow: /"])
                return parser, None
            if not 200 <= response.status_code < 300:
                return None, f"robots.txt returned HTTP {response.status_code}."
            if _declared_size_exceeds(response, self.config.max_robots_bytes):
                return None, "robots.txt exceeded the configured size limit."
            body, error = self._read_body(response, self.config.max_robots_bytes)
            if error:
                return None, error
            parser = RobotFileParser()
            parser.parse(body.decode("utf-8", errors="replace").splitlines())
            return parser, None
        except requests.Timeout:
            return None, "robots.txt request timed out."
        except requests.RequestException:
            return None, "robots.txt request failed."
        finally:
            if response is not None:
                response.close()

    def _fetch_page(self, safe_url: ValidatedURL) -> FetchResult:
        response: requests.Response | None = None
        try:
            response = self._request(safe_url.url)
            status = response.status_code
            content_type = _content_type(response.headers.get("Content-Type"))
            if 300 <= status < 400:
                return self._result(
                    safe_url.url,
                    "rejected_url",
                    "Redirects are disabled.",
                    http_status=status,
                    content_type=content_type,
                )
            if not 200 <= status < 300:
                return self._result(
                    safe_url.url,
                    "http_error",
                    f"The page returned HTTP {status}.",
                    http_status=status,
                    content_type=content_type,
                )
            if _declared_size_exceeds(response, self.config.max_response_bytes):
                return self._result(
                    safe_url.url,
                    "too_large",
                    "The response exceeded the configured size limit.",
                    http_status=status,
                    content_type=content_type,
                )
            if content_type not in {"text/html", "application/xhtml+xml"}:
                return self._result(
                    safe_url.url,
                    "http_error",
                    "The response is not an HTML page.",
                    http_status=status,
                    content_type=content_type,
                )
            body, error = self._read_body(response, self.config.max_response_bytes)
            if error == "too_large":
                return self._result(
                    safe_url.url,
                    "too_large",
                    "The response exceeded the configured size limit.",
                    http_status=status,
                    content_type=content_type,
                )
            if error:
                return self._result(
                    safe_url.url,
                    "http_error",
                    error,
                    http_status=status,
                    content_type=content_type,
                )
            encoding = response.encoding or "utf-8"
            html = body.decode(encoding, errors="replace")
            return self._result(
                safe_url.url,
                "fetched",
                None,
                http_status=status,
                content_type=content_type,
                html=html,
                content_hash=hashlib.sha256(body).hexdigest(),
            )
        except requests.Timeout:
            return self._result(safe_url.url, "timeout", "The page request timed out.")
        except requests.RequestException:
            return self._result(safe_url.url, "http_error", "The page request failed.")
        finally:
            if response is not None:
                response.close()

    def _request(self, url: str) -> requests.Response:
        if isinstance(self.session, requests.Session):
            self.session.cookies.clear()
        return self.session.get(
            url,
            headers={"User-Agent": self.config.user_agent, "Accept": "text/html,*/*;q=0.1"},
            timeout=(
                self.config.connect_timeout_seconds,
                self.config.read_timeout_seconds,
            ),
            allow_redirects=False,
            stream=True,
        )

    @staticmethod
    def _read_body(
        response: requests.Response,
        max_bytes: int,
    ) -> tuple[bytes, str | None]:
        body = bytearray()
        for chunk in response.iter_content(chunk_size=8192):
            if not chunk:
                continue
            body.extend(chunk)
            if len(body) > max_bytes:
                return b"", "too_large"
        return bytes(body), None

    @staticmethod
    def _result(
        url: str,
        status: FetchStatus,
        error_message: str | None,
        *,
        http_status: int | None = None,
        content_type: str | None = None,
        html: str | None = None,
        content_hash: str | None = None,
        page_title: str | None = None,
    ) -> FetchResult:
        return FetchResult(
            url=url[:2048] or "about:invalid",
            final_url=url[:2048] if status != "rejected_url" else None,
            fetch_status=status,
            http_status=http_status,
            content_type=content_type,
            fetched_at=datetime.now(timezone.utc),
            page_title=page_title,
            content_hash=content_hash,
            error_message=error_message[:240] if error_message else None,
            html=html,
        )


def _content_type(value: str | None) -> str | None:
    return value.split(";", 1)[0].strip().lower()[:200] if value else None


def _declared_size_exceeds(response: requests.Response, max_bytes: int) -> bool:
    content_length = response.headers.get("Content-Length")
    if not content_length or not re.fullmatch(r"\d+", content_length.strip()):
        return False
    normalized_length = content_length.strip()
    return len(normalized_length) > 20 or int(normalized_length) > max_bytes
