"""What the Rules screen reads and changes: the conditions a rule can use, Kushagra's rules with
where each stands for every name it watches, and the events they fired, each with its inputs.
"""

import inspect
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any

from annotated_types import Ge, Gt, Le, Lt
from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select

from alphapulse.clock import IST
from alphapulse.http_body import problems
from alphapulse.instruments import listings
from alphapulse.models import AlertEvent, AlertRule, AlertRuleState, Instrument
from alphapulse.models.enums import (
    AlertTrigger,
    RuleCadence,
    RuleCondition,
    RulePhase,
    RuleScope,
    WatchlistBook,
)
from alphapulse.rules import store
from alphapulse.rules.conditions import CONDITION_TYPES, Condition
from alphapulse.rules.evidence import Evidence, Relation, Unit
from alphapulse.rules.store import Draft, InvalidRuleError, RuleNotFoundError
from alphapulse.screen_api import Exact
from alphapulse.system_api import Db, IstDatetime, Now

router = APIRouter(prefix="/api/rules", tags=["rules"])

CONDITION_LABELS: dict[RuleCondition, str] = {
    RuleCondition.PRICE_CROSS: "Close crosses a price",
    RuleCondition.NEAR_52W: "Close near the 52-week high or low",
    RuleCondition.DRAWDOWN: "Close down from its peak",
    RuleCondition.EMA_CROSS: "EMA cross",
    RuleCondition.RSI_REENTRY: "RSI back across a level",
    RuleCondition.MACD_CROSS: "MACD cross",
    RuleCondition.VOLUME_SPIKE: "Volume spike",
}
PARAMETER_UNITS: dict[str, Unit] = {
    "level": Unit.RUPEES,
    "within_percent": Unit.PERCENT,
    "threshold_percent": Unit.PERCENT,
    "multiple": Unit.MULTIPLE,
}
# Longer than a name may be, so a refusal can say how long it was.
NameText = Annotated[str, StringConstraints(max_length=4000)]
PriceText = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=30, pattern=r"^\d+(\.\d+)?$")
]


class ConditionParameterKind(StrEnum):
    INTEGER = "integer"
    DECIMAL = "decimal"
    CHOICE = "choice"


class ConditionParameterOut(BaseModel):
    name: str
    title: str
    kind: ConditionParameterKind
    unit: Unit | None = Field(description="How a decimal parameter reads. Null otherwise.")
    default: str | None = Field(description="The value used when none is sent.")
    minimum: str | None
    maximum: str | None
    exclusive_minimum: bool
    exclusive_maximum: bool
    choices: list[str]


class ConditionSpecOut(BaseModel):
    kind: RuleCondition
    label: str
    description: str
    parameters: list[ConditionParameterOut]


class RuleFigureOut(BaseModel):
    label: str
    value: Exact
    unit: Unit


class RuleReadingOut(BaseModel):
    label: str
    day: date
    value: Exact
    unit: Unit
    inputs: dict[str, Exact] = Field(description="Every quantity the maths used, by name.")


class RuleComparisonOut(BaseModel):
    left: RuleFigureOut
    relation: Relation
    right: RuleFigureOut


class RuleEvidenceOut(BaseModel):
    day: date = Field(description="The IST session the condition was read on.")
    close: Exact
    formula: str
    readings: list[RuleReadingOut]
    comparison: RuleComparisonOut


class RuleSubjectOut(BaseModel):
    isin: str
    symbol: str | None
    name: str
    phase: RulePhase
    starts_on: date = Field(description="The first session the rule may fire on for this name.")
    evaluated_through: date | None = Field(description="The latest session evaluated.")
    fired_on: date | None = Field(description="The session it last fired on.")
    suppressed: int = Field(description="Times the condition occurred inside the cooldown.")
    latest: RuleEvidenceOut | None = Field(
        description="The condition on the latest stored session."
    )
    latest_reason: str | None = Field(description="Why there is no latest reading.")


class RuleOut(BaseModel):
    id: int
    name: str
    condition: RuleCondition
    parameters: dict[str, Any] = Field(description="Every parameter, decimals as text.")
    scope: RuleScope
    isin: str | None
    symbol: str | None
    instrument_name: str | None
    book: WatchlistBook
    cadence: RuleCadence
    cooldown_sessions: int
    stop: Exact | None
    enabled: bool
    version: int
    version_from: IstDatetime = Field(description="When this version was saved.")
    created_at: IstDatetime
    subjects: list[RuleSubjectOut] = Field(
        description="Where the rule stood for each name after the last run. Empty when it is "
        "off or has not run since it was saved."
    )


