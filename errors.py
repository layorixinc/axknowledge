"""WO-06: anticipated failures with stable codes and the next step an agent should take.

The subclasses stay ValueErrors so existing `except ValueError` callers keep working. Only text the
server itself wrote reaches clients; any other exception keeps the MCP SDK's generic message.
"""


class Overloaded(RuntimeError):
    """Too many distinct searches are still running, including abandoned ones."""


class Conflict(ValueError):
    pass


class NotFound(ValueError):
    pass


class Deleted(ValueError):
    pass


class AuthRequired(ValueError):
    """WO-21: a storage tool called without a storage token."""


class Forbidden(ValueError):
    """WO-21: the caller's storage token does not cover this path (secret paths need the admin token)."""


CODES = [
    (Conflict, "REVISION_CONFLICT", False,
     "Read the current record with knowledge_read, compare it with your change, and repeat only if "
     "it still applies, using the revision you just read. Never guess a revision."),
    (NotFound, "NOT_FOUND", False,
     "Check the space and id, or search again. Do not create a replacement record automatically."),
    (Deleted, "DELETED", False,
     "Inspect knowledge_history; use knowledge_restore only if restoring is intended."),
    (AuthRequired, "AUTH_REQUIRED", False,
     "Storage tools need a storage token from the administrator in the Authorization header of the MCP "
     "connection. Do not retry without one; knowledge tools work without it."),
    (Forbidden, "FORBIDDEN", False,
     "This token does not cover the path (secret/ needs the administrator token). Do not retry or "
     "look for another token; ask the user."),
    (Overloaded, "OVERLOADED", True, "Wait about one second and retry once; if it persists, stop and report."),
    (ValueError, "INVALID_ARGUMENT", False,
     "Fix the arguments as the message says; retrying the same arguments fails again."),
]


def describe(exc):
    """{code, message, retryable, next} for an anticipated failure, else None."""
    for cls, code, retryable, step in CODES:
        if isinstance(exc, cls):
            return dict(code=code, message=str(exc), retryable=retryable, next=step)
    return None
