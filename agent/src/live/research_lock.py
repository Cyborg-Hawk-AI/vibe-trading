"""Broker mutations are disabled on the Phase 1B research branch."""

BROKER_WRITES_DISABLED = "Broker order routing is disabled during research. Phase 9 approval is required."


def broker_write_blocked() -> bool:
    """The research build has no operator-controlled override."""
    return True
