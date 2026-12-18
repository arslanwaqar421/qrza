"""The SMTP sender, the Celery mailer and the links in mails, with no network."""

import smtplib
from email import message_from_bytes
from email.policy import SMTP as SMTP_POLICY
from typing import Any, ClassVar

import pytest
from celery.exceptions import Retry
from structlog.testing import capture_logs

from qrza import worker
from qrza.core import mail
from qrza.core.config import SmtpSecurity
from qrza.core.mail import AppLinks, CeleryMailer, EmailMessage, MailDeliveryError, SmtpSender
from qrza.worker import celery_app


class FakeSmtp:
    """Stands in for smtplib.SMTP and SMTP_SSL, recording what was asked of it."""

    instances: ClassVar[list["FakeSmtp"]] = []

    def __init__(self, host: str, port: int, **kwargs: Any) -> None:
        self.host = host
        self.port = port
        self.kwargs = kwargs
        self.calls: list[str] = []
        self.sent: list[tuple[bytes, str, list[str]]] = []
        FakeSmtp.instances.append(self)

    def __enter__(self) -> "FakeSmtp":
        return self

    def __exit__(self, *exc: object) -> None:
        self.calls.append("quit")

    def starttls(self, **kwargs: Any) -> None:
        self.calls.append("starttls")

    def login(self, username: str, password: str) -> None:
        self.calls.append(f"login:{username}")

    def send_message(self, msg: Any, from_addr: str, to_addrs: list[str]) -> None:
        self.calls.append("send")
        self.sent.append((msg.as_bytes(), from_addr, to_addrs))


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeSmtp.instances = []
    monkeypatch.setattr(mail.smtplib, "SMTP", FakeSmtp)
    monkeypatch.setattr(mail.smtplib, "SMTP_SSL", FakeSmtp)


def sender(**values: Any) -> SmtpSender:
    defaults: dict[str, Any] = {
        "host": "smtp.mail.example",
        "port": 587,
        "sender": "QRZA <no-reply@qrza.example>",
        "security": SmtpSecurity.STARTTLS,
    }
    return SmtpSender(**{**defaults, **values})


def header_lines(raw: bytes) -> list[str]:
    head = raw.split(b"\r\n\r\n", 1)[0].decode()
    return head.split("\r\n")


def test_sends_plain_text_over_starttls_with_login() -> None:
    sender(username="qrza", password="smtp-secret").send(  # noqa: S106 - a test value
        EmailMessage(to="ayesha@example.test", subject="Hello", body="Open https://x/y?token=t\n")
    )
    (smtp,) = FakeSmtp.instances
    assert (smtp.host, smtp.port) == ("smtp.mail.example", 587)
    assert smtp.calls == ["starttls", "login:qrza", "send", "quit"]
    raw, from_addr, to_addrs = smtp.sent[0]
    assert from_addr == "no-reply@qrza.example"
    assert to_addrs == ["ayesha@example.test"]
    parsed = message_from_bytes(raw, policy=SMTP_POLICY)
    assert parsed["To"] == "ayesha@example.test"
    assert parsed["Subject"] == "Hello"
    assert parsed.get_content_type() == "text/plain"
    assert parsed.get_content() == "Open https://x/y?token=t\r\n"  # type: ignore[attr-defined]


def test_implicit_tls_and_plain_connections_skip_starttls() -> None:
    sender(security=SmtpSecurity.SSL, port=465).send(EmailMessage("a@b.example", "s", "b"))
    sender(security=SmtpSecurity.NONE, port=1025).send(EmailMessage("a@b.example", "s", "b"))
    assert [s.calls for s in FakeSmtp.instances] == [["send", "quit"], ["send", "quit"]]
    assert "context" in FakeSmtp.instances[0].kwargs


def test_a_line_break_in_the_subject_adds_no_header() -> None:
    sender().send(
        EmailMessage(
            to="ayesha@example.test",
            subject="Reset\r\nBcc: thief@evil.example\nX-Evil: 1",
            body="body",
        )
    )
    raw = FakeSmtp.instances[0].sent[0][0]
    names = [line.split(":", 1)[0].lower() for line in header_lines(raw) if line[:1] != " "]
    assert "bcc" not in names
    assert "x-evil" not in names
    assert names.count("subject") == 1
    assert FakeSmtp.instances[0].sent[0][2] == ["ayesha@example.test"]


@pytest.mark.parametrize(
    "to",
    [
        "ayesha@example.test\r\nBcc: thief@evil.example",
        "ayesha@example.test\nBcc: thief@evil.example",
        "ayesha@example.test, thief@evil.example",
        "Ayesha <ayesha@example.test>",
        "ayesha(comment)@example.test",
        '"ayesha"@example.test',
        "not-an-address",
        "",
    ],
)
def test_anything_but_one_plain_recipient_is_refused(to: str) -> None:
    with pytest.raises(ValueError, match="single plain email address"):
        sender().send(EmailMessage(to=to, subject="s", body="b"))
    assert FakeSmtp.instances == []


