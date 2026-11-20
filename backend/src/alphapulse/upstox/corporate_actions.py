"""Upstox's corporate actions for one company, parsed into the actions AlphaPulse keeps.

`data` is a list, newest first, of `{name, expiry_date, amount, ratio, event_details}`, and only
actions with an ex-date in the last 12 months are listed (measured on all 500 members on
20 Nov 2026). `expiry_date` is the ex-date as `05 Dec 2025`. `amount` is a dividend's rupees per
share and `0.0` for any other kind. `ratio` is null for a dividend and `a:b` otherwise: a bonus
gives `a` new shares for every `b` held, a rights issue offers `a` for every `b`, and a split
states the new face value to the old, so `2:10` turns each share of Rs. 10 into five of Rs. 2.
`event_details` is a list of `{name, value}` texts, such as the announcement and record dates,
a dividend's type and a line of details; a value can be null (1 dividend's details of 705
actions on 20 Nov 2026), which reads as not sent.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from alphapulse.models.enums import ListedAction
from alphapulse.upstox.statements import PER_SHARE_PLACES, number

KINDS: Mapping[str, ListedAction] = {
    "Dividend": ListedAction.DIVIDEND,
    "Bonus": ListedAction.BONUS,
    "Split": ListedAction.SPLIT,
    "Rights Issue": ListedAction.RIGHTS,
}
DIVIDEND_TYPE_LENGTH = 40
_RATIO = re.compile(r"([1-9]\d*):([1-9]\d*)")


@dataclass(frozen=True)
class ActionKey:
    kind: ListedAction
    ex_date: date
    announced_on: date
    # A dividend's type as sent, such as `Final`; empty for any other kind.
    dividend_type: str


@dataclass(frozen=True)
class ActionTerms:
    record_date: date
    ratio_from: int | None
    ratio_to: int | None
    rupees: Decimal | None
    details: str


@dataclass(frozen=True, eq=False)
class ListedActions:
    path: str
    body: bytes
    actions: Mapping[ActionKey, ActionTerms]
    skipped: frozenset[str]


def _day(value: object, what: str) -> date:
    if not isinstance(value, str):
        raise ValueError(f"{what} {value!r} is not a date such as '05 Dec 2025'")
    try:
        return datetime.strptime(value, "%d %b %Y").date()  # noqa: DTZ007
    except ValueError:
        raise ValueError(f"{what} {value!r} is not a date such as '05 Dec 2025'") from None


def _ratio(kind: ListedAction, sent: object, details: Mapping[str, str]) -> tuple[int, int]:
    """`(ratio_from, ratio_to)`: for every `ratio_from` shares held, `ratio_to` are added (a
    bonus), offered (rights) or left in their place (a split).
    """
    match = _RATIO.fullmatch(sent) if isinstance(sent, str) else None
    if match is None:
        raise ValueError(f"{kind} ratio {sent!r} is not whole numbers such as '1:1'")
    first, second = int(match[1]), int(match[2])
    if kind is not ListedAction.SPLIT:
        return second, first
    old, new = details.get("Old face value"), details.get("New face value")
    try:
        matches = Decimal(str(new)) * second == Decimal(str(old)) * first
    except ArithmeticError:
        matches = False
    if not matches:
        raise ValueError(f"split ratio {sent} does not match face values {old} to {new}")
    return first, second


def _action(entry: object) -> tuple[str, tuple[ActionKey, ActionTerms] | None]:
    if not isinstance(entry, dict) or not isinstance(entry.get("event_details"), list):
        raise ValueError(f"{entry!r} is not an action with event details")
    name = str(entry.get("name"))
    kind = KINDS.get(name)
    if kind is None:
        return name, None
    details: dict[str, str] = {}
    for detail in entry["event_details"]:
        value = detail.get("value") if isinstance(detail, dict) else None
        if not isinstance(detail, dict) or not isinstance(value, str | None):
            raise ValueError(f"{name} has a detail {detail!r}")
        if value is not None:
            details[str(detail.get("name"))] = value
    dividend = kind is ListedAction.DIVIDEND
    dividend_type = details.get("Dividend type", "").strip() if dividend else ""
    if len(dividend_type) > DIVIDEND_TYPE_LENGTH:
        raise ValueError(f"dividend type {dividend_type!r} is too long")
    ratio_from, ratio_to = (None, None) if dividend else _ratio(kind, entry.get("ratio"), details)
    key = ActionKey(
        kind,
        _day(entry.get("expiry_date"), f"{name} ex-date"),
        _day(details.get("Announcement date"), f"{name} announcement date"),
        dividend_type,
    )
    terms = ActionTerms(
        _day(details.get("Record date"), f"{name} record date"),
        ratio_from,
        ratio_to,
        number(entry.get("amount"), PER_SHARE_PLACES) if dividend else None,
        details.get("Details", "").strip(),
    )
    return name, (key, terms)


def parse_actions(data: object, path: str, body: bytes) -> ListedActions:
    if not isinstance(data, list):
        raise ValueError(f"{data!r} is not a list of actions")
    actions: dict[ActionKey, ActionTerms] = {}
    skipped: set[str] = set()
    for entry in data:
        name, parsed = _action(entry)
        if parsed is None:
            skipped.add(name)
            continue
        key, terms = parsed
        if actions.setdefault(key, terms) != terms:
            raise ValueError(f"{name} on {key.ex_date:%d %b %Y} is sent twice")
    return ListedActions(path, body, actions, frozenset(skipped))
