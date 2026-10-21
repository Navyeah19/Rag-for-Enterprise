"""The knowledge base's own rows, read the way a question is answered from them.

Deterministic evaluation needs a second opinion on what a structured question's
result should be, and the only honest source of that opinion is the file the
question asks about. This module reads a source table the way ingestion numbers
its rows, so an expectation and a citation point at the same row, and it derives
the values a question names (a manager with several reports, an absent identifier,
a period the log actually contains) instead of copying one out of an answer.

Nothing here is used by a request path: it exists so that evaluation and
regression tests can agree on the data without either trusting a model.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Callable, Iterable

from openpyxl import load_workbook

# Ingestion labels a row by its line in the file, header first, so the row a
# citation names and the row read back here are the same row.
FIRST_DATA_ROW = 2

_MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June", "July",
    "August", "September", "October", "November", "December",
)
_MONTH_BY_PREFIX = {name[:3].lower(): name for name in _MONTH_NAMES}


def split_cells(row: Iterable[object]) -> list[str]:
    return ["" if value is None else str(value).strip() for value in row]


def read_table(path: Path) -> tuple[list[str], dict[int, dict[str, str]]]:
    """``(headers, {row_number: {header: value}})`` for one source file."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = [split_cells(row) for row in csv.reader(handle)]
    elif suffix in {".xlsx", ".xlsm"}:
        worksheet = load_workbook(path, read_only=True, data_only=True).active
        rows = [split_cells(row) for row in worksheet.iter_rows(values_only=True)]
    else:
        raise ValueError(f"{path.name} is not a structured source table")
    headers = [str(header).strip() for header in rows[0]]
    numbered: dict[int, dict[str, str]] = {}
    for number, values in enumerate(rows[1:], start=FIRST_DATA_ROW):
        numbered[number] = {
            header: (values[position] if position < len(values) else "")
            for position, header in enumerate(headers)
        }
    return headers, numbered


def month_of(value: str) -> str:
    """The full month name a date cell abbreviates, or "" when it states none."""
    for part in re.split(r"[\W_]+", (value or "").strip()):
        named = _MONTH_BY_PREFIX.get(part[:3].lower())
        if named:
            return named
    return ""


def year_of(value: str) -> int | None:
    """The year a date cell states.

    The trailing group is the year, so "04-Mar-26" names 2026 and "2026-03-04"
    names 2026 as well; matching any group would let a day of the 4th answer a
    question about the year 2004.
    """
    digits = [int(part) for part in re.split(r"[\W_]+", value or "") if part.isdigit()]
    if not digits:
        return None
    stated = digits[-1]
    return stated + 2000 if stated < 100 else stated


def in_period(month: str, year: int) -> Callable[[str], bool]:
    def test(value: str) -> bool:
        return month_of(value) == month and year_of(value) == year
    return test


class SourceTable:
    """One knowledge-base table, queried by the conditions a question states."""

    def __init__(self, path: Path):
        self.path = path
        self.name = path.name
        self.headers, self.rows = read_table(path)

    def column(self, name: str) -> str:
        """The header a question's wording refers to, matched on its own words.

        Returned as the file spells it, so a predicate names a real column rather
        than one the test invented.
        """
        wanted = re.sub(r"[^a-z0-9]", "", name.lower())
        for header in self.headers:
            if re.sub(r"[^a-z0-9]", "", header.lower()) == wanted:
                return header
        for header in self.headers:
            if wanted and wanted in re.sub(r"[^a-z0-9]", "", header.lower()):
                return header
        raise KeyError(f"{self.name} has no column matching {name!r}: {self.headers}")

    def has_column(self, name: str) -> bool:
        try:
            self.column(name)
            return True
        except KeyError:
            return False

    def values(self, name: str) -> list[str]:
        header = self.column(name)
        return [row[header] for _, row in sorted(self.rows.items()) if row.get(header)]

    def rows_matching(self, **conditions: object) -> list[int]:
        """Row numbers whose own values satisfy every condition.

        A callable condition is applied to the cell, which is how a comparison
        ("below 100") is expressed without inventing a row set.
        """
        tests = {self.column(key): value for key, value in conditions.items()}
        kept = []
        for number, row in sorted(self.rows.items()):
            if all(
                test(row.get(header)) if callable(test) else row.get(header) == test
                for header, test in tests.items()
            ):
                kept.append(number)
        return kept

    def row(self, number: int) -> dict[str, str]:
        return self.rows[number]

    def identifiers(self, name: str) -> list[str]:
        return self.values(name)

    def value_with_several_rows(self, name: str) -> str:
        """The value the file repeats the most, so a roster of it is a set."""
        counts: dict[str, int] = {}
        for value in self.values(name):
            counts[value] = counts.get(value, 0) + 1
        assert counts, f"{self.name}.{name} holds no values"
        return max(counts, key=lambda value: (counts[value], value))

    def numeric_values(self, name: str) -> list[int]:
        header = self.column(name)
        return sorted(
            {int(row[header]) for row in self.rows.values() if row.get(header, "").isdigit()}
        )

    def absent_code(self, name: str, offset: int = 50) -> str:
        """A code in the file's own format that the file does not contain.

        Built from the highest number present, so it is neither a name copied
        from a log nor a value the dataset might grow into.
        """
        values = self.values(name)
        shaped = [value for value in values if re.search(r"\D\d+$", value)]
        assert shaped, f"{self.name}.{name} states no numbered codes: {values[:5]}"
        prefix = re.match(r"^(.*?)(\d+)\s*$", shaped[0]).group(1)
        width = len(re.search(r"(\d+)\s*$", shaped[0]).group(1))
        highest = max(int(re.search(r"(\d+)\s*$", value).group(1)) for value in shaped)
        return f"{prefix}{str(highest + offset).zfill(width)}"

    def first_period(self) -> tuple[str, int, str]:
        """A (month, year, date column) the file's own dates actually contain."""
        date_columns = [
            header
            for header in self.headers
            if "date" in header.lower() and "resolution" not in header.lower()
        ]
        for header in date_columns:
            for _, row in sorted(self.rows.items()):
                month = month_of(row[header])
                year = year_of(row[header])
                if month and year:
                    return month, year, header
        raise AssertionError(f"{self.name} states no month and year in {date_columns}")
