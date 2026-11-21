"""Capital losses set off against a financial year's capital gains, the tax on what remains,
and what is carried forward. Pure: the caller gathers the year's gains and losses.

Rules. `SET_OFF_RULES` holds what the Income-tax Act, 2025 and CBDT's return instructions say,
each with its passages, like a stored tax rule. A short-term loss is set off against a gain on
any other capital asset, a long-term loss only against a long-term gain (section 108(2)), and a
capital loss never against another head (109(2)). What cannot be set off is carried forward
eight tax years and used the same way (111); a loss brought from before 1 Apr 2026 is used in
the 1961 Act's manner (536(2)(n)), which CBDT's instructions state in the same terms. The 112A
exemption (section 198) is on the long-term equity gains in total income, so after set-off.

Order. CBDT's Schedule CG nets each rate's gains and losses into one figure, and only a net loss
is set off against another rate's gains (Table E). So each charge's losses are netted against
its own gains first. Among the charges a net loss may reach, neither the Act nor CBDT names an
order, and the instructions leave the choice to the assessee. So each net loss goes where it
saves the most tax, under three conditions taken in turn: this year's net losses are set off
as far as the gains allow; then the losses carried in, as far as what remains allows; and only
then the tax, the least. Where the tax comes out the same, a long-term loss is used before a
short-term one, since the short-term loss carried forward can absorb more kinds of gain.

Rounding. Gains and losses are exact; each charge's tax, the surcharge and the cess are rounded
half to even to 4 places, as `estimate` does.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from enum import StrEnum

from alphapulse.holdings.valuation import money
from alphapulse.models.enums import TaxRuleStatus, TaxTerm
from alphapulse.tax import sources as s
from alphapulse.tax.profile import TaxProfile
from alphapulse.tax.sources import Source

ZERO = Decimal(0)
HUNDRED = Decimal(100)
READ_ON = date(2026, 11, 21)


@dataclass(frozen=True)
class SetOffRule:
    code: str
    says: str
    section: str
    sources: tuple[Source, ...]
    status: TaxRuleStatus
    verified_on: date | None
    note: str | None = None


THIS_YEAR_SHORT = "set_off.short_term"
THIS_YEAR_LONG = "set_off.long_term"
ORDER = "set_off.order"
OTHER_HEADS = "set_off.other_heads"
CARRY_FORWARD = "carry_forward"
CARRIED_IN = "carry_forward.before_2026"
RETURN_FILED = "carry_forward.return_filed"
EXEMPTION = "exemption.after_set_off"

SET_OFF_RULES: tuple[SetOffRule, ...] = (
    SetOffRule(
        THIS_YEAR_SHORT,
        "A short-term capital loss is set off against the year's gain on any other capital "
        "asset, short-term or long-term.",
        "108(2)(a) of the Income-tax Act, 2025",
        (s.ACT_2025_108, s.ITR2_ANY_CATEGORY, s.ITR2_ENTIRE_LOSS),
        TaxRuleStatus.VERIFIED,
        READ_ON,
    ),
    SetOffRule(
        THIS_YEAR_LONG,
        "A long-term capital loss is set off only against the year's long-term gains.",
        "108(2)(b) of the Income-tax Act, 2025",
        (s.ACT_2025_108, s.ITR2_ANY_CATEGORY, s.ITR2_ENTIRE_LOSS),
        TaxRuleStatus.VERIFIED,
        READ_ON,
    ),
    SetOffRule(
        ORDER,
        "Gains and losses taxed alike are netted first, one figure per rate, as Schedule CG's "
        "Table E does. Only a net loss is set off against gains taxed another way: the year's "
        "net losses first and the losses carried in after, each as far as the gains allow. "
        "Among the gains a net loss may reach the Act and CBDT name no order, so it goes where "
        "it saves the most tax; at equal tax a long-term loss is used first.",
        "108 and 111 of the Income-tax Act, 2025; CBDT's ITR-2 instructions, Schedule CG Table E",
        (
            s.ITR2_TABLE_E,
            s.ITR2_ANY_CATEGORY,
            s.ITR2_112A_NET,
            s.ITR2_BASKETS_2026,
            s.ITR2_ORDER,
            s.ITR2_BROUGHT_FORWARD,
            s.ITR2_ENTIRE_LOSS,
        ),
        TaxRuleStatus.VERIFIED,
        READ_ON,
        note=(
            "Two parts are readings, not passages. Choosing, among the gains a net loss may "
            "reach, the one that saves the most tax reads the choice the instructions leave to "
            "the assessee. And 112A gains are netted apart from other 12.5% gains, as Schedule "
            "112A's net total is, though AY 2026-27's Table E has one 12.5% long-term basket; "
            "the AY 2026-27 instructions for Table E were not read."
        ),
    ),
    SetOffRule(
        OTHER_HEADS,
        "A capital loss is never set off against income under another head, such as salary.",
        "109(2) of the Income-tax Act, 2025",
        (s.ACT_2025_109,),
        TaxRuleStatus.VERIFIED,
        READ_ON,
    ),
    SetOffRule(
        CARRY_FORWARD,
        "What cannot be set off this year is carried forward for up to eight tax years: a "
        "short-term loss against any capital gain, a long-term loss only against long-term "
        "gains.",
        "111 of the Income-tax Act, 2025",
        (s.ACT_2025_111,),
        TaxRuleStatus.VERIFIED,
        READ_ON,
    ),
    SetOffRule(
        CARRIED_IN,
        "A capital loss brought forward from before 1 Apr 2026 is set off in the 1961 Act's "
        "manner, up to eight years after the year it arose: a short-term loss against any "
        "capital gain, a long-term loss only against long-term gains, after this year's losses.",
        "536(2)(n) of the Income-tax Act, 2025; 74 of the Income-tax Act, 1961",
        (s.ACT_2025_536, s.ITR2_BROUGHT_FORWARD, s.ITR2_ORDER),
        TaxRuleStatus.VERIFIED,
        READ_ON,
        note=(
            "Section 74's text in force could not be read (the Income Tax Department's site "
            "answered 403, and India Code holds the Act only as enacted in 1961); CBDT's ITR-2 "
            "instructions for AY 2021-22 state its manner."
        ),
    ),
    SetOffRule(
        RETURN_FILED,
        "Only a loss determined in a return filed by the due date is carried forward. The "
        "profile's carried losses are taken as such, and as still within their eight years.",
        "121 of the Income-tax Act, 2025",
        (s.ACT_2025_121, s.ACT_2025_111),
        TaxRuleStatus.VERIFIED,
        READ_ON,
        note=(
            "For a loss brought from before 1 Apr 2026 the condition is section 80 of the "
            "Income-tax Act, 1961, which 536(2)(n) keeps; its text was not read."
        ),
    ),
    SetOffRule(
        EXEMPTION,
        "The ₹1.25 lakh exemption is on the long-term equity gains in total income, so it "
        "applies to their net figure after losses are set off.",
        "198 of the Income-tax Act, 2025",
        (s.ACT_2025_198, s.ITR2_112A_NET, s.ITR2_SCHEDULE_SI),
        TaxRuleStatus.VERIFIED,
        READ_ON,
    ),
)


class Loss(StrEnum):
    """A pool of capital losses: this year's or carried in, short-term or long-term."""

    SHORT_THIS_YEAR = "short_this_year"
    LONG_THIS_YEAR = "long_this_year"
    SHORT_CARRIED = "short_carried"
    LONG_CARRIED = "long_carried"

    @property
    def term(self) -> TaxTerm:
        return TaxTerm.SHORT if self in (Loss.SHORT_THIS_YEAR, Loss.SHORT_CARRIED) else TaxTerm.LONG

    @property
    def this_year(self) -> bool:
        return self in (Loss.SHORT_THIS_YEAR, Loss.LONG_THIS_YEAR)

    @property
    def rule(self) -> str:
        if not self.this_year:
            return CARRIED_IN
        return THIS_YEAR_SHORT if self.term is TaxTerm.SHORT else THIS_YEAR_LONG


