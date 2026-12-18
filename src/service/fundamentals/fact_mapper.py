"""Map one company's `companyfacts` onto fact keys (research R-109..R-111). Pure, no I/O.

For each fact the result holds every filing's value of the chosen line for every fiscal period;
[service.fundamentals.history] then keeps only the values that add information.
"""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from client.edgar.payloads import CompanyFacts
from model.domain.fact import Filing, Observation
from model.domain.period import Period, PeriodKind
from model.rules.fact_rules import (
    CONCEPT,
    CheckName,
    DeriveRule,
    DivideInputs,
    FactRule,
    FactRules,
)
from service.fundamentals.checks import failed_check, mixed_currencies
from service.fundamentals.periods import Calendar

TOTAL_ASSETS = "total_assets"

type ByPeriod = dict[Period, list[Observation]]


@dataclass(frozen=True)
class Failure:
    """A value that was reported but rejected: kept for its `FAILED_CHECK` gap."""

    observation: Observation
    check: CheckName


@dataclass
class Mapping:
    series: dict[str, list[Observation]] = field(default_factory=dict)
    failures: list[Failure] = field(default_factory=list)
    filings: dict[str, Filing] = field(default_factory=dict)
    annual_years: list[int] = field(default_factory=list)


def primary_concept(concepts: list[str], annual: dict[str, set[Period]]) -> str | None:
    """The highest-priority concept covering at least half of the fact's annual periods; else the
    one covering the most, ties to priority (R-109 "one line per series")."""
    covered = [c for c in concepts if annual.get(c)]
    if not covered:
        return None
    total = len(set().union(*(annual[c] for c in covered)))
    for concept in covered:
        if 2 * len(annual[concept]) >= total:
            return concept
    return max(covered, key=lambda c: (len(annual[c]), -concepts.index(c)))