def test_smtp_errors_reach_the_task_for_its_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(self: FakeSmtp, *args: Any, **kwargs: Any) -> None:
        raise smtplib.SMTPServerDisconnected("gone")

    monkeypatch.setattr(FakeSmtp, "send_message", refuse)
    with pytest.raises(smtplib.SMTPException):
        sender().send(EmailMessage("a@b.example", "s", "b"))


def test_links_carry_the_token_in_the_fragment() -> None:
    links = AppLinks("https://app.qrza.example")
    assert links.verify_email("abc_-1") == "https://app.qrza.example/verify-email#token=abc_-1"
    assert links.reset_password("abc") == "https://app.qrza.example/reset-password#token=abc"
    assert links.group_invite("abc") == "https://app.qrza.example/group-invite#token=abc"


def test_the_smtp_password_is_kept_out_of_repr() -> None:
    assert "smtp-secret" not in repr(sender(username="qrza", password="smtp-secret"))  # noqa: S106


async def test_the_celery_mailer_queues_the_task_with_its_arguments_hidden() -> None:
    published: list[tuple[str, dict[str, Any]]] = []

    class FakeCelery:
        def send_task(self, name: str, **options: Any) -> None:
            published.append((name, options))

    message = EmailMessage(to="a@b.example", subject="s", body="secret link")
    await CeleryMailer(FakeCelery()).send(message)  # type: ignore[arg-type]
    ((name, options),) = published
    assert name == "qrza.send_email"
    assert options["queue"] == "critical"
    assert options["kwargs"] == {"to": "a@b.example", "subject": "s", "body": "secret link"}
    assert "secret" not in options["kwargsrepr"] + options["argsrepr"]


def test_the_worker_retries_mail_a_bounded_number_of_times() -> None:
    task = celery_app.tasks["qrza.send_email"]
    assert task.max_retries == worker.MAIL_MAX_RETRIES == 5
    assert celery_app.conf.task_routes["qrza.send_email"] == {"queue": "critical"}
    for retries in range(10):
        countdown = worker.mail_retry_countdown(retries)
        assert 1 <= countdown <= min(900, 30 * 2**retries)


MAIL_KWARGS = {"to": "ayesha@example.test", "subject": "s", "body": "open /x#token=secret-token"}


@pytest.fixture
def refusing_smtp(monkeypatch: pytest.MonkeyPatch) -> None:
    """The worker sends with a configured sender whose server refuses the recipient;
    the error's text quotes the address."""

    def refuse(self: FakeSmtp, *args: Any, **kwargs: Any) -> None:
        raise smtplib.SMTPRecipientsRefused({"ayesha@example.test": (550, b"no such user")})

    monkeypatch.setattr(FakeSmtp, "send_message", refuse)
    monkeypatch.setattr(worker.SmtpSender, "from_settings", classmethod(lambda cls, _: sender()))


@pytest.mark.usefixtures("refusing_smtp")
def test_a_retry_is_republished_with_its_arguments_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = celery_app.tasks["qrza.send_email"]
    asked: list[dict[str, Any]] = []

    def retry(**options: Any) -> Retry:
        asked.append(options)
        return Retry(exc=options["exc"], when=options["countdown"])

    monkeypatch.setattr(task, "retry", retry)
    with capture_logs() as logs:
        result = task.apply(kwargs=MAIL_KWARGS)
    assert result.state == "RETRY"
    (options,) = asked
    assert options["argsrepr"] == "()"
    assert options["kwargsrepr"] == "{...}"
    assert options["max_retries"] == 5
    assert 1 <= options["countdown"] <= 30
    assert isinstance(options["exc"], MailDeliveryError)
    assert str(options["exc"]) == "SMTPRecipientsRefused"
    assert logs == [
        {
            "event": "email_send_retrying",
            "error": "SMTPRecipientsRefused",
            "attempt": 1,
            "log_level": "warning",
        }
    ]


@pytest.mark.usefixtures("refusing_smtp")
def test_the_final_failure_names_only_the_error_type() -> None:
    task = celery_app.tasks["qrza.send_email"]
    with capture_logs() as logs:
        result = task.apply(kwargs=MAIL_KWARGS, retries=5)
    assert result.state == "FAILURE"
    assert isinstance(result.result, MailDeliveryError)
    assert str(result.result) == "SMTPRecipientsRefused"
    assert result.result.__cause__ is None
    assert result.result.__suppress_context__
    assert logs == [
        {
            "event": "email_send_failed",
            "error": "SMTPRecipientsRefused",
            "attempts": 6,
            "log_level": "error",
        }
    ]
    for secret in ("ayesha@example.test", "secret-token"):
        assert secret not in repr(logs) + repr(result.result)
