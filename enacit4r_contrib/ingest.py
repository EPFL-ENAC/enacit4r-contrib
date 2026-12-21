"""Helpers for the `prepare` function of a project: number the new rows, and
check every change before the sink writes the first file.

A project keeps only its domain rules. `Plan` collects the changes on the files
of the data repository, without a checkout, and gives them as a `Changes`.
"""

import csv
import io
from collections.abc import Callable, Iterable

from enacit4r_contrib.issues import Issue
from enacit4r_contrib.prepare import Base, Changes
from enacit4r_contrib.repo import Source
from enacit4r_contrib.tables import BOM, csv_lines, csv_records

__all__ = [
    "IngestError",
    "Plan",
    "RowChange",
    "csv_lines",
    "format_issue",
    "next_number",
    "rewrite_csv",
]


class IngestError(Exception):
    def __init__(self, message: str, issues: list[Issue] | None = None):
        super().__init__(message)
        self.message = message
        self.issues = issues or []


def format_issue(issue: Issue) -> str:
    """One line: `error: file.csv:5 [Column]: message`."""
    where = ":".join(str(x) for x in (issue.file, issue.row) if x is not None)
    col = f" [{issue.column}]" if issue.column else ""
    return f"{issue.severity}: {where}{col}: {issue.message}"


def next_number(values: Iterable[str]) -> int:
    """1 + the largest value that parses as a number, or 1 when none does."""
    numbers = []
    for v in values:
        try:
            numbers.append(int(float(v)))
        except (ValueError, OverflowError):
            pass  # text, empty, and NaN/inf are not numbers here
    return max(numbers, default=0) + 1


RowChange = Callable[[list[str]], list[str] | None]
"""Receives a data row. Returns it unchanged (keep), a new row, or None (delete)."""


def rewrite_csv(
    data: bytes, change: RowChange, header_rows: int = 1
) -> tuple[bytes, int]:
    """`data` with `change` applied to each data row, and the count of changed rows.

    A kept row keeps its bytes. A new row is written with the csv module in
    the line ending of the file. The BOM stays.
    """
    bom = BOM if data.startswith(BOM) else b""
    eol = "\r\n" if b"\r\n" in data else "\n"
    out, changed = [bom], 0
    for i, rec in enumerate(csv_records(data[len(bom) :])):
        row = next(csv.reader(io.StringIO(rec.decode("utf-8"), newline="")), [])
        new = row if i < header_rows or not row else change(list(row))
        if new == row:
            out.append(rec)
            continue
        changed += 1
        if new is not None:
            text = io.StringIO()
            csv.writer(text, lineterminator=eol).writerow(new)
            line = text.getvalue()
            if not rec.endswith(b"\n"):
                line = line[: -len(eol)]
            out.append(line.encode("utf-8"))
    return b"".join(out), changed


class Plan:
    """File changes, checked as a whole before the sink gets them. Each path is
    a path in the data repository. A plan writes nothing."""

    def __init__(self) -> None:
        self.appends: list[tuple[str, list[list[str]]]] = []
        self.rewrites: list[tuple[str, RowChange, int, bool]] = []
        self.creates: list[tuple[str, Source]] = []
        self.deletes: list[str] = []
        self.notes: list[str] = []

    def append(self, path: str, rows: list[list[str]]) -> None:
        """Append `rows` to the existing CSV at `path`."""
        self.appends.append((path, rows))

    def rewrite_rows(
        self,
        path: str,
        change: RowChange,
        *,
        header_rows: int = 1,
        expect_match: bool = True,
    ) -> None:
        """Change or delete the data rows of the existing CSV at `path`.

        `change` never sees the first `header_rows` rows. With
        `expect_match`, the check fails when `change` changes no row.
        """
        self.rewrites.append((path, change, header_rows, expect_match))

    def delete(self, path: str) -> None:
        """Delete the existing file at `path`."""
        self.deletes.append(path)

    def create(self, path: str, content: Source) -> None:
        """Add a new file at `path`. The file must not exist. For a file of the
        upload, give `source(bundle, path)`: its bytes then stay on the disk."""
        self.creates.append((path, content))

    def note(self, line: str) -> None:
        """Add a line to the body of the pull request."""
        self.notes.append(line)

    async def changes(self, base: Base) -> Changes:
        """Check all, then give the files. Raise `IngestError`.

        The rows of `append` go first, so a rewrite sees them."""
        problems = []
        seen: set[str] = set()
        for path, _ in self.creates:
            if path in seen:
                problems.append(Issue("is created twice", file=path))
            elif path in base.paths:
                problems.append(Issue("already exists", file=path))
            seen.add(path)
        tables: dict[str, bytes] = {}
        for path in dict.fromkeys(
            [p for p, _ in self.appends] + [p for p, *_ in self.rewrites]
        ):
            if path in base.paths:
                tables[path] = await base.read(path)
            else:
                problems.append(Issue("does not exist", file=path))
        seen = set()
        for path in self.deletes:
            if path not in base.paths:
                problems.append(Issue("does not exist", file=path))
            elif path in seen:
                problems.append(Issue("is deleted twice", file=path))
            elif path in tables:
                problems.append(Issue("is changed and deleted", file=path))
            seen.add(path)
        for path, rows in self.appends:
            if path in tables:
                tables[path] += csv_lines(tables[path], rows)
        for path, change, header_rows, expect_match in self.rewrites:
            if path not in tables:
                continue
            tables[path], changed = rewrite_csv(tables[path], change, header_rows)
            if expect_match and not changed:
                problems.append(Issue("no row matches the change", file=path))
        if problems:
            raise IngestError("The changes can't be applied", problems)
        return Changes({**tables, **dict(self.creates)}, self.deletes, self.notes)
