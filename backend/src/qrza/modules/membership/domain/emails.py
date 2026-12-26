"""The text of the workspace invitation mail.

Plain text in the product's own words only. Nothing a user typed goes into it:
not the workspace's name and not the inviter's display name, which anyone can set
to something that reads as an address or an instruction (the invitee sees both on
the invitation's own page, after opening the link).
"""

from qrza.core.mail import EmailMessage

PRODUCT = "QRZA"


def workspace_invitation_email(to: str, link: str, expires_in_days: int) -> EmailMessage:
    days = "1 day" if expires_in_days == 1 else f"{expires_in_days} days"
    return EmailMessage(
        to=to,
        subject=f"You are invited to a workspace on {PRODUCT}",
        body=(
            "Hello,\n\n"
            f"You have been invited to share expenses in a workspace on {PRODUCT}. To see"
            f" who invited you and answer the invitation, open this link within {days}:\n\n"
            f"{link}\n\n"
            "Sign in, or create an account, with the address this email was sent to.\n\n"
            "If you were not expecting this, you can ignore this email.\n\n"
            f"{PRODUCT}\n"
        ),
    )
