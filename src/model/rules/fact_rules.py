"""`rules/fact-rules.yaml`: which XBRL concepts become which fact, and the checks a value must
pass (002 contracts/rule-files.md, research R-109..R-114)."""

import re
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from model.rules.loading import SEMVER, load_rule_file
from model.rules.universe_rules import Scorecard

FILE_NAME = "fact-rules.yaml"
KEY = re.compile(r"^[a-z][a-z0-9_]*$")
CONCEPT = re.compile(r"^(us-gaap|dei):[A-Za-z0-9]+$")
RATIO = re.compile(r"^[1-9]\d*(/[1-9]\d*)?$")
MAX_SPLIT_TOLERANCE = Decimal("0.05")

type Period = Literal["duration", "instant", "cover"]


class UnitKind(StrEnum):
    MONEY = "MONEY"
    SHARES = "SHARES"
    PER_SHARE = "PER_SHARE"


class CheckName(StrEnum):
    UNIT_MATCHES = "UNIT_MATCHES"
    SINGLE_CURRENCY = "SINGLE_CURRENCY"
    NON_NEGATIVE = "NON_NEGATIVE"
    POSITIVE = "POSITIVE"
    NOT_ABOVE_TOTAL_ASSETS = "NOT_ABOVE_TOTAL_ASSETS"
    MAGNITUDE = "MAGNITUDE"


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SumInputs(_Frozen):
    required: list[str] = Field(min_length=1)
    optional: list[str] = []
    # Optional parts left out when a required part is a fallback value: a fallback
    # long_term_debt is already a total, so its current portion must not be added again (1.2.0).
    not_with_fallback: list[str] = []

    @model_validator(mode="after")
    def _not_with_fallback(self) -> Self:
        if not set(self.not_with_fallback) <= set(self.optional):
            raise ValueError("not_with_fallback must name optional parts")
        return self


class DivideInputs(_Frozen):
    """`numerator / denominator`, where the denominator's unit is `<numerator unit>/<result>`
    (USD / USD-per-share = shares). The first numerator reported in the same filing is used.
    A denominator closer to zero than `min_abs_denominator` is skipped: a per-share figure is
    rounded to cents, so a small one would give a large error (fact-rules 1.2.0)."""

    numerator: list[str] = Field(min_length=1)
    denominator: str
    min_abs_denominator: Decimal = Field(gt=0)


class PreferSum(_Frozen):
    sum: list[str] = Field(min_length=2)


class DeriveRule(_Frozen):
    """`minus: [a, b]` (a minus b), `sum: {required, optional}` with an optional `prefer` sum
    used when all of its inputs are reported, or `divide` (an estimate, marked as a fallback).
    Inputs are concepts or fact keys (R-109)."""

    minus: tuple[str, str] | None = None
    sum: SumInputs | None = None
    prefer: PreferSum | None = None
    divide: DivideInputs | None = None

    @model_validator(mode="after")
    def _one_form(self) -> Self:
        forms = [self.minus, self.sum, self.divide]
        if sum(form is not None for form in forms) != 1:
            raise ValueError("derive needs exactly one of minus, sum or divide")
        if self.prefer is not None and self.sum is None:
            raise ValueError("prefer is only allowed with sum")
        return self

    @property
    def inputs(self) -> list[str]:
        if self.minus is not None:
            return list(self.minus)
        if self.divide is not None:  # the denominator first: its periods drive the derivation
            return [self.divide.denominator, *self.divide.numerator]
        assert self.sum is not None  # noqa: S101 - guaranteed by _one_form
        prefer = self.prefer.sum if self.prefer is not None else []
        return [*self.sum.required, *self.sum.optional, *prefer]


class FactRule(_Frozen):
    period: Period
    unit: UnitKind
    concepts: list[str] = []
    fallback_fact: str | None = None
    # Lines with a nearby meaning, used per period only when neither `concepts` nor `derive`
    # gave a value; their values are marked is_fallback (fact-rules 1.1.0).
    fallback_concepts: list[str] = []
    derive: DeriveRule | None = None
    checks: list[CheckName] = Field(min_length=1)

    @field_validator("concepts", "fallback_concepts")
    @classmethod
    def _concepts(cls, value: list[str]) -> list[str]:
        for concept in value:
            if not CONCEPT.match(concept):
                raise ValueError(f"concept {concept!r} must be us-gaap:<Name> or dei:<Name>")
        if len(value) != len(set(value)):
            raise ValueError("concepts must not repeat")
        return value

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if not self.concepts and self.derive is None:
            raise ValueError("a fact needs concepts, a derive rule, or both")
        if self.fallback_concepts and not self.concepts:
            raise ValueError("fallback_concepts need concepts (a derive-only fact has none)")
        if set(self.fallback_concepts) & set(self.concepts):
            raise ValueError("fallback_concepts must not repeat a concept")
        if self.unit in {UnitKind.MONEY, UnitKind.PER_SHARE} and (
            CheckName.SINGLE_CURRENCY not in self.checks
        ):
            raise ValueError("MONEY and PER_SHARE facts must carry SINGLE_CURRENCY")
        if CheckName.UNIT_MATCHES not in self.checks:
            raise ValueError("every fact must carry UNIT_MATCHES")
        return self

    @property
    def derive_only(self) -> bool:
        return not self.concepts


class ClassFactRules(_Frozen):
    """Per-class share counts from full XBRL instances (003 research R-211)."""

    # Cover pages tag share classes from this year's filings on.
    multi_class_since_year: int = Field(ge=2009, le=2100)


