"""The text of the group invitation mail.

Plain text in the product's own words, plus the inviter's display name in the
body only, cleaned first: NFKC-folded, control and format characters made spaces,
every word that looks like a link (it holds ``://`` or ``www.``) dropped, so a
name cannot carry a clickable address into the mail, runs of space collapsed and
cut to a short length. Nothing a user typed goes
into a header, and the group's name stays out of the mail (the invitee sees it
on the invitation's own page).
"""

import unicodedata

from qrza.core.mail import EmailMessage

PRODUCT = "QRZA"
NAME_MAX = 60
_LINK_MARKS = ("://", "www.")


def clean_name(value: str) -> str:
    """A display name safe to quote on one line of a plain-text mail."""
    folded = unicodedata.normalize("NFKC", value)
    kept = "".join(" " if unicodedata.category(ch).startswith("C") else ch for ch in folded)
    words = [w for w in kept.split() if not any(mark in w.lower() for mark in _LINK_MARKS)]
    name = " ".join(words)
    if len(name) > NAME_MAX:
        name = name[: NAME_MAX - 3].rstrip() + "..."
    return name or "Someone"


def group_invitation_email(to: str, link: str, inviter_name: str) -> EmailMessage:
    return EmailMessage(
        to=to,
        subject=f"You are invited to a group on {PRODUCT}",
        body=(
            "Hello,\n\n"
            f'"{clean_name(inviter_name)}" invited you to share expenses in one of their'
            f" groups on {PRODUCT}. To see the invitation and answer it, open this link"
            " within 7 days:\n\n"
            f"{link}\n\n"
            "You will see only that group, its participants and its expenses.\n\n"
            "If you were not expecting this, you can ignore this email.\n\n"
            f"{PRODUCT}\n"
        ),
    )