class _Mapper:
    def __init__(self, facts: CompanyFacts, rules: FactRules) -> None:
        self._facts = facts
        self._rules = rules
        self._forms = set(rules.annual_forms)
        self._calendar = Calendar.of(facts, rules)
        self._mapped: dict[str, ByPeriod] = {}
        self._failed: dict[str, set[Period]] = defaultdict(set)
        self._failures: list[Failure] = []

    # ------------------------------------------------------------------ reading the report

    def _raw(self, key: str, concept: str, rule: FactRule) -> ByPeriod:
        """Every annual-form value of one concept, by fiscal period, one per filing and unit."""
        found = self._facts.concept(concept)
        if found is None:
            return {}
        kept: dict[tuple[Period, str, str], Observation] = {}
        for unit, rows in found.units.items():
            for row in rows:
                if row.form not in self._forms:
                    continue
                period = self._period(rule, row.start, row.end, row.accn)
                if period is None:
                    continue
                kept.setdefault(
                    (period, row.accn, unit),
                    Observation(
                        fact_key=key,
                        period=period,
                        value=row.val,
                        unit=unit,
                        concept=concept,
                        accession_number=row.accn,
                        form=row.form,
                        filed_on=row.filed,
                    ),
                )
        by_period: ByPeriod = defaultdict(list)
        for observation in kept.values():
            by_period[observation.period].append(observation)
        return dict(by_period)

    def _period(
        self, rule: FactRule, start: date | None, end: date, accession: str
    ) -> Period | None:
        if rule.period == "duration":
            return self._calendar.duration(start, end) if start is not None else None
        if start is not None:
            return None
        if rule.period == "instant":
            return self._calendar.instant(end)
        return self._calendar.cover(accession, end)

    # ------------------------------------------------------------------ choosing and checking

    def _choose(self, key: str, rule: FactRule, concepts: list[str] | None = None) -> ByPeriod:
        concepts = rule.concepts if concepts is None else concepts
        raw = {concept: self._raw(key, concept, rule) for concept in concepts}
        annual = {
            concept: {p for p in by_period if p.kind is PeriodKind.ANNUAL}
            for concept, by_period in raw.items()
        }
        primary = primary_concept(concepts, annual)
        if primary is None:
            return {}
        order = [primary, *(c for c in concepts if c != primary)]
        periods = {p for by_period in raw.values() for p in by_period}
        chosen: ByPeriod = {}
        for period in periods:
            concept = next(c for c in order if period in raw[c])
            chosen[period] = raw[concept][period]
        return chosen

    def _total_assets(self, observation: Observation) -> Decimal | None:
        same_period = self._mapped.get(TOTAL_ASSETS, {}).get(observation.period, [])
        same_filing = [o for o in same_period if o.accession_number == observation.accession_number]
        candidates = same_filing or sorted(same_period, key=lambda o: o.filed_on)
        return candidates[-1].value if candidates else None

    def _check(self, key: str, rule: FactRule, chosen: ByPeriod) -> ByPeriod:
        kept: ByPeriod = {}
        for period, observations in chosen.items():
            if mixed_currencies(observations, rule):
                self._reject(key, period, observations, CheckName.SINGLE_CURRENCY)
                continue
            passed: list[Observation] = []
            for observation in observations:
                check = failed_check(observation, rule, self._total_assets(observation))
                if check is None:
                    passed.append(observation)
                else:
                    self._reject(key, period, [observation], check)
            if passed:
                kept[period] = passed
        return kept

    def _reject(
        self, key: str, period: Period, observations: list[Observation], check: CheckName
    ) -> None:
        self._failed[key].add(period)
        self._failures.extend(Failure(o, check) for o in observations)

    # ------------------------------------------------------------------ fallbacks and derivations

    def _fallback(self, key: str, target: str) -> None:
        mine = self._mapped[key]
        for period, observations in self._mapped.get(target, {}).items():
            if period in mine or period in self._failed[key]:
                continue
            mine[period] = [
                o.model_copy(update={"fact_key": key, "is_fallback": True}) for o in observations
            ]

    def _fallback_concepts(self, key: str, rule: FactRule) -> None:
        mine = self._mapped[key]
        candidates = {
            period: observations
            for period, observations in self._choose(key, rule, rule.fallback_concepts).items()
            if period not in mine and period not in self._failed[key]
        }
        for period, observations in self._check(key, rule, candidates).items():
            mine[period] = [o.model_copy(update={"is_fallback": True}) for o in observations]

    def _inputs(self, key: str, rule: FactRule, derive: DeriveRule) -> dict[str, ByPeriod]:
        resolved: dict[str, ByPeriod] = {}
        for name in derive.inputs:
            resolved[name] = (
                self._raw(key, name, rule) if CONCEPT.match(name) else self._mapped.get(name, {})
            )
        return resolved

    def _derive(self, key: str, rule: FactRule, derive: DeriveRule) -> ByPeriod:
        inputs = self._inputs(key, rule, derive)
        first = derive.inputs[0]  # minus: the left side; sum: the first required part
        derived: ByPeriod = {}
        for period in inputs[first]:
            if period in self._mapped.get(key, {}) or period in self._failed[key]:
                continue
            values = []
            for accession in sorted({o.accession_number for o in inputs[first][period]}):
                value = self._derive_one(key, period, accession, derive, inputs)
                if value is not None:
                    values.append(value)
            if values:
                derived[period] = values
        return derived

    @staticmethod
    def _at(
        inputs: dict[str, ByPeriod], name: str, period: Period, accession: str
    ) -> Observation | None:
        return next(
            (o for o in inputs[name].get(period, []) if o.accession_number == accession), None
        )

    def _derive_one(
        self,
        key: str,
        period: Period,
        accession: str,
        derive: DeriveRule,
        inputs: dict[str, ByPeriod],
    ) -> Observation | None:
        def at(name: str) -> Observation | None:
            return self._at(inputs, name, period, accession)

        if derive.divide is not None:
            return self._divide_one(key, period, derive.divide, at)
        if derive.minus is not None:
            left, right = at(derive.minus[0]), at(derive.minus[1])
            if left is None or right is None:
                return None
            parts, value = [left, right], left.value - right.value
        else:
            assert derive.sum is not None  # noqa: S101 - one form is guaranteed by DeriveRule
            preferred = (
                [at(name) for name in derive.prefer.sum] if derive.prefer is not None else []
            )
            if preferred and all(p is not None for p in preferred):
                parts = [p for p in preferred if p is not None]
            else:
                required = [at(name) for name in derive.sum.required]
                if any(r is None for r in required):
                    return None
                any_fallback = any(r is not None and r.is_fallback for r in required)
                optional = [
                    at(name)
                    for name in derive.sum.optional
                    if not (any_fallback and name in derive.sum.not_with_fallback)
                ]
                parts = [p for p in [*required, *optional] if p is not None]
            value = sum((p.value for p in parts), Decimal(0))
        if len({p.unit for p in parts}) != 1:
            return None
        return Observation(
            fact_key=key,
            period=period,
            value=value,
            unit=parts[0].unit,
            concept=f"derived:{key}",
            accession_number=accession,
            form=parts[0].form,
            filed_on=parts[0].filed_on,
            derived_from=tuple(p.concept for p in parts),
        )

    @staticmethod
    def _divide_one(
        key: str,
        period: Period,
        divide: DivideInputs,
        at: Callable[[str], Observation | None],
    ) -> Observation | None:
        denominator = at(divide.denominator)
        if denominator is None or abs(denominator.value) < divide.min_abs_denominator:
            return None
        numerator = next((o for o in map(at, divide.numerator) if o is not None), None)
        if numerator is None:
            return None
        head, slash, result_unit = denominator.unit.partition("/")
        if not slash or head != numerator.unit:
            return None
        return Observation(
            fact_key=key,
            period=period,
            value=(numerator.value / denominator.value).quantize(Decimal(1)),
            unit=result_unit,
            concept=f"derived:{key}",
            accession_number=denominator.accession_number,
            form=denominator.form,
            filed_on=denominator.filed_on,
            derived_from=(numerator.concept, denominator.concept),
            is_fallback=True,
        )

    # ------------------------------------------------------------------ the whole company

    def run(self) -> Mapping:
        facts = self._rules.facts
        for key, rule in facts.items():
            self._mapped[key] = (
                self._check(key, rule, self._choose(key, rule)) if rule.concepts else {}
            )
        for key, rule in facts.items():
            if rule.fallback_fact is not None:
                self._fallback(key, rule.fallback_fact)
        # Derivations of reported facts, then their fallback lines, then the derive-only facts
        # (which may take those facts as inputs, e.g. total_debt from long_term_debt).
        for key, rule in facts.items():
            if rule.derive is not None and not rule.derive_only:
                self._apply_derive(key, rule, rule.derive)
        for key, rule in facts.items():
            if rule.fallback_concepts:
                self._fallback_concepts(key, rule)
        for key, rule in facts.items():
            if rule.derive is not None and rule.derive_only:
                self._apply_derive(key, rule, rule.derive)
        return self._result()

    def _apply_derive(self, key: str, rule: FactRule, derive: DeriveRule) -> None:
        self._mapped[key].update(self._check(key, rule, self._derive(key, rule, derive)))

    def _result(self) -> Mapping:
        mapping = Mapping(annual_years=self._calendar.annual_years, failures=self._failures)
        for key, by_period in self._mapped.items():
            observations = [
                o for period in sorted(by_period, key=_period_order) for o in by_period[period]
            ]
            if observations:
                mapping.series[key] = observations
        everything = [o for series in mapping.series.values() for o in series]
        everything += [f.observation for f in self._failures]
        for o in sorted(everything, key=lambda o: (o.filed_on, o.accession_number)):
            mapping.filings.setdefault(
                o.accession_number,
                Filing(
                    accession_number=o.accession_number,
                    form=o.form,
                    filed_on=o.filed_on,
                    period_end=self._calendar.report_end(o.accession_number),
                ),
            )
        return mapping


def _period_order(period: Period) -> tuple[object, ...]:
    return (period.end, period.start or period.end, period.kind)


def map_company(facts: CompanyFacts, rules: FactRules) -> Mapping:
    return _Mapper(facts, rules).run()