class ScaleCheck(_Frozen):
    """Versions of one period this far apart are a scale error (1.4.0, 003 T117)."""

    ratio: Decimal = Field(ge=10)
    neighbour_years: int = Field(ge=1, le=10)


class PerClassDiluted(_Frozen):
    """A company whose diluted share count is reported per class only (003 R-211): the value of
    [concept] for class [member] (None: the concept without any dimension), in [basis] units."""

    cik: int = Field(gt=0)
    name: str
    fact: str
    member: str | None = None
    concept: str
    years: tuple[int, int] | None = None
    basis: str = Field(min_length=1, max_length=96)
    note: str | None = None

    @property
    def local_concept(self) -> str:
        return self.concept.rsplit(":", 1)[-1]

    @property
    def derived_from(self) -> str:
        return f"{self.concept}[{self.member}]" if self.member else self.concept


class ShareClassBasis(_Frozen):
    """The class whose splits apply to a company's share facts (003 R-212)."""

    cik: int = Field(gt=0)
    member: str = Field(min_length=1, max_length=96)


class FactRules(_Frozen):
    version: str
    annual_forms: list[str] = Field(min_length=1)
    annual_duration_days: tuple[int, int]
    instant_fye_tolerance_days: int = Field(ge=0, le=14)
    stale_after_months: int = Field(ge=1)
    fetch_failure_share: Decimal = Field(gt=0, lt=1)
    split_ratios: list[str] = Field(min_length=1)
    split_ratio_tolerance: Decimal
    facts: dict[str, FactRule] = Field(min_length=1)
    core_facts: dict[Scorecard, list[str]]
    not_applicable: dict[Scorecard, list[str]]
    optional_facts: list[str] = []
    # 1.3.0: absent means the class-facts step is off.
    class_facts: ClassFactRules | None = None
    # 1.4.0: absent means versions are never excluded for scale.
    scale_check: ScaleCheck | None = None
    per_class_diluted: list[PerClassDiluted] = []
    share_class_basis: list[ShareClassBasis] = []

    def per_class_rule(self, cik: int) -> PerClassDiluted | None:
        return next((r for r in self.per_class_diluted if r.cik == cik), None)

    def basis_member(self, cik: int) -> str | None:
        return next((r.member for r in self.share_class_basis if r.cik == cik), None)

    @field_validator("version")
    @classmethod
    def _semver(cls, value: str) -> str:
        if not SEMVER.match(value):
            raise ValueError("must be a semantic version such as 1.0.0")
        return value

    @field_validator("annual_duration_days")
    @classmethod
    def _duration(cls, value: tuple[int, int]) -> tuple[int, int]:
        if not 0 < value[0] <= value[1]:
            raise ValueError("annual_duration_days must be an ordered pair of positive days")
        return value

    @field_validator("split_ratios")
    @classmethod
    def _ratios(cls, value: list[str]) -> list[str]:
        for ratio in value:
            if not RATIO.match(ratio):
                raise ValueError(f"split ratio {ratio!r} must be n or n/m with positive integers")
        if len({Fraction(r) for r in value}) != len(value):
            raise ValueError("split_ratios must not repeat")
        return value

    @field_validator("split_ratio_tolerance")
    @classmethod
    def _tolerance(cls, value: Decimal) -> Decimal:
        if not 0 < value <= MAX_SPLIT_TOLERANCE:
            raise ValueError("split_ratio_tolerance must be in (0, 0.05]")
        return value

    @model_validator(mode="after")
    def _references(self) -> Self:
        problems = [f"fact key {k!r} is not snake_case" for k in self.facts if not KEY.match(k)]
        problems += self._fallback_problems() + self._derive_problems()
        listed = [
            *(k for keys in self.core_facts.values() for k in keys),
            *(k for keys in self.not_applicable.values() for k in keys),
            *self.optional_facts,
        ]
        problems += [
            f"{k!r} is listed but not defined in facts" for k in listed if k not in self.facts
        ]
        problems += [
            f"core fact {k!r} is not applicable to {card}"
            for card, keys in self.core_facts.items()
            for k in keys
            if k in self.not_applicable.get(card, [])
        ]
        if problems:
            raise ValueError("; ".join(problems))
        return self

    def _fallback_problems(self) -> list[str]:
        problems = []
        for key, rule in self.facts.items():
            target = rule.fallback_fact
            if target is None:
                continue
            if target not in self.facts:
                problems.append(f"{key}.fallback_fact {target!r} is not defined")
            elif self.facts[target].fallback_fact is not None:
                problems.append(f"{key}.fallback_fact {target!r} has a fallback itself (no chains)")
        return problems

    def _derive_problems(self) -> list[str]:
        problems = []
        for key, rule in self.facts.items():
            for name in rule.derive.inputs if rule.derive is not None else []:
                if CONCEPT.match(name):
                    continue
                if name not in self.facts:
                    problems.append(f"{key}.derive input {name!r} is neither a concept nor a fact")
                elif self.facts[name].derive_only:
                    problems.append(f"{key}.derive input {name!r} is derived itself (no chains)")
        return problems

    @property
    def rule_set_version(self) -> str:
        return f"fact-rules@{self.version}"

    @property
    def ratios(self) -> list[Fraction]:
        return [Fraction(r) for r in self.split_ratios]

    def applicable(self, scorecard: Scorecard) -> list[str]:
        """Fact keys that produce gaps for this scorecard (R-114), in file order."""
        excluded = set(self.not_applicable.get(scorecard, []))
        return [key for key in self.facts if key not in excluded]


def load_fact_rules(rules_dir: Path) -> FactRules:
    return load_rule_file(rules_dir / FILE_NAME, FactRules)
