class InvalidEntryError(ValueError):
    """The entry itself is wrong, whatever the ledger holds."""


class LedgerRefusedError(ValueError):
    """What the ledger holds does not allow the change."""


class NotFoundError(LookupError):
    """No account, transaction, corporate action, instrument or scheme has that key."""
