"""Per-package coverage floor, on top of the overall `fail_under` in pyproject.toml.

A single project-wide percentage hides the case that matters: 90% overall while one whole new
module sits at zero. This fails the build if any package under src/ falls below the floor,
so no layer free-rides on another's score.

Usage: python -m scripts.coverage_gate [path/to/coverage.json]
"""

import sys
from collections import defaultdict
from pathlib import Path

from pydantic import BaseModel

PACKAGE_FLOOR = 80.0
DEFAULT_REPORT = Path("build/coverage.json")


class Summary(BaseModel):
    num_statements: int
    covered_lines: int


class FileReport(BaseModel):
    summary: Summary


class Report(BaseModel):
    files: dict[str, FileReport]


def package_of(path: str) -> str:
    """`src/service/invoice/invoice_service.py` -> `service.invoice`."""
    parts = Path(path).parts
    inner = parts[parts.index("src") + 1 : -1] if "src" in parts else parts[:-1]
    return ".".join(inner) or "(root)"


def main() -> int:
    report_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_REPORT
    report = Report.model_validate_json(report_path.read_text())

    statements: dict[str, int] = defaultdict(int)
    covered: dict[str, int] = defaultdict(int)
    for path, file_report in report.files.items():
        package = package_of(path)
        statements[package] += file_report.summary.num_statements
        covered[package] += file_report.summary.covered_lines

    failures = 0
    for package in sorted(statements):
        total = statements[package]
        percent = 100.0 if total == 0 else 100.0 * covered[package] / total
        ok = percent >= PACKAGE_FLOOR
        failures += not ok
        print(f"{'ok ' if ok else 'LOW'} {percent:6.1f}%  {package}")
    if failures:
        print(f"\n{failures} package(s) below the {PACKAGE_FLOOR:.0f}% line-coverage floor")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
