"""_send_email retries transient SMTP failures and fails fast on permanent ones."""
import smtplib

import pytest

import emailer


class _FakeSMTP:
    def __init__(self, outcomes, calls):
        self._outcomes = outcomes
        self._calls = calls

    def __call__(self, host, port, timeout=None):
        self._calls.append(timeout)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ehlo(self):
        pass

    def starttls(self):
        pass

    def login(self, user, password):
        outcome = self._outcomes.pop(0)
        if outcome is not None:
            raise outcome

    def sendmail(self, *args):
        pass


@pytest.fixture
def smtp(monkeypatch):
    calls = []
    sleeps = []
    monkeypatch.setenv("CC_EMAIL_PASSWORD", "x")
    monkeypatch.setattr(emailer.time, "sleep", sleeps.append)
    monkeypatch.setattr(emailer.config, "EMAIL_RECIPIENTS", ["a@example.com"], raising=False)
    monkeypatch.setattr(emailer.config, "EMAIL_FROM", "bot@example.com", raising=False)

    def install(outcomes):
        monkeypatch.setattr(emailer.smtplib, "SMTP", _FakeSMTP(list(outcomes), calls))
        return calls, sleeps

    return install


def test_retries_after_disconnect_then_succeeds(smtp):
    calls, sleeps = smtp([smtplib.SMTPServerDisconnected("Connection unexpectedly closed"), None])
    emailer._send_email("s", "<p>h</p>")
    assert len(calls) == 2
    assert sleeps == [emailer._SMTP_RETRY_DELAYS[0]]
    assert all(t == emailer._SMTP_TIMEOUT for t in calls)


def test_gives_up_after_max_attempts(smtp):
    err = smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
    calls, sleeps = smtp([err] * emailer._SMTP_MAX_ATTEMPTS)
    with pytest.raises(smtplib.SMTPServerDisconnected):
        emailer._send_email("s", "<p>h</p>")
    assert len(calls) == emailer._SMTP_MAX_ATTEMPTS
    assert len(sleeps) == emailer._SMTP_MAX_ATTEMPTS - 1


def test_auth_rejection_fails_fast(smtp):
    calls, sleeps = smtp([smtplib.SMTPAuthenticationError(535, b"bad credentials")])
    with pytest.raises(smtplib.SMTPAuthenticationError):
        emailer._send_email("s", "<p>h</p>")
    assert len(calls) == 1
    assert sleeps == []


def test_temporary_4xx_is_retried(smtp):
    calls, sleeps = smtp([smtplib.SMTPResponseException(421, b"try later"), None])
    emailer._send_email("s", "<p>h</p>")
    assert len(calls) == 2
