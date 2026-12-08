"""URL and DNS checks for public website research."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Callable
from urllib.parse import SplitResult, urlsplit, urlunsplit

import dns.exception
import dns.resolver

_LOCAL_SUFFIXES = (
    ".internal",
    ".local",
    ".localhost",
    ".localdomain",
    ".lan",
    ".home",
    ".home.arpa",
    ".corp",
    ".intranet",
    ".private",
    ".test",
    ".invalid",
    ".example",
    ".onion",
    ".arpa",
)
_DOMAIN_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_NUMERIC_HOST = re.compile(
    r"^(?:(?:0x[0-9a-f]+|[0-9]+)\.)*(?:0x[0-9a-f]+|[0-9]+)$",
    re.IGNORECASE,
)


class URLSafetyError(ValueError):
    """Raised when a URL cannot be proven to target a public host."""


@dataclass(frozen=True, slots=True)
class ValidatedURL:
    """Canonical URL and the addresses observed during validation."""

    url: str
    scheme: str
    hostname: str
    port: int
    origin: str
    resolved_addresses: tuple[str, ...]


def resolve_hostname(hostname: str) -> tuple[str, ...]:
    """Resolve A and AAAA records with a bounded DNS lookup."""
    try:
        resolver = dns.resolver.Resolver(configure=True)
    except (OSError, dns.exception.DNSException) as exc:
        raise URLSafetyError("DNS resolution could not be completed safely.") from exc
    resolver.timeout = 1.0
    resolver.lifetime = 2.0
    addresses: set[str] = set()

    for record_type in ("A", "AAAA"):
        try:
            answer = resolver.resolve(f"{hostname}.", record_type, lifetime=2.0)
        except dns.resolver.NoAnswer:
            continue
        except (OSError, dns.exception.DNSException) as exc:
            raise URLSafetyError("DNS resolution could not be completed safely.") from exc
        addresses.update(str(record.address) for record in answer)

    if not addresses:
        raise URLSafetyError("The hostname did not resolve to an IP address.")
    return tuple(sorted(addresses))


def validate_public_url(
    url: str,
    *,
    resolver: Callable[[str], tuple[str, ...]] | None = None,
) -> ValidatedURL:
    """Validate an HTTP(S) URL and require every resolved address to be public."""
    if not isinstance(url, str) or not url or len(url) > 2048:
        raise URLSafetyError("The URL is empty or exceeds the supported length.")
    if any(ord(character) < 32 or character.isspace() for character in url):
        raise URLSafetyError("The URL contains whitespace or control characters.")

    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise URLSafetyError("The URL is malformed.") from exc

    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise URLSafetyError("Only HTTP and HTTPS URLs are allowed.")
    if not parsed.netloc or parsed.username is not None or parsed.password is not None:
        raise URLSafetyError("The URL must contain a host and no credentials.")

    raw_hostname = parsed.hostname
    if not raw_hostname or "%" in raw_hostname:
        raise URLSafetyError("The URL contains an invalid hostname.")
    hostname = _normalize_hostname(raw_hostname)
    if _is_local_hostname(hostname):
        raise URLSafetyError("Local and internal hostnames are not allowed.")

    default_port = 443 if scheme == "https" else 80
    target_port = port if port is not None else default_port
    try:
        literal_address = ipaddress.ip_address(hostname)
    except ValueError:
        # Reject malformed dotted-numeric addresses rather than treating them as DNS names.
        if _NUMERIC_HOST.fullmatch(hostname):
            raise URLSafetyError("The URL contains an invalid IP address.")
        try:
            address_values = (resolver or resolve_hostname)(hostname)
        except URLSafetyError:
            raise
        except (OSError, dns.exception.DNSException) as exc:
            raise URLSafetyError(
                "DNS resolution could not be completed safely."
            ) from exc
    else:
        address_values = (str(literal_address),)

    addresses = tuple(sorted({str(value) for value in address_values}))
    if not addresses:
        raise URLSafetyError("The hostname did not resolve to an IP address.")
    for value in addresses:
        try:
            address = ipaddress.ip_address(value)
        except ValueError as exc:
            raise URLSafetyError("DNS returned an invalid IP address.") from exc
        if not _is_public_address(address):
            raise URLSafetyError("The URL resolves to a non-public IP address.")

    netloc = _format_netloc(hostname, target_port, default_port)
    path = parsed.path or "/"
    canonical_url = urlunsplit(
        SplitResult(scheme, netloc, path, parsed.query, "")
    )
    return ValidatedURL(
        url=canonical_url,
        scheme=scheme,
        hostname=hostname,
        port=target_port,
        origin=f"{scheme}://{netloc}",
        resolved_addresses=addresses,
    )


def origin_for_url(url: str) -> str:
    """Return a normalized HTTP(S) origin without performing DNS resolution."""
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise URLSafetyError("The URL is malformed.") from exc
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.hostname:
        raise URLSafetyError("The URL must have an HTTP(S) origin.")
    if parsed.username is not None or parsed.password is not None:
        raise URLSafetyError("URL credentials are not allowed.")
    hostname = _normalize_hostname(parsed.hostname)
    if _is_local_hostname(hostname):
        raise URLSafetyError("Local and internal hostnames are not allowed.")
    default_port = 443 if scheme == "https" else 80
    target_port = port if port is not None else default_port
    return f"{scheme}://{_format_netloc(hostname, target_port, default_port)}"


def _normalize_hostname(hostname: str) -> str:
    hostname = hostname.rstrip(".").lower()
    try:
        return str(ipaddress.ip_address(hostname))
    except ValueError:
        pass

    try:
        ascii_hostname = hostname.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise URLSafetyError("The URL contains an invalid hostname.") from exc
    if len(ascii_hostname) > 253:
        raise URLSafetyError("The hostname is too long.")

    labels = ascii_hostname.split(".")
    if not labels or any(not _DOMAIN_LABEL.fullmatch(label) for label in labels):
        raise URLSafetyError("The URL contains an invalid hostname.")
    return ascii_hostname


def _is_local_hostname(hostname: str) -> bool:
    return (
        "." not in hostname
        or hostname == "localhost"
        or hostname.endswith(".localhost")
        or any(hostname.endswith(suffix) for suffix in _LOCAL_SUFFIXES)
    )


def _is_public_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return (
        address.is_global
        and not address.is_private
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_multicast
        and not address.is_reserved
        and not address.is_unspecified
    )


def _format_netloc(hostname: str, port: int, default_port: int) -> str:
    if ":" in hostname:
        hostname = f"[{hostname}]"
    if port != default_port:
        return f"{hostname}:{port}"
    return hostname
