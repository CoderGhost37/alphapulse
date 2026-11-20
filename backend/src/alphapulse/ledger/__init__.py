"""Kushagra's own entries in the ledger: accounts, transactions and corporate actions by hand.

Every write runs in the caller's transaction, is audited with before and after, and rebuilds
the lots of each holding it touches through `lots.store` before the caller commits. A write
that would leave a holding's ledger not adding up, such as a sell beyond what its lots hold,
is refused with the reason in words, and the caller rolls back.
"""
