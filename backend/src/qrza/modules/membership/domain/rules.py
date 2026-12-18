"""The workspace role matrix (API spec), as pure rules.

The Owner role only moves through an ownership transfer (service.transfers),
so no rule here grants it or takes it away.
"""

GRANTABLE = ("admin", "member", "viewer")
_ADMIN_MANAGES = ("member", "viewer")


def can_invite(actor: str, role: str) -> bool:
    """Owner invites any role but owner; Admin invites members and viewers."""
    if actor == "owner":
        return role in GRANTABLE
    return actor == "admin" and role in _ADMIN_MANAGES


def can_change_role(actor: str, target: str, new: str) -> bool:
    """Owner changes anyone but the Owner; Admin only between member and viewer."""
    if "owner" in (target, new):
        return False
    if actor == "owner":
        return new in GRANTABLE
    return actor == "admin" and target in _ADMIN_MANAGES and new in _ADMIN_MANAGES


def can_remove(actor: str, target: str) -> bool:
    """Owner removes anyone but themselves; Admin only members and viewers."""
    if target == "owner":
        return False
    return actor == "owner" or (actor == "admin" and target in _ADMIN_MANAGES)


def can_leave(role: str) -> bool:
    return role != "owner"
