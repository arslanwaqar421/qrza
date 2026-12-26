"""Outgoing mail: plain-text messages, sent by the worker over SMTP.

The API never talks to the mail server. It hands each message to a ``Mailer``
(``app.state.mailer``), only after the transaction behind it has committed:
``CeleryMailer`` queues the ``qrza.send_email`` task on the "critical" queue, and
the worker sends it with ``SmtpSender``. Tests swap in a mailer that captures.

Messages carry links with single-use tokens, so a message body is never logged
and the task's arguments are hidden from Celery's logs and monitoring. Headers
are built only from the recipient address, a fixed subject and the configured
sender: a carriage return or line feed in any of them is refused or replaced,
so no value can add a header. No display name ever reaches a header.
"""

import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage as MimeMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import formatdate, make_msgid, parseaddr
from typing import Protocol
from urllib.parse import urlencode

from anyio import to_thread
from celery import Celery

from qrza.core.config import Settings, SmtpSecurity
from qrza.core.logging import get_logger

SEND_EMAIL_TASK = "qrza.send_email"
MAIL_QUEUE = "critical"
SMTP_TIMEOUT_SECONDS = 30.0
_LINE_BREAKS = ("\r", "\n")

log = get_logger(__name__)


class MailNotConfiguredError(RuntimeError):
    """The worker has no SMTP host or sender address to send with."""


class MailDeliveryError(RuntimeError):
    """Sending failed; carries only the underlying error's type name, never its text
    (an SMTP error can quote the recipient's address)."""


def single_line(value: str) -> str:
    """A header value with every CR and LF turned into a space."""
    for ch in _LINE_BREAKS:
        value = value.replace(ch, " ")
    return value.strip()


# Characters a plain address never holds: they could add a header or a second
# recipient, or (quotes and parentheses, a comment in a header) make the To header
# name someone other than the envelope does.
ADDRESS_FORBIDDEN = (*_LINE_BREAKS, "\x00", ",", ";", "<", ">", " ", '"', "(", ")")


def plain_address(value: str) -> str:
    """A bare address for an envelope or To header; refuses anything that could add
    a header or a second recipient, or name another one."""
    address = value.strip()
    if not address or any(ch in address for ch in ADDRESS_FORBIDDEN) or address.count("@") != 1:
        raise ValueError("not a single plain email address")
    return address


@dataclass(frozen=True, slots=True)
class EmailMessage:
    """One plain-text mail to one recipient."""

    to: str
    subject: str
    body: str

    def as_task_kwargs(self) -> dict[str, str]:
        return {"to": self.to, "subject": self.subject, "body": self.body}


class Mailer(Protocol):
    async def send(self, message: EmailMessage) -> None:
        """Hand the message over for delivery; it is sent later, by the worker."""


@dataclass(frozen=True, slots=True)
class AppLinks:
    """Links in mails, opened by the mobile and admin apps.

    The token travels in the fragment (``#token=...``), which browsers never send
    to a server or put in a Referer header; the app reads it and posts it to the API.
    """

    base_url: str

    def verify_email(self, token: str) -> str:
        return f"{self.base_url}/verify-email#{urlencode({'token': token})}"

    def reset_password(self, token: str) -> str:
        return f"{self.base_url}/reset-password#{urlencode({'token': token})}"

    def workspace_invite(self, token: str) -> str:
        return f"{self.base_url}/invite#{urlencode({'token': token})}"

    def group_invite(self, token: str) -> str:
        return f"{self.base_url}/group-invite#{urlencode({'token': token})}"

    def notifications(self) -> str:
        return f"{self.base_url}/notifications"


def celery_producer(settings: Settings) -> Celery:
    """A Celery app that only publishes, to the broker the worker consumes."""
    celery = Celery("qrza", broker=settings.redis_url)
    celery.conf.update(
        task_serializer="json",
        accept_content=["json"],
        broker_connection_retry_on_startup=True,
    )
    return celery


class CeleryMailer:
    """Queues every message for the worker's ``qrza.send_email`` task."""

    def __init__(self, celery: Celery) -> None:
        self._celery = celery

    @classmethod
    def from_settings(cls, settings: Settings) -> "CeleryMailer":
        return cls(celery_producer(settings))

    async def send(self, message: EmailMessage) -> None:
        # Publishing talks to Redis, so it runs off the event loop.
        await to_thread.run_sync(self._publish, message)

    def _publish(self, message: EmailMessage) -> None:
        self._celery.send_task(
            SEND_EMAIL_TASK,
            kwargs=message.as_task_kwargs(),
            queue=MAIL_QUEUE,
            # The body holds a single-use link: keep it out of logs and events.
            argsrepr="()",
            kwargsrepr="{...}",
        )

    def close(self) -> None:
        self._celery.close()


class DisabledMailer:
    """No SMTP host configured (local and test only): messages are dropped."""

    async def send(self, message: EmailMessage) -> None:
        log.warning("email_not_sent", reason="smtp_not_configured")


@dataclass(frozen=True, slots=True)
class SmtpSender:
    """Sends one message per connection, with STARTTLS, implicit TLS or (locally) none."""

    host: str
    port: int
    sender: str
    security: SmtpSecurity
    username: str | None = None
    # Kept out of repr, so a logged or printed sender never shows it.
    password: str | None = field(default=None, repr=False)

    @classmethod
    def from_settings(cls, settings: Settings) -> "SmtpSender":
        if settings.smtp_host is None or settings.smtp_from is None:
            raise MailNotConfiguredError("set QRZA_SMTP_HOST and QRZA_SMTP_FROM to send mail")
        return cls(
            host=settings.smtp_host,
            port=settings.smtp_port_or_default,
            sender=settings.smtp_from,
            security=settings.smtp_security,
            username=settings.smtp_username,
            password=(
                settings.smtp_password.get_secret_value() if settings.smtp_password else None
            ),
        )

    def build(self, message: EmailMessage) -> MimeMessage:
        mime = MimeMessage(policy=SMTP_POLICY)
        mime["From"] = single_line(self.sender)
        mime["To"] = plain_address(message.to)
        mime["Subject"] = single_line(message.subject)
        mime["Date"] = formatdate(localtime=False)
        domain = self.envelope_sender.rpartition("@")[2] or None
        mime["Message-ID"] = make_msgid(domain=domain)
        mime.set_content(message.body)
        return mime

    @property
    def envelope_sender(self) -> str:
        return plain_address(parseaddr(single_line(self.sender))[1])

    def send(self, message: EmailMessage) -> None:
        mime = self.build(message)
        context = ssl.create_default_context()
        smtp: smtplib.SMTP
        if self.security is SmtpSecurity.SSL:
            smtp = smtplib.SMTP_SSL(
                self.host, self.port, timeout=SMTP_TIMEOUT_SECONDS, context=context
            )
        else:
            smtp = smtplib.SMTP(self.host, self.port, timeout=SMTP_TIMEOUT_SECONDS)
        with smtp:
            if self.security is SmtpSecurity.STARTTLS:
                smtp.starttls(context=context)
            if self.username is not None and self.password is not None:
                smtp.login(self.username, self.password)
            smtp.send_message(
                mime, from_addr=self.envelope_sender, to_addrs=[plain_address(message.to)]
            )
