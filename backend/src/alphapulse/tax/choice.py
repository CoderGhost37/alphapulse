"""Which tax rule a sale falls under, from the asset class and the two dates alone."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from alphapulse.lots.periods import first_long_term_date, is_long_term
from alphapulse.models.enums import TaxAssetClass, TaxRuleStatus, TaxTerm
from alphapulse.tax.rules import Rule


class NoRuleError(ValueError):
    """No rule can be used for the sale. The message says why."""


@dataclass(frozen=True)
class Choice:
    rule: Rule
    term: TaxTerm
    # The first transfer date that would be long-term, or None when the gain never is.
    long_term_from: date | None
    # The yearly re-check has fallen due. The rule still applies; the UI says it is due.
    recheck_due: bool


def choose_rule(
    rules: Sequence[Rule], asset_class: TaxAssetClass, acquired_on: date, transferred_on: date
) -> Choice:
    """The rule that taxes a transfer on `transferred_on` of an asset acquired on `acquired_on`.

    Refuses when no rule covers the dates, when a covering rule needs review, or when the
    covering rules disagree on the holding period.
    """
    if transferred_on < acquired_on:
        raise NoRuleError(f"transferred on {transferred_on} before acquisition on {acquired_on}")
    covering = sorted(
        (
            rule
            for rule in rules
            if rule.asset_class is asset_class and rule.covers(acquired_on, transferred_on)
        ),
        key=lambda rule: rule.code,
    )
    if not covering:
        raise NoRuleError(
            f"no tax rule covers a {asset_class.value} acquired on {acquired_on} and transferred "
            f"on {transferred_on}"
        )
    for rule in covering:
        if rule.status is TaxRuleStatus.NEEDS_REVIEW:
            raise NoRuleError(f"rule {rule.code} needs review: {rule.review_reason}")
    periods = {rule.long_term_after_months for rule in covering}
    if len(periods) > 1:
        raise NoRuleError(
            f"rules {', '.join(rule.code for rule in covering)} disagree on the holding period"
        )
    months = periods.pop()
    long = months is not None and is_long_term(acquired_on, transferred_on, months)
    term = TaxTerm.LONG if long else TaxTerm.SHORT
    chosen = [rule for rule in covering if rule.term is term]
    if len(chosen) != 1:
        found = ", ".join(rule.code for rule in chosen) or "none"
        raise NoRuleError(f"expected one {term.value}-term rule for these dates, found {found}")
    rule = chosen[0]
    return Choice(
        rule=rule,
        term=term,
        long_term_from=None if months is None else first_long_term_date(acquired_on, months),
        recheck_due=rule.recheck_due_since is not None,
    )
