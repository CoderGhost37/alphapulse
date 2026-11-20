"""Each sector's metric set, a YAML file in `sets/` named by sector code, and `default.yaml` for
every sector without its own.

An entry is a Tier A metric from `metrics.METRICS`, or a Tier B KPI (`tier: B`) that needs
document extraction and has no calculator yet. Every file is checked when it is loaded: a Tier
A id must be known, apply to the sectors the file serves, and ask for at least the years its
formula reads, and a weight is from 0 to 10.
"""

import functools
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from importlib import resources
from importlib.resources.abc import Traversable

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from alphapulse.companies.metrics import METRICS, Applies, Metric
from alphapulse.universe.sectors import FINANCIAL_SERVICES, SECTORS

DEFAULT = "default"
SUFFIX = ".yaml"
NOT_AVAILABLE = "not available yet: needs document extraction"
_FINANCIAL = frozenset(s.code for s in SECTORS if s.nse_industry == FINANCIAL_SERVICES)


class MetricTier(StrEnum):
    A = "A"
    B = "B"


class InvalidMetricSetError(ValueError):
    """A metric set file breaks a rule; the message names the file and the rule."""


@dataclass(frozen=True)
class SetEntry:
    id: str
    tier: MetricTier
    label: str
    weight: Decimal
    min_years: int
    source: str
    # The calculator, or None for a Tier B KPI.
    metric: Metric | None


@dataclass(frozen=True)
class MetricSet:
    file: str
    entries: tuple[SetEntry, ...]


class _EntryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    tier: MetricTier = MetricTier.A
    label: str | None = Field(default=None, min_length=1)
    weight: Decimal = Field(ge=0, le=10)
    min_years: int = Field(ge=0)
    source: str = Field(min_length=1)


class _SetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metrics: list[_EntryIn] = Field(min_length=1)


def is_financial(sector_code: str) -> bool:
    return sector_code in _FINANCIAL


def _entry(raw: _EntryIn) -> SetEntry:
    if raw.tier == MetricTier.B:
        if raw.id in METRICS:
            raise ValueError(f"{raw.id} is a Tier A metric, not a Tier B KPI")
        if raw.label is None:
            raise ValueError(f"Tier B KPI {raw.id} needs a label")
        return SetEntry(raw.id, raw.tier, raw.label, raw.weight, raw.min_years, raw.source, None)
    metric = METRICS.get(raw.id)
    if metric is None:
        raise ValueError(f"unknown metric {raw.id}")
    if raw.label is not None:
        raise ValueError(f"{raw.id} takes its label from the metric")
    if raw.min_years < metric.min_years:
        raise ValueError(f"{raw.id} reads {metric.min_years} years, not {raw.min_years}")
    return SetEntry(raw.id, raw.tier, metric.label, raw.weight, raw.min_years, raw.source, metric)


def parse_set(file: str, text: str) -> MetricSet:
    try:
        raw = _SetIn.model_validate(yaml.safe_load(text))
        entries = tuple(_entry(entry) for entry in raw.metrics)
    except (yaml.YAMLError, ValidationError, ValueError) as error:
        raise InvalidMetricSetError(f"{file}: {error}") from None
    ids = [entry.id for entry in entries]
    if len(set(ids)) != len(ids):
        raise InvalidMetricSetError(f"{file}: an id is listed twice")
    return MetricSet(file, entries)


def _check_applies(sector_code: str, metric_set: MetricSet) -> None:
    wrong = Applies.NON_FINANCIALS if is_financial(sector_code) else Applies.FINANCIALS
    for entry in metric_set.entries:
        if entry.metric is not None and entry.metric.applies == wrong:
            kind = "financial" if is_financial(sector_code) else "non-financial"
            raise InvalidMetricSetError(
                f"{metric_set.file}: {entry.id} does not apply to {sector_code}, a {kind} sector"
            )


def load_sets(directory: Traversable) -> dict[str, MetricSet]:
    """Every sector's set, by sector code, from the files in `directory`."""
    codes = {sector.code for sector in SECTORS}
    found = {}
    for file in sorted(directory.iterdir(), key=lambda file: file.name):
        if not file.name.endswith(SUFFIX):
            continue
        stem = file.name.removesuffix(SUFFIX)
        if stem != DEFAULT and stem not in codes:
            raise InvalidMetricSetError(f"{file.name}: no sector has the code {stem}")
        found[stem] = parse_set(file.name, file.read_text(encoding="utf-8"))
    sets = {}
    for code in sorted(codes):
        metric_set = found.get(code, found.get(DEFAULT))
        if metric_set is None:
            raise InvalidMetricSetError(f"no set for {code} and no {DEFAULT}{SUFFIX}")
        _check_applies(code, metric_set)
        sets[code] = metric_set
    return sets


@functools.cache
def shipped() -> dict[str, MetricSet]:
    return load_sets(resources.files("alphapulse.companies") / "sets")