@dataclass(frozen=True)
class Charge:
    """How a gain is taxed: its term, rate and the yearly exemption it shares, if any. Two
    charges that tax alike are one basket, whatever section names them.
    """

    term: TaxTerm
    rate_percent: Decimal
    # `rule` when a rule states the percent, `slab` when it is the profile's slab.
    rate_from: str
    exemption: Decimal | None
    section: str = field(compare=False)


@dataclass(frozen=True)
class YearItem:
    """One signed gain of the year: a part of a lot sold, or a figure from the profile."""

    source: str
    what: str
    gain: Decimal
    charge: Charge | None
    cannot_estimate: str | None


@dataclass(frozen=True)
class Step:
    loss: Loss
    charge: Charge
    amount: Decimal

    @property
    def rule(self) -> str:
        return self.loss.rule


@dataclass(frozen=True)
class LossLine:
    loss: Loss
    amount: Decimal
    set_off: Decimal

    @property
    def carried_forward(self) -> Decimal:
        return self.amount - self.set_off


@dataclass(frozen=True)
class ChargeLine:
    charge: Charge
    gains: Decimal
    # The charge's own losses netted against its gains, before any set-off.
    netted: Decimal
    set_off: Decimal
    exemption_used: Decimal
    tax: Decimal

    @property
    def remaining(self) -> Decimal:
        return self.gains - self.netted - self.set_off

    @property
    def taxable(self) -> Decimal:
        return self.remaining - self.exemption_used


