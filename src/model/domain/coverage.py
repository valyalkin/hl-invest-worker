"""How complete one company's annual history is (data-model.md `company_coverage`, R-115)."""

from datetime import date

from pydantic import BaseModel, ConfigDict


class Coverage(BaseModel):
    model_config = ConfigDict(frozen=True)

    # Fiscal years with a value, per core fact of the company's scorecard, in rule-file order.
    core_years: dict[str, int]
    min_core_years: int
    gaps_not_reported: int
    gaps_no_mapped_line: int
    gaps_failed_check: int
    first_fiscal_year: int | None
    last_fiscal_year: int | None
    last_fiscal_year_end: date | None
    last_annual_filed_on: date | None
    fundamentals_stale_after: date | None
