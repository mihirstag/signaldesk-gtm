from unittest.mock import Mock

import requests

from signaldesk.research.fetcher import FetcherConfig, WebsiteFetcher


def _response(
    status: int = 200,
    body: bytes = b"",
    *,
    content_type: str = "text/html; charset=utf-8",
    headers: dict[str, str] | None = None,
) -> Mock:
    response = Mock()
    response.status_code = status
    response.headers = {
        "Content-Type": content_type,
        "Content-Length": str(len(body)),
        **(headers or {}),
    }
    response.iter_content.return_value = [body]
    response.encoding = "utf-8"
    return response


def _fetcher(responses, **config_values):
    session = Mock()
    session.get.side_effect = responses
    fetcher = WebsiteFetcher(
        config=FetcherConfig(**config_values),
        session=session,
    )
    return fetcher, session


def test_fetches_bounded_html_pages_with_robots_and_same_origin_only() -> None:
    robots = _response(body=b"User-agent: *\nDisallow: /blocked")
    home = _response(
        body=(
            b'<html><body><a href="/about">About</a>'
            b'<a href="https://other.example/page">Outside</a></body></html>'
        )
    )
    about = _response(body=b"<html><title>About</title><p>Company details</p></html>")
    fetcher, session = _fetcher([robots, home, about], max_pages_per_run=2)

    results = fetcher.fetch_website("https://8.8.8.8/")

    assert [result.fetch_status for result in results] == ["fetched", "fetched"]
    assert [result.url for result in results] == [
        "https://8.8.8.8/",
        "https://8.8.8.8/about",
    ]
    assert session.get.call_count == 3
    for call in session.get.call_args_list:
        assert call.kwargs["allow_redirects"] is False
        assert call.kwargs["stream"] is True
        assert call.kwargs["timeout"] == (3.0, 5.0)
        assert "SignalDeskResearchBot" in call.kwargs["headers"]["User-Agent"]
    assert fetcher.session.trust_env is False


def test_http_error_timeout_and_content_type_rejection_are_structured() -> None:
    failed, _ = _fetcher(
        [_response(body=b"User-agent: *"), _response(503, b"down")],
        max_pages_per_run=1,
    )
    timed_out, _ = _fetcher(
        [_response(body=b"User-agent: *"), requests.Timeout()],
        max_pages_per_run=1,
    )
    non_html, _ = _fetcher(
        [
            _response(body=b"User-agent: *"),
            _response(content_type="application/pdf", body=b"pdf"),
        ],
        max_pages_per_run=1,
    )

    assert failed.fetch_website("https://8.8.8.8/")[0].fetch_status == "http_error"
    assert timed_out.fetch_website("https://8.8.8.8/")[0].fetch_status == "timeout"
    result = non_html.fetch_website("https://8.8.8.8/")[0]
    assert result.fetch_status == "http_error"
    assert "not an HTML page" in result.error_message


def test_rejects_redirects_without_following_or_requesting_destination() -> None:
    redirect = _response(
        302,
        b"",
        headers={"Location": "http://127.0.0.1/admin"},
    )
    fetcher, session = _fetcher(
        [_response(body=b"User-agent: *"), redirect],
        max_pages_per_run=1,
    )

    result = fetcher.fetch_website("https://8.8.8.8/")[0]

    assert result.fetch_status == "rejected_url"
    assert result.http_status == 302
    assert session.get.call_count == 2
    assert session.get.call_args_list[-1].kwargs["allow_redirects"] is False


def test_rejects_oversized_content_length_and_streamed_body() -> None:
    declared = _response(
        body=b"",
        headers={"Content-Length": "1000"},
    )
    streamed = _response(body=b"")
    streamed.iter_content.return_value = [b"x" * 40]
    fetcher, _ = _fetcher(
        [_response(body=b"User-agent: *"), declared],
        max_pages_per_run=1,
        max_response_bytes=20,
    )
    stream_fetcher, _ = _fetcher(
        [_response(body=b"User-agent: *"), streamed],
        max_pages_per_run=1,
        max_response_bytes=20,
    )

    assert fetcher.fetch_website("https://8.8.8.8/")[0].fetch_status == "too_large"
    assert (
        stream_fetcher.fetch_website("https://8.8.8.8/")[0].fetch_status
        == "too_large"
    )


def test_robots_denial_and_lookup_failure_prevent_page_requests() -> None:
    denied, denied_session = _fetcher(
        [_response(body=b"User-agent: *\nDisallow: /")],
    )
    failed, failed_session = _fetcher(
        [requests.Timeout()],
    )

    denied_result = denied.fetch_website("https://8.8.8.8/")[0]
    failed_result = failed.fetch_website("https://8.8.8.8/")[0]

    assert denied_result.fetch_status == "blocked_by_robots"
    assert denied_session.get.call_count == 1
    assert failed_result.fetch_status == "http_error"
    assert "robots.txt could not be checked" in failed_result.error_message
    assert failed_session.get.call_count == 1


def test_robots_redirect_fails_closed_and_page_limit_is_respected() -> None:
    robots_redirect = _response(301, headers={"Location": "https://8.8.8.8/robots"})
    redirect_fetcher, redirect_session = _fetcher([robots_redirect])

    result = redirect_fetcher.fetch_website("https://8.8.8.8/")[0]

    assert result.fetch_status == "http_error"
    assert redirect_session.get.call_count == 1

    robots = _response(body=b"User-agent: *")
    home = _response(
        body=b'<a href="/one">One</a><a href="/two">Two</a>'
    )
    one = _response(body=b"<p>One</p>")
    bounded, bounded_session = _fetcher(
        [robots, home, one],
        max_pages_per_run=2,
    )
    results = bounded.fetch_website("https://8.8.8.8/")
    assert len(results) == 2
    assert bounded_session.get.call_count == 3


def test_unsafe_initial_url_is_rejected_before_any_http_request() -> None:
    fetcher, session = _fetcher([])

    result = fetcher.fetch_website("http://127.0.0.1/admin")[0]

    assert result.fetch_status == "rejected_url"
    assert session.get.call_count == 0
