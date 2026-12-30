"""Helpers for plain SQL: splitting migrations, naming people and searching text."""

import re

_DOLLAR_QUOTE = re.compile(r"\$\$")


def split_statements(script: str) -> list[str]:
    """Split a SQL script on semicolons that end a line, outside ``$$`` bodies.

    asyncpg prepares every statement, so a migration cannot send several at once.
    """
    statements: list[str] = []
    current: list[str] = []
    in_body = False
    for line in script.splitlines():
        if line.lstrip().startswith("--") and not in_body:
            continue
        current.append(line)
        if len(_DOLLAR_QUOTE.findall(line)) % 2 == 1:
            in_body = not in_body
        if not in_body and line.rstrip().endswith(";"):
            statement = "\n".join(current).strip()
            if statement != ";":
                statements.append(statement)
            current = []
    leftover = "\n".join(current).strip()
    if leftover:
        statements.append(leftover)
    return statements


def display_name_sql(user: str, user_id: str, group_id: str) -> str:
    """SQL for a person's display name: from ``user`` (a LEFT JOIN of users, which
    shows co-members), else from the group's own profiles, so that guests of a group
    and its members are named to each other. The arguments are fixed column names,
    never input."""
    return (
        f"coalesce({user}.display_name, (SELECT gp.display_name"  # noqa: S608
        f" FROM app.group_profiles({group_id}) gp WHERE gp.user_id = {user_id}))"
    )


def contains_pattern(search: str) -> str:
    """A LIKE pattern for ``search`` anywhere in the text, its wildcards taken
    literally. Use it with ``ESCAPE '\\'``."""
    escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"
