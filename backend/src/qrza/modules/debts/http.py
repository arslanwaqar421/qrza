"""HTTP entry point of the debts module, for mounting in the app.

Kept apart from public.py: the groups module imports debts.public, and the
debts routes import groups.public, so exporting the router there would make
an import cycle.
"""

from qrza.modules.debts.api.routes import router

__all__ = ["router"]
