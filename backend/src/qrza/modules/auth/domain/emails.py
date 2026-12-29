"""The text of the mails the auth module sends.

Plain text, in the product's own words only: nothing a user typed (such as a
display name) goes into a mail, because sign-up lets anyone address a mail to any
email address.
"""

from datetime import UTC, datetime

from qrza.core.ip_location import Place
from qrza.core.mail import EmailMessage

PRODUCT = "QRZA"
# DB-IP's licence (CC BY 4.0) asks for this link wherever a place is shown.
PLACE_CREDIT = "IP Geolocation by DB-IP (https://db-ip.com)"


def place_label(place: Place) -> str | None:
    """Such as "Near Lahore, Pakistan", or None when nothing is known."""
    if place.city:
        return "Near " + ", ".join(part for part in (place.city, place.country) if part)
    return f"In {place.country}" if place.country else None


def welcome_email(to: str) -> EmailMessage:
    return EmailMessage(
        to=to,
        subject=f"Welcome to {PRODUCT}",
        body=(
            "Hello,\n\n"
            f"Your email address is confirmed. Welcome to {PRODUCT}.\n\n"
            "You can now split bills, keep track of who owes what and record"
            " settlements.\n\n"
            f"{PRODUCT}\n"
        ),
    )


def sign_in_notice_email(to: str, *, device: str, place: Place, at: datetime) -> EmailMessage:
    """``device`` must be fixed words (see ``devices.device_label``)."""
    where = place_label(place)
    details = f"Device: {device}\n"
    if where:
        details += f"Place: {where}\n"
    details += f"Time: {at.astimezone(UTC):%d %B %Y at %H:%M} UTC\n"
    if where:
        details += (
            f"\nThe place is worked out from the internet address and may be off. {PLACE_CREDIT}\n"
        )
    return EmailMessage(
        to=to,
        subject=f"New sign-in to your {PRODUCT} account",
        body=(
            "Hello,\n\n"
            f"Your {PRODUCT} account was just signed in to.\n\n"
            f"{details}\n"
            "If this was you, there is nothing to do.\n\n"
            f'If it was not you, open {PRODUCT}, sign that device out under "Signed-in'
            ' devices", and change your password if your account has one.\n\n'
            f"{PRODUCT}\n"
        ),
    )


def verification_email(to: str, link: str) -> EmailMessage:
    return EmailMessage(
        to=to,
        subject=f"Verify your email for {PRODUCT}",
        body=(
            "Hello,\n\n"
            f"Please confirm that this is your email address for {PRODUCT} by opening"
            " this link within 24 hours:\n\n"
            f"{link}\n\n"
            f"If you did not create a {PRODUCT} account, you can ignore this email.\n\n"
            f"{PRODUCT}\n"
        ),
    )


def password_reset_email(to: str, link: str) -> EmailMessage:
    return EmailMessage(
        to=to,
        subject=f"Reset your {PRODUCT} password",
        body=(
            "Hello,\n\n"
            f"Someone asked to reset the password of your {PRODUCT} account. To choose a"
            " new password, open this link within 30 minutes:\n\n"
            f"{link}\n\n"
            "Choosing a new password signs you out on every device.\n\n"
            "If you did not ask for this, you can ignore this email: your password stays"
            " the same.\n\n"
            f"{PRODUCT}\n"
        ),
    )
