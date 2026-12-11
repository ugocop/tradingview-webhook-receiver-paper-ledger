"""Constant-time shared-secret check. The received secret is never stored."""

from __future__ import annotations

import hmac


def secret_matches(provided: object, configured: str) -> bool:
    """Return True when `provided` is a string equal to the configured secret.

    Comparison uses hmac.compare_digest on UTF-8 bytes. Missing values and
    non-strings fail without being compared as secrets.
    """
    if not isinstance(provided, str):
        return False
    return hmac.compare_digest(
        provided.encode("utf-8"),
        configured.encode("utf-8"),
    )
