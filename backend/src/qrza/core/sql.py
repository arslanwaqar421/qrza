"""Helpers for migrations written as plain SQL."""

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
