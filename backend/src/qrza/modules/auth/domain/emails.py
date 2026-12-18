"""The text of the mails the auth module sends.

Plain text, in the product's own words only: nothing a user typed (such as a
display name) goes into a mail, because sign-up lets anyone address a mail to any
email address.
"""

from qrza.core.mail import EmailMessage

PRODUCT = "QRZA"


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