class RulesOut(BaseModel):
    as_of: date = Field(description="Today in IST.")
    conditions: list[ConditionSpecOut]
    rules: list[RuleOut]


class RuleSnapshotOut(BaseModel):
    """The rule as it was when the event fired."""

    id: int
    version: int
    name: str
    condition: RuleCondition
    parameters: dict[str, Any]
    scope: RuleScope
    book: WatchlistBook
    cooldown_sessions: int
    stop: str | None


class RuleEventOut(BaseModel):
    id: int
    trigger: AlertTrigger
    traded_at: IstDatetime | None
    session: date = Field(description="The IST session it fired on.")
    recorded_at: IstDatetime
    isin: str
    symbol: str | None
    name: str
    rule: RuleSnapshotOut
    evidence: RuleEvidenceOut


class RuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: NameText
    condition: Condition
    scope: RuleScope
    isin: str | None = Field(default=None, description="The instrument, for an instrument scope.")
    book: WatchlistBook
    cadence: RuleCadence = RuleCadence.END_OF_DAY
    cooldown_sessions: int = Field(
        default=0, description="Sessions the rule stays silent after it fires, 0 to 250."
    )
    stop: PriceText | None = Field(
        default=None, description="Needed to switch on a short-term rule, on one instrument."
    )
    enabled: bool = False


def _bound(metadata: list[Any], *kinds: type) -> Any:
    for item in metadata:
        if isinstance(item, kinds):
            return item
    return None


def _text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, Decimal):
        return f"{value:f}"
    return str(value)


def _spec(model: type[BaseModel]) -> ConditionSpecOut:
    kind = RuleCondition(model.model_fields["kind"].default)
    found = []
    for name, info in model.model_fields.items():
        if name == "kind":
            continue
        annotation = info.annotation
        low = _bound(info.metadata, Ge, Gt)
        high = _bound(info.metadata, Le, Lt)
        if isinstance(annotation, type) and issubclass(annotation, StrEnum):
            parameter_kind, choices = ConditionParameterKind.CHOICE, [m.value for m in annotation]
        elif annotation is int:
            parameter_kind, choices = ConditionParameterKind.INTEGER, []
        else:
            parameter_kind, choices = ConditionParameterKind.DECIMAL, []
        found.append(
            ConditionParameterOut(
                name=name,
                title=info.title or name,
                kind=parameter_kind,
                unit=PARAMETER_UNITS.get(name),
                default=None if info.is_required() else _text(info.default),
                minimum=None
                if low is None
                else _text(getattr(low, "ge", getattr(low, "gt", None))),
                maximum=None
                if high is None
                else _text(getattr(high, "le", getattr(high, "lt", None))),
                exclusive_minimum=isinstance(low, Gt),
                exclusive_maximum=isinstance(high, Lt),
                choices=choices,
            )
        )
    return ConditionSpecOut(
        kind=kind,
        label=CONDITION_LABELS[kind],
        description=" ".join(inspect.cleandoc(model.__doc__ or "").split()),
        parameters=found,
    )


CONDITION_SPECS = [_spec(model) for model in CONDITION_TYPES]


def _evidence(stored: dict[str, Any]) -> RuleEvidenceOut:
    evidence = Evidence.model_validate(stored)
    return RuleEvidenceOut.model_validate(evidence.model_dump())


def event_out(event: AlertEvent, instrument: Instrument) -> RuleEventOut:
    return RuleEventOut(
        id=event.id,
        trigger=event.trigger,
        traded_at=event.traded_at,
        session=event.session,
        recorded_at=event.recorded_at,
        isin=instrument.isin,
        symbol=instrument.symbol,
        name=instrument.name,
        rule=RuleSnapshotOut.model_validate(event.rule, from_attributes=False),
        evidence=_evidence(event.evidence),
    )


def _rule_out(db: Db, rule: AlertRule, states: list[RuleSubjectOut]) -> RuleOut:
    instrument = None if rule.instrument_id is None else db.get_one(Instrument, rule.instrument_id)
    return RuleOut(
        id=rule.id,
        name=rule.name,
        condition=rule.condition,
        parameters=rule.parameters,
        scope=rule.scope,
        isin=None if instrument is None else instrument.isin,
        symbol=None if instrument is None else instrument.symbol,
        instrument_name=None if instrument is None else instrument.name,
        book=rule.book,
        cadence=rule.cadence,
        cooldown_sessions=rule.cooldown_sessions,
        stop=rule.stop,
        enabled=rule.enabled,
        version=rule.version,
        version_from=rule.version_from,
        created_at=rule.created_at,
        subjects=states,
    )