@dataclass(frozen=True)
class YearTax:
    losses: tuple[LossLine, ...]
    steps: tuple[Step, ...]
    charges: tuple[ChargeLine, ...]
    # While any remain, the figures cover only the other items.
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

    def carried_forward(self, term: TaxTerm) -> Decimal:
        return money(
            sum((line.carried_forward for line in self.losses if line.loss.term is term), ZERO)
        )


def year_tax(
    items: Sequence[YearItem],
    profile: TaxProfile,
    *,
    short_carried: Decimal = ZERO,
    long_carried: Decimal = ZERO,
) -> YearTax:
    """The year's tax on capital gains after setting off its losses and those carried in."""
    reasons: list[str] = []
    gains: dict[Charge, Decimal] = {}
    losses: dict[Charge, Decimal] = {}
    sections: dict[Charge, list[str]] = {}
    for item in items:
        if item.charge is None:
            reason = item.cannot_estimate or f"{item.what} has no rate."
            if reason not in reasons:
                reasons.append(reason)
            continue
        if item.gain > 0:
            gains[item.charge] = gains.get(item.charge, ZERO) + item.gain
        elif item.gain < 0:
            losses[item.charge] = losses.get(item.charge, ZERO) - item.gain
        named = sections.setdefault(item.charge, [])
        if item.charge.section not in named:
            named.append(item.charge.section)
    shown = {charge: replace(charge, section="; ".join(sections[charge])) for charge in sections}

    netted = {charge: min(gains.get(charge, ZERO), lost) for charge, lost in losses.items()}
    pools = {loss: ZERO for loss in Loss}
    pools[Loss.SHORT_CARRIED] = short_carried
    pools[Loss.LONG_CARRIED] = long_carried
    for charge, lost in losses.items():
        short = charge.term is TaxTerm.SHORT
        pools[Loss.SHORT_THIS_YEAR if short else Loss.LONG_THIS_YEAR] += lost - netted[charge]
    net = {charge: gain - netted.get(charge, ZERO) for charge, gain in gains.items()}

    charges = sorted(gains, key=_charge_order)
    slices = _slices(charges, net)
    flows = _allocate(pools, slices)

    set_off = {charge: ZERO for charge in charges}
    used = {loss: ZERO for loss in Loss}
    by_step: dict[tuple[Loss, Charge], Decimal] = {}
    for (loss, index), amount in flows.items():
        charge = slices[index].charge
        set_off[charge] += amount
        used[loss] += amount
        by_step[(loss, charge)] = by_step.get((loss, charge), ZERO) + amount

    lines = []
    left = None
    for charge in charges:
        remaining = net[charge] - set_off[charge]
        exempt = ZERO
        if charge.exemption is not None:
            left = charge.exemption if left is None else left
            exempt = min(left, remaining)
            left -= exempt
        taxable = remaining - exempt
        lines.append(
            ChargeLine(
                charge=shown[charge],
                gains=gains[charge],
                netted=netted.get(charge, ZERO),
                set_off=set_off[charge],
                exemption_used=exempt,
                tax=money(taxable * charge.rate_percent / HUNDRED),
            )
        )
    tax = money(sum((line.tax for line in lines), ZERO))
    surcharge = money(tax * profile.surcharge_percent / HUNDRED)
    cess = money((tax + surcharge) * profile.cess_percent / HUNDRED)
    return YearTax(
        losses=tuple(LossLine(loss, pools[loss], used[loss]) for loss in Loss if pools[loss] > 0),
        steps=tuple(
            Step(loss, shown[charge], amount)
            for loss in Loss
            for charge in charges
            if (amount := by_step.get((loss, charge), ZERO)) > 0
        ),
        charges=tuple(lines),
        cannot_estimate=tuple(reasons),
        tax=tax,
        surcharge_percent=profile.surcharge_percent,
        surcharge=surcharge,
        cess_percent=profile.cess_percent,
        cess=cess,
        total=money(tax + surcharge + cess),
    )


