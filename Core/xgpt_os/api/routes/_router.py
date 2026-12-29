"""The single API router every route module registers on.

Kept in its own module so domain submodules can import it without touching
``xgpt_os.api.routes.__init__`` (which imports them) — that would be a cycle.
One router, one prefix: ``/api/v1``. No route may create a second router.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api/v1")
