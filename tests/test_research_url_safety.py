import pytest

from signaldesk.research.url_safety import URLSafetyError, validate_public_url


@pytest.mark.parametrize(
    ("url", "scheme", "port"),
    [
        ("http://example.com", "http", 80),
        ("https://example.com/products", "https", 443),
        ("https://example.com:8443/path", "https", 8443),
    ],
)
def test_valid_public_urls_resolve_and_normalize(url, scheme, port) -> None:
    calls = []

    def resolver(hostname: str) -> tuple[str, ...]:
        calls.append(hostname)
        return ("8.8.8.8",)

    validated = validate_public_url(url, resolver=resolver)

    assert validated.scheme == scheme
    assert validated.port == port
    assert validated.resolved_addresses == ("8.8.8.8",)
    assert calls == ["example.com"]


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com",
        "file:///etc/passwd",
        "https://user:password@example.com",
        "https://localhost/",
        "https://api.localhost/",
        "https://printer.local/",
        "https://service.internal/",
        "https://127.0.0.1/",
        "https://10.2.3.4/",
        "https://172.16.0.1/",
        "https://192.168.1.1/",
        "https://169.254.1.1/",
        "https://224.0.0.1/",
        "https://0.0.0.0/",
        "https://192.0.2.1/",
        "http://0x7f.0.0.1/",
        "http://2130706433/",
        "https://[::1]/",
        "https://[fe80::1]/",
        "https://[fc00::1]/",
        "https://[ff02::1]/",
        "https://example.com:99999/",
        "https://bad host.example/",
        "https://127.0.0.999/",
        "",
    ],
)
def test_rejects_unsafe_or_malformed_urls(url) -> None:
    with pytest.raises(URLSafetyError):
        validate_public_url(
            url,
            resolver=lambda hostname: ("8.8.8.8",) if hostname else (),
        )


def test_rejects_hostname_when_any_dns_answer_is_not_public() -> None:
    with pytest.raises(URLSafetyError, match="non-public"):
        validate_public_url(
            "https://example.com",
            resolver=lambda host: ("8.8.8.8", "192.168.1.20") if host else (),
        )


def test_rejects_empty_or_invalid_dns_answers() -> None:
    with pytest.raises(URLSafetyError, match="did not resolve"):
        validate_public_url(
            "https://example.com",
            resolver=lambda host: () if host else ("8.8.8.8",),
        )
    with pytest.raises(URLSafetyError, match="invalid IP"):
        validate_public_url(
            "https://example.com",
            resolver=lambda host: ("not-an-ip",) if host else (),
        )


def test_rejects_dns_lookup_failures() -> None:
    def failed_lookup(_hostname: str) -> tuple[str, ...]:
        if not _hostname:
            return ()
        raise URLSafetyError("DNS resolution could not be completed safely.")

    with pytest.raises(URLSafetyError, match="DNS resolution"):
        validate_public_url("https://example.com", resolver=failed_lookup)