def _charge_order(charge: Charge) -> tuple[int, Decimal, str]:
    return (0 if charge.term is TaxTerm.SHORT else 1, -charge.rate_percent, charge.section)


@dataclass(frozen=True)
class _Slice:
    """Part of one charge's gains that a loss can absorb, at the tax it saves per rupee."""

    charge: Charge
    saves: Decimal
    size: Decimal


def _slices(charges: Sequence[Charge], net: dict[Charge, Decimal]) -> list[_Slice]:
    # A charge with the exemption is two slices: what lies above the exemption saves the rate,
    # what it covers saves nothing but must still absorb a loss before any is carried.
    out = []
    left: Decimal | None = None
    for charge in charges:
        amount = net[charge]
        if charge.exemption is None:
            out.append(_Slice(charge, charge.rate_percent, amount))
            continue
        left = charge.exemption if left is None else left
        covered = min(left, amount)
        left -= covered
        out.append(_Slice(charge, charge.rate_percent, amount - covered))
        out.append(_Slice(charge, ZERO, covered))
    return [piece for piece in out if piece.size > 0]


# A unit of loss set off is worth, in order: being one of this year's losses, being set off at
# all, the tax it saves, and being a long-term loss. Costs are the negatives, compared in order.
Cost = tuple[int, int, Decimal, int]
NOTHING: Cost = (0, 0, ZERO, 0)


def _add(a: Cost, b: Cost) -> Cost:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2], a[3] + b[3])


@dataclass
class _Edge:
    to: int
    capacity: Decimal
    cost: Cost
    back: int


def _allocate(
    pools: dict[Loss, Decimal], slices: Sequence[_Slice]
) -> dict[tuple[Loss, int], Decimal]:
    """How much of each pool goes to each slice, as a min-cost flow solved by successive
    shortest paths. The graph has at most a dozen nodes, and every step is exact.
    """
    losses = [loss for loss in Loss if pools[loss] > 0]
    source, sink = 0, 1 + len(losses) + len(slices)
    graph: list[list[_Edge]] = [[] for _ in range(sink + 1)]
    unbounded = sum(pools.values(), ZERO) + 1

    def edge(a: int, b: int, capacity: Decimal, cost: Cost) -> None:
        graph[a].append(_Edge(b, capacity, cost, len(graph[b])))
        back: Cost = (-cost[0], -cost[1], -cost[2], -cost[3])
        graph[b].append(_Edge(a, ZERO, back, len(graph[a]) - 1))

    for p, loss in enumerate(losses, start=1):
        long = loss.term is TaxTerm.LONG
        edge(source, p, pools[loss], (-int(loss.this_year), -1, ZERO, -int(long)))
        for k, piece in enumerate(slices):
            if not long or piece.charge.term is TaxTerm.LONG:
                edge(p, 1 + len(losses) + k, unbounded, NOTHING)
    for k, piece in enumerate(slices):
        edge(1 + len(losses) + k, sink, piece.size, (0, 0, -piece.saves, 0))

    while True:
        dist: list[Cost | None] = [None] * len(graph)
        via: list[tuple[int, int] | None] = [None] * len(graph)
        dist[source] = NOTHING
        for _ in range(len(graph) - 1):
            changed = False
            for a, edges in enumerate(graph):
                at = dist[a]
                if at is None:
                    continue
                for i, e in enumerate(edges):
                    if e.capacity <= 0:
                        continue
                    reach = _add(at, e.cost)
                    best = dist[e.to]
                    if best is None or reach < best:
                        dist[e.to] = reach
                        via[e.to] = (a, i)
                        changed = True
            if not changed:
                break
        found = dist[sink]
        if found is None or found >= NOTHING:
            break
        path: list[tuple[int, int]] = []
        node = sink
        while (step := via[node]) is not None:
            path.append(step)
            node = step[0]
        amount = min(graph[a][i].capacity for a, i in path)
        for a, i in path:
            e = graph[a][i]
            e.capacity -= amount
            graph[e.to][e.back].capacity += amount

    flows: dict[tuple[Loss, int], Decimal] = {}
    for p, loss in enumerate(losses, start=1):
        for e in graph[p]:
            if e.to > len(losses) and e.to != sink:
                moved = graph[e.to][e.back].capacity
                if moved > 0:
                    flows[(loss, e.to - 1 - len(losses))] = moved
    return flows
