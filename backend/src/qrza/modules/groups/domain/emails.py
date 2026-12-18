"""The text of the group invitation mail.

Plain text in the product's own words only. Nothing a user typed goes into it:
not the group's name and not the inviter's display name, which anyone can set to
something that reads as an address or an instruction (the invitee sees both on
the invitation's own page, after opening the link).
"""

from qrza.core.mail import EmailMessage

PRODUCT = "QRZA"


def group_invitation_email(to: str, link: str) -> EmailMessage:
    return EmailMessage(
        to=to,
        subject=f"You are invited to a group on {PRODUCT}",
        body=(
            "Hello,\n\n"
            f"You have been invited to share expenses in a group on {PRODUCT}. To see"
            " who invited you and answer the invitation, open this link within 7 days:\n\n"
            f"{link}\n\n"
            "You will see only that group, its participants and its expenses.\n\n"
            "If you were not expecting this, you can ignore this email.\n\n"
            f"{PRODUCT}\n"
        ),
    )
