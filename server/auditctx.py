"""Per-request audit context.

The HTTP middleware fills these context variables once per request; synchronous
FastAPI endpoints run in a copied context, so trading state can enrich audit
events with the real request id, client IP and authenticated actor without
threading those values through every function signature.
"""

from __future__ import annotations

from contextvars import ContextVar

REQUEST_ID: ContextVar[str | None] = ContextVar("audit_request_id", default=None)
CLIENT_IP: ContextVar[str | None] = ContextVar("audit_client_ip", default=None)
ACTOR: ContextVar[str | None] = ContextVar("audit_actor", default=None)
REQUEST_PATH: ContextVar[str | None] = ContextVar("audit_request_path", default=None)
