import logging

from signaldesk.logging_config import SensitiveDataFilter, configure_logging


def test_sensitive_data_filter_redacts_credentials_and_email_addresses() -> None:
    record = logging.LogRecord(
        name="signaldesk.test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="api_key=unit-test-token Bearer abc.def email person@example.com",
        args=(),
        exc_info=None,
    )

    assert SensitiveDataFilter().filter(record)
    message = record.getMessage()

    assert "unit-test-token" not in message
    assert "abc.def" not in message
    assert "person@example.com" not in message
    assert "[REDACTED]" in message
    assert "[REDACTED_EMAIL]" in message


def test_logging_configuration_is_idempotent_and_rejects_unknown_levels() -> None:
    logger = configure_logging("warning")
    handler_count = len(logger.handlers)

    configure_logging("WARNING")

    assert len(logger.handlers) == handler_count
    assert logger.level == logging.WARNING

    try:
        configure_logging("VERBOSE")
    except ValueError as exc:
        assert "Unsupported logging level" in str(exc)
    else:
        raise AssertionError("Invalid logging levels must be rejected.")
