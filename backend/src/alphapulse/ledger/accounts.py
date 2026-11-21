"""Demat accounts and mutual fund folios, created and renamed by hand.

A demat account is its broker and a label Kushagra chooses, such as `Main`. A folio is its AMC
and folio number. Neither holds a secret: no password, PIN, TOTP or demat login is ever stored,
and the label is not meant to be the demat's client ID.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.ledger.audit import audit
from alphapulse.ledger.errors import InvalidEntryError, LedgerRefusedError, NotFoundError
from alphapulse.models import Account
from alphapulse.models.enums import AccountKind

NAME_LENGTH = 100
_FIELDS = {
    AccountKind.DEMAT: ("broker", "label"),
    AccountKind.FOLIO: ("AMC", "folio number"),
}


def _text(value: str, name: str) -> str:
    text = " ".join(value.split())
    if not text:
        raise InvalidEntryError(f"Give the {name}.")
    if len(text) > NAME_LENGTH:
        raise InvalidEntryError(f"The {name} is {len(text)} characters. Keep it to {NAME_LENGTH}.")
    return text


def _state(row: Account) -> dict[str, Any]:
    return {"kind": row.kind.value, "institution": row.institution, "number": row.number}


def _unique(session: Session, kind: AccountKind, institution: str, number: str, id_: int) -> None:
    clash = session.scalar(
        select(Account.id).where(
            Account.kind == kind,
            Account.institution == institution,
            Account.number == number,
            Account.id != id_,
        )
    )
    if clash is not None:
        first, second = _FIELDS[kind]
        raise LedgerRefusedError(
            f"Account {clash} already has the {first} {institution} and the {second} {number}."
        )


def create_account(
    session: Session,
    kind: AccountKind,
    institution: str,
    number: str,
    *,
    now: datetime,
    actor: str = "user",
) -> Account:
    first, second = _FIELDS[kind]
    institution, number = _text(institution, first), _text(number, second)
    _unique(session, kind, institution, number, 0)
    row = Account(kind=kind, institution=institution, number=number)
    session.add(row)
    session.flush()
    audit(
        session,
        action="account_create",
        entity_type="account",
        entity_id=row.id,
        before=None,
        after=_state(row),
        now=now,
        actor=actor,
    )
    return row


def get_account(session: Session, account_id: int) -> Account:
    row = session.get(Account, account_id)
    if row is None:
        raise NotFoundError(f"No account has the id {account_id}.")
    return row


def rename_account(
    session: Session,
    account_id: int,
    *,
    institution: str | None,
    number: str | None,
    now: datetime,
) -> Account:
    """Change the broker or label of a demat, or the AMC or number of a folio. The kind stays.
    The same values again write nothing.
    """
    row = get_account(session, account_id)
    first, second = _FIELDS[row.kind]
    new_institution = row.institution if institution is None else _text(institution, first)
    new_number = row.number if number is None else _text(number, second)
    if (new_institution, new_number) == (row.institution, row.number):
        return row
    _unique(session, row.kind, new_institution, new_number, row.id)
    before = _state(row)
    row.institution, row.number = new_institution, new_number
    session.flush()
    audit(
        session,
        action="account_rename",
        entity_type="account",
        entity_id=row.id,
        before=before,
        after=_state(row),
        now=now,
    )
    return row