def _subjects(db: Db) -> dict[int, list[RuleSubjectOut]]:
    found: dict[int, list[RuleSubjectOut]] = {}
    rows = db.execute(
        select(AlertRuleState, Instrument)
        .join(Instrument, Instrument.id == AlertRuleState.instrument_id)
        .join(AlertRule, AlertRule.id == AlertRuleState.rule_id)
        .where(AlertRuleState.rule_version == AlertRule.version)
        .order_by(Instrument.symbol, Instrument.name)
    ).all()
    for state, instrument in rows:
        found.setdefault(state.rule_id, []).append(
            RuleSubjectOut(
                isin=instrument.isin,
                symbol=instrument.symbol,
                name=instrument.name,
                phase=state.phase,
                starts_on=state.starts_on,
                evaluated_through=state.evaluated_through,
                fired_on=state.fired_on,
                suppressed=state.suppressed,
                latest=None if state.latest is None else _evidence(state.latest),
                latest_reason=state.latest_reason,
            )
        )
    return found


def _draft(db: Db, body: RuleIn) -> Draft:
    instrument_id = None
    if body.isin is not None:
        instrument = listings.by_isin(db, body.isin.strip().upper())
        if instrument is None:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, f"No instrument has the ISIN {body.isin}."
            )
        instrument_id = instrument.id
    return Draft(
        name=body.name,
        condition=body.condition,
        scope=body.scope,
        instrument_id=instrument_id,
        book=body.book,
        cadence=body.cadence,
        cooldown_sessions=body.cooldown_sessions,
        stop=None if body.stop is None else Decimal(body.stop),
        enabled=body.enabled,
    )


@router.get("")
def get_rules(db: Db, now: Now) -> RulesOut:
    """Every rule not deleted, oldest first, with where it stood for each name it watches after
    the last run of the `rules` job, and the conditions a rule can use.
    """
    subjects = _subjects(db)
    return RulesOut(
        as_of=now.astimezone(IST).date(),
        conditions=CONDITION_SPECS,
        rules=[_rule_out(db, rule, subjects.get(rule.id, [])) for rule in store.rules(db)],
    )


@router.post("", responses=problems(404, 422))
def create_rule(body: RuleIn, db: Db, now: Now) -> RuleOut:
    """Store a rule, audited as `rule_create`. It is evaluated from the session of the day it is
    saved, after the evening's daily bars.
    """
    try:
        rule = store.create(db, _draft(db, body), now=now)
    except InvalidRuleError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    db.commit()
    return _rule_out(db, rule, [])


@router.put("/{rule_id}", responses=problems(404, 422))
def replace_rule(rule_id: int, body: RuleIn, db: Db, now: Now) -> RuleOut:
    """Store the rule as sent, audited as `rule_edit`. A change, switching it on or off
    included, starts it again from that day; the values already stored change nothing.
    """
    try:
        rule = store.replace(db, rule_id, _draft(db, body), now=now)
    except RuleNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    except InvalidRuleError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    db.commit()
    return _rule_out(db, rule, _subjects(db).get(rule.id, []))


@router.delete("/{rule_id}", responses=problems(404))
def delete_rule(rule_id: int, db: Db, now: Now) -> RuleOut:
    """Switch the rule off and remove it from the list, audited as `rule_delete`. The events it
    fired stay, each with the rule as it was.
    """
    try:
        rule = store.delete(db, rule_id, now=now)
    except RuleNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    db.commit()
    return _rule_out(db, rule, [])


@router.get("/events")
def get_events(
    db: Db,
    rule_id: Annotated[int | None, Query(description="Only this rule's events.")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[RuleEventOut]:
    """The latest events, newest session first, each with the rule as it was and every input."""
    query = (
        select(AlertEvent, Instrument)
        .join(Instrument, Instrument.id == AlertEvent.instrument_id)
        .order_by(AlertEvent.session.desc(), AlertEvent.id.desc())
        .limit(limit)
    )
    if rule_id is not None:
        query = query.where(AlertEvent.rule_id == rule_id)
    return [event_out(event, instrument) for event, instrument in db.execute(query).all()]
