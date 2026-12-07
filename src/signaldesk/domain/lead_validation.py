"""Normalization and validation helpers for company and contact inputs."""

from __future__ import annotations

import ipaddress
import re
import unicodedata
from difflib import SequenceMatcher
from urllib.parse import urlsplit, urlunsplit

_DOMAIN_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_EMAIL_LOCAL_PART = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+$")
_NAME_SEPARATORS = re.compile(r"[^a-z0-9]+")


def normalize_company_name(value: str) -> str:
    """Return a case- and punctuation-insensitive company name key."""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(_NAME_SEPARATORS.sub(" ", normalized).split())


def company_name_similarity(first: str, second: str) -> float:
    """Compare normalized company names for a review warning, never auto-merge."""
    return SequenceMatcher(
        None,
        normalize_company_name(first),
        normalize_company_name(second),
    ).ratio()


def normalize_website_url(value: str | None) -> tuple[str | None, str | None]:
    """Validate an HTTP(S) URL and return its canonical URL and host key."""
    if value is None or not value.strip():
        return None, None

    raw_url = value.strip()
    if "://" not in raw_url:
        raw_url = f"https://{raw_url}"
    try:
        parsed = urlsplit(raw_url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Website URL must be a valid HTTP(S) URL.") from exc

    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.netloc
        or hostname is None
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("Website URL must be a valid HTTP(S) URL without credentials.")

    normalized_host = normalize_hostname(hostname)
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("Website URL port must be between 1 and 65535.")

    scheme = parsed.scheme.lower()
    normalized_port = port
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        normalized_port = None
    host_for_url = f"[{normalized_host}]" if ":" in normalized_host else normalized_host
    netloc = host_for_url
    if normalized_port is not None:
        netloc = f"{netloc}:{normalized_port}"
    canonical_url = urlunsplit(
        (scheme, netloc, parsed.path, parsed.query, parsed.fragment)
    )
    return canonical_url, normalized_host


def normalize_hostname(hostname: str) -> str:
    """Canonicalize a DNS hostname or IP literal without performing network I/O."""
    raw_host = hostname.rstrip(".").casefold()
    if not raw_host:
        raise ValueError("Website URL must include a hostname.")

    try:
        return ipaddress.ip_address(raw_host).compressed
    except ValueError:
        pass

    try:
        ascii_host = raw_host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError("Website URL hostname is invalid.") from exc
    if len(ascii_host) > 253:
        raise ValueError("Website URL hostname is too long.")

    labels = ascii_host.split(".")
    if len(labels) < 2 or any(
        len(label) > 63 or not _DOMAIN_LABEL.fullmatch(label)
        for label in labels
    ):
        raise ValueError("Website URL must include a valid domain name.")
    if labels[0] == "www":
        ascii_host = ".".join(labels[1:])
    return ascii_host


def normalize_email(value: str | None) -> tuple[str | None, str | None]:
    """Validate an optional email and return its trimmed and dedupe forms."""
    if value is None or not value.strip():
        return None, None

    email = value.strip()
    if len(email) > 254 or email.count("@") != 1:
        raise ValueError("Email must be a valid email address.")
    local_part, domain = email.rsplit("@", maxsplit=1)
    if (
        not local_part
        or len(local_part) > 64
        or local_part.startswith(".")
        or local_part.endswith(".")
        or ".." in local_part
        or not _EMAIL_LOCAL_PART.fullmatch(local_part)
    ):
        raise ValueError("Email must be a valid email address.")

    try:
        normalized_domain = normalize_hostname(domain)
    except ValueError as exc:
        raise ValueError("Email must be a valid email address.") from exc
    if ":" in normalized_domain or "." not in normalized_domain:
        raise ValueError("Email must be a valid email address.")

    normalized = f"{local_part.casefold()}@{normalized_domain}"
    return email, normalized


def normalize_linkedin_url(value: str | None) -> str | None:
    """Validate and canonicalize an optional LinkedIn profile URL."""
    url, domain = normalize_website_url(value)
    if url is None:
        return None
    if domain not in {"linkedin.com"} and not (
        domain is not None and domain.endswith(".linkedin.com")
    ):
        raise ValueError("LinkedIn URL must use the linkedin.com domain.")
    return url
