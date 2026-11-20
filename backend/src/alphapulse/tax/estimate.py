"""The tax on a set of gains, each already matched to a stored rule, at the profile's rates.

Gains are grouped by rule and netted within the rule, so a loss on one lot reduces a gain on
another taxed the same way. A rule's net loss is taxed at nothing and is not set off against
another rule's gain, nor are the profile's carried-forward losses used: set-off under sections
70 to 74 is for the return, and this estimate leaves it out, which can only overstate the tax.

Rate. A percent rule taxes at its own stored percent. A slab rule taxes at the profile's slab
percent. A rule with indexation needs the cost inflation index, which is not stored, so its
gains cannot be estimated.

Exemption. A rule with an exemption (section 112A) shares one yearly amount across every gain
taxed under such a rule in the financial year. What earlier sales that year already used comes
off first, then the rules here use what is left in the order their transfer dates begin, so in
FY 2024-25 the gains before 23 Jul 2024 use it before the gains after.

Surcharge is the profile's percent of the tax, and cess the profile's percent of the tax plus
surcharge. Every amount is rounded half to even to 4 places, the ledger's money scale, at
each step.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from alphapulse.holdings.valuation import money
from alphapulse.models.enums import TaxRateKind
from alphapulse.tax.profile import TaxProfile
from alphapulse.tax.rules import Rule

HUNDRED = Decimal(100)
ZERO = Decimal(0)


@dataclass(frozen=True)
class Taxed:
    """One gain and the rule it falls under, or why it cannot be estimated."""

    gain: Decimal
    rule: Rule | None
    cannot_estimate: str | None


@dataclass(frozen=True)
class Exemption:
    amount: Decimal
    # Used by earlier sales in the year, and by rules earlier in this estimate.
    used_before: Decimal
    available: Decimal
    used: Decimal


@dataclass(frozen=True)
class Bucket:
    rule: Rule
    count: int
    net_gain: Decimal
    exemption: Exemption | None
    taxable: Decimal
    rate_percent: Decimal
    # `rule` when the rule states the percent, `slab` when it is the profile's slab percent.
    rate_from: str
    tax: Decimal


@dataclass(frozen=True)
class Estimate:
    buckets: tuple[Bucket, ...]
    # Why some gains cannot be estimated, one line per distinct reason. While any remain,
    # the figures below cover only the other gains and `complete` is False.
    cannot_estimate: tuple[str, ...]
    tax: Decimal
    surcharge_percent: Decimal
    surcharge: Decimal
    cess_percent: Decimal
    cess: Decimal
    total: Decimal

    @property
    def complete(self) -> bool:
        return not self.cannot_estimate


def indexation_reason(rule: Rule) -> str:
    return (
        f"Rule {rule.code} taxes the gain after indexation, and the cost inflation index is "
        "not stored."
    )


def estimate(
    items: Sequence[Taxed],
    profile: TaxProfile,
    exemption_used_before: Decimal,
    exemption_unknown: str | None = None,
) -> Estimate:
    """The tax on `items`. `exemption_used_before` is what earlier sales in the same financial
    year already used of the yearly exemption; `exemption_unknown` says why that is not known,
    which leaves a gain that would use the exemption unestimated.
    """
    reasons: list[str] = []
    grouped: dict[str, list[Taxed]] = {}
    rules: dict[str, Rule] = {}
    for item in items:
        if item.cannot_estimate is not None or item.rule is None:
            reason = item.cannot_estimate or "No rule was chosen."
            if reason not in reasons:
                reasons.append(reason)
            continue
        stated = item.rule.rate_kind is TaxRateKind.SLAB or item.rule.rate_percent is not None
        if item.rule.indexation or not stated:
            reason = (
                indexation_reason(item.rule)
                if item.rule.indexation
                else f"Rule {item.rule.code} states no rate."
            )
            if reason not in reasons:
                reasons.append(reason)
            continue
        grouped.setdefault(item.rule.code, []).append(item)
        rules[item.rule.code] = item.rule

    order = sorted(
        rules.values(),
        key=lambda rule: (rule.exemption is None, rule.transfer_from or date.min, rule.code),
    )
    used_so_far = max(ZERO, exemption_used_before)
    buckets = []
    for rule in order:
        members = grouped[rule.code]
        net = sum((item.gain for item in members), ZERO)
        positive = max(ZERO, net)
        exemption = None
        taxable = positive
        if (
            rule.exemption is not None
            and positive > 0
            and exemption_unknown is not None
            and exemption_unknown not in reasons
        ):
            reasons.append(exemption_unknown)
        if rule.exemption is not None:
            available = max(ZERO, rule.exemption - used_so_far)
            used = min(available, positive)
            exemption = Exemption(rule.exemption, used_so_far, available, used)
            used_so_far += used
            taxable = positive - used
        if rule.rate_kind is TaxRateKind.PERCENT and rule.rate_percent is not None:
            rate, rate_from = rule.rate_percent, "rule"
        else:
            rate, rate_from = profile.slab_percent, "slab"
        buckets.append(
            Bucket(
                rule=rule,
                count=len(members),
                net_gain=net,
                exemption=exemption,
                taxable=taxable,
                rate_percent=rate,
                rate_from=rate_from,
                tax=money(taxable * rate / HUNDRED),
            )
        )

    tax = money(sum((bucket.tax for bucket in buckets), ZERO))
    surcharge = money(tax * profile.surcharge_percent / HUNDRED)
    cess = money((tax + surcharge) * profile.cess_percent / HUNDRED)
    return Estimate(
        buckets=tuple(buckets),
        cannot_estimate=tuple(reasons),
        tax=tax,
        surcharge_percent=profile.surcharge_percent,
        surcharge=surcharge,
        cess_percent=profile.cess_percent,
        cess=cess,
        total=money(tax + surcharge + cess),
    )
