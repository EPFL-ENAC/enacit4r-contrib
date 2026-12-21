"""Merge contributed CSV rows into one main table per data type."""

import csv
import io
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, fields
from decimal import Decimal, InvalidOperation

from enacit4r_contrib.issues import Issue

TABLES_FILE = ".contrib.toml"
"""The list of the tables, at the root of the data repository."""

BOM = b"\xef\xbb\xbf"


class TableError(ValueError):
    pass


class DuplicateIds(TableError):
    def __init__(self, ids: list[str]):
        self.ids = ids
        super().__init__(f"Duplicate identifiers: {', '.join(ids)}")


class TableConflict(TableError):
    """The two sides changed the same thing. `ids` is empty for the header."""

    def __init__(self, ids: list[str]):
        self.ids = ids
        if ids:
            message = f"The two branches changed the rows {', '.join(ids)}"
        else:
            message = "The header rows or the entry of the table changed"
        super().__init__(message)


@dataclass
class Table:
    header: list[str]  # the names of the columns
    rows: list[list[str]]
    newline: str
    header_rows: list[list[str]] = field(default_factory=list)  # all of them


@dataclass(frozen=True)
class TableMerge:
    """One table of the data repository, and how new rows go in it."""

    path: str
    id_column: str = "id"
    fill: str = ""
    fixed: Mapping[str, str] = field(default_factory=dict)
    header_rows: int = 1  # the names are in the last one


@dataclass(frozen=True)
class AddedRows:
    """What one version of a table has more than another one."""

    header: list[str]  # the names of the columns
    ids: list[str]  # one per row
    rows: list[list[str]]
    changed: list[str]  # ids of base rows that the head changes or removes


_TYPES = {
    "path": (str, "a text"),
    "id_column": (str, "a text"),
    "fill": (str, "a text"),
    "fixed": (dict, "a table of texts"),
    "header_rows": (int, "a number"),
}


def read_tables(data: bytes) -> list[TableMerge]:
    """The content of `.contrib.toml`. Raise `TableError` when there is no table,
    an unknown key, or the same path twice."""
    try:
        content = tomllib.loads(data.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise TableError(f"{TABLES_FILE} is not valid TOML: {e}") from None
    _known(content, {"tables"}, TABLES_FILE)
    entries = content.get("tables")
    if not isinstance(entries, list) or not entries:
        raise TableError(f"{TABLES_FILE} has no [[tables]]")
    out: list[TableMerge] = []
    for n, entry in enumerate(entries, start=1):
        where = f"{TABLES_FILE}, table {n}"
        if not isinstance(entry, dict):
            raise TableError(f"{where}: use [[tables]]")
        _known(entry, {f.name for f in fields(TableMerge)}, where)
        for key, value in entry.items():
            type_, name = _TYPES[key]
            if not isinstance(value, type_) or isinstance(value, bool):
                raise TableError(f"{where}: {key!r} must be {name}")
        if not entry.get("path"):
            raise TableError(f"{where}: 'path' is missing")
        if not all(isinstance(v, str) for v in entry.get("fixed", {}).values()):
            raise TableError(f"{where}: 'fixed' must be a table of texts")
        if entry.get("header_rows", 1) < 1:
            raise TableError(f"{where}: 'header_rows' must be 1 or more")
        if any(t.path == entry["path"] for t in out):
            raise TableError(f"{TABLES_FILE} has {entry['path']!r} twice")
        out.append(TableMerge(**entry))
    return out


def _known(entry: Mapping[str, object], keys: set[str], where: str) -> None:
    if unknown := sorted(set(entry) - keys):
        raise TableError(f"{where}: unknown key {', '.join(map(repr, unknown))}")


def _text(data: bytes) -> str:
    return data.decode("utf-8").removeprefix("﻿")


def read_table(data: bytes, header_rows: int = 1) -> Table:
    """The rows of a CSV, without the blank ones. The names of the columns are
    in the last of the `header_rows`."""
    text = _text(data)
    records = list(csv.reader(io.StringIO(text, newline="")))
    while records and not any(c.strip() for c in records[0]):
        records.pop(0)
    if not records:
        raise TableError("The table is empty")
    if len(records) < header_rows:
        raise TableError(f"The table has less than {header_rows} header rows")
    newline = "\r\n" if "\r\n" in text else "\n"
    top = records[:header_rows]
    rows = [r for r in records[header_rows:] if any(c.strip() for c in r)]
    return Table(top[-1], rows, newline, top)


def _index(header: list[str], id_column: str) -> int:
    if id_column not in header:
        raise TableError(f"The table has no column {id_column!r}")
    if header.count(id_column) > 1:
        raise TableError(f"The table has the column {id_column!r} twice")
    return header.index(id_column)


def table_ids(data: bytes, id_column: str = "id", header_rows: int = 1) -> set[str]:
    t = read_table(data, header_rows)
    i = _index(t.header, id_column)
    return {v for r in t.rows if i < len(r) and (v := r[i].strip())}


def escape_formula(cell: str) -> str:
    if not cell.startswith(("=", "+", "-", "@", "\t", "\r")):
        return cell
    try:
        Decimal(cell)
        return cell
    except InvalidOperation:
        return "'" + cell


def _cell(row: list[str], i: int) -> str:
    return row[i] if i < len(row) else ""


def csv_lines(old: bytes, rows: list[list[str]]) -> bytes:
    """The bytes to append to the CSV `old` so that `rows` follow its last line.

    Uses the line ending of `old` (CRLF if it has one, else LF) and UTF-8.
    """
    eol = "\r\n" if b"\r\n" in old else "\n"
    out = io.StringIO(newline="")
    csv.writer(out, lineterminator=eol).writerows(rows)
    lead = eol if rows and old and not old.endswith(b"\n") else ""
    return (lead + out.getvalue()).encode("utf-8")


def csv_records(data: bytes) -> list[bytes]:
    """The CSV records of `data`, each with its own line ending.

    A record ends at a newline outside quotes. Doubled quotes keep the
    count of quotes even, so an odd count means an open quoted field.
    """
    out, buf = [], b""
    for line in data.splitlines(keepends=True):
        buf += line
        if buf.count(b'"') % 2 == 0:
            out.append(buf)
            buf = b""
    if buf:
        out.append(buf)
    return out


def _without(data: bytes, ids: set[str], i: int, header_rows: int) -> bytes:
    """`data` without the rows that have one of `ids` in the column `i`. The
    other rows keep their bytes."""
    bom = BOM if data.startswith(BOM) else b""
    out, seen = [bom], 0
    for rec in csv_records(data[len(bom) :]):
        row = next(csv.reader(io.StringIO(rec.decode("utf-8"), newline="")), [])
        blank = not any(c.strip() for c in row)
        if seen < header_rows and not (blank and not seen):
            seen += 1
        elif not blank and _cell(row, i).strip() in ids:
            continue
        out.append(rec)
    return b"".join(out)


def _columns(base: Table, new: Table, fixed: Mapping[str, str]) -> list[int | None]:
    """For each column of `base`, its position in `new`, or None."""
    if new.header_rows == base.header_rows:
        return list(range(len(base.header)))
    unknown = [c for c in new.header if c not in base.header and c not in fixed]
    if unknown:
        raise TableError(f"Columns not in the table: {', '.join(unknown)}")
    twice = [
        c
        for c in dict.fromkeys(new.header)
        if c not in fixed and (new.header.count(c) > 1 or base.header.count(c) > 1)
    ]
    if twice:
        raise TableError(
            f"These columns appear twice: {', '.join(twice)}. "
            "Use the same header rows as the table"
        )
    positions = {c: i for i, c in enumerate(new.header)}
    return [positions.get(c) for c in base.header]


def merge_rows(
    table: bytes,
    rows: bytes,
    *,
    id_column: str = "id",
    fill: str = "",
    fixed: Mapping[str, str] | None = None,
    replace: Iterable[str] = (),
    escape: bool = True,
    header_rows: int = 1,
) -> bytes:
    """`table` with `rows` at the end. The old rows keep their bytes.

    When the two have the same header rows, the cells go by position. Else they
    go by name, and a name that appears twice is refused."""
    fixed = fixed or {}
    replace = set(replace)
    base, new = read_table(table, header_rows), read_table(rows, header_rows)
    columns = _columns(base, new, fixed)
    if id_column not in new.header:
        raise TableError(f"The new rows have no column {id_column!r}")
    base_id, new_id = _index(base.header, id_column), _index(new.header, id_column)
    kept_ids = {_cell(r, base_id).strip() for r in base.rows} - replace

    out_rows, seen, dupes = [], set(), []
    for r in new.rows:
        id_ = _cell(r, new_id).strip()
        if not id_:
            raise TableError(f"A new row has an empty {id_column!r}")
        if (id_ in seen or id_ in kept_ids) and id_ not in dupes:
            dupes.append(id_)
        seen.add(id_)
        line = []
        for col, i in zip(base.header, columns, strict=True):
            if col in fixed:
                line.append(fixed[col])
                continue
            value = _cell(r, i).strip() if i is not None else ""
            if not value:
                line.append(fill)
            else:
                line.append(escape_formula(value) if escape else value)
        out_rows.append(line)
    if dupes:
        raise DuplicateIds(dupes)

    if replace:
        table = _without(table, replace, base_id, header_rows)
    return table + csv_lines(table, out_rows)


def added_rows(head: bytes, base: bytes, table: TableMerge) -> AddedRows:
    """The rows of `head` that `base` does not have, by id. A second row with
    an id of `base` is an added row too, so the caller sees the duplicate."""
    new = read_table(head, table.header_rows)
    old = read_table(base, table.header_rows)
    new_id, old_id = (
        _index(new.header, table.id_column),
        _index(old.header, table.id_column),
    )

    left: dict[str, list[list[str]]] = {}
    for r in old.rows:
        left.setdefault(_cell(r, old_id).strip(), []).append(r)
    others = []
    for r in new.rows:
        same = left.get(id_ := _cell(r, new_id).strip(), [])
        if r in same:
            same.remove(r)
        else:
            others.append((id_, r))
    changed, ids, rows = set(), [], []
    for id_, r in others:
        if left.get(id_):
            left[id_].pop()
            changed.add(id_)
        else:
            ids.append(id_)
            rows.append(r)
    changed |= {id_ for id_, rest in left.items() if rest}
    return AddedRows(new.header, ids, rows, [id_ for id_ in left if id_ in changed])


def duplicate_id_issues(
    rows: bytes,
    existing: set[str],
    *,
    file: str,
    id_column: str = "id",
    message: str = "Identifier {id} already exists in the data repository",
    header_rows: int = 1,
) -> list[Issue]:
    lines = list(csv.reader(io.StringIO(_text(rows))))
    if len(lines) < header_rows:
        return []
    i = _index(lines[header_rows - 1], id_column)
    issues = []
    for n, r in enumerate(lines[header_rows:], start=header_rows + 1):
        id_ = _cell(r, i).strip()
        if id_ in existing:
            issues.append(
                Issue(
                    message.format(id=id_),
                    file=file,
                    row=n,
                    column=id_column,
                    value=id_,
                )
            )
    return issues


_Record = tuple[bytes, list[str]]  # the bytes of a CSV record, and its cells


def _split(data: bytes, header_rows: int) -> tuple[bytes, list[bytes], list[_Record]]:
    """The BOM, the records up to the last header row, and each next record.
    The same rules as `read_table` for the header rows."""
    bom = BOM if data.startswith(BOM) else b""
    top: list[bytes] = []
    rest: list[_Record] = []
    seen = 0
    for rec in csv_records(data[len(bom) :]):
        row = next(csv.reader(io.StringIO(rec.decode("utf-8"), newline="")), [])
        blank = not any(c.strip() for c in row)
        if seen < header_rows:
            top.append(rec)
            if not (blank and not seen):
                seen += 1
        else:
            rest.append((rec, [] if blank else row))
    return bom, top, rest


def _by_id(records: list[_Record], i: int) -> dict[str, list[_Record]]:
    out: dict[str, list[_Record]] = {}
    for rec, row in records:
        if row:
            out.setdefault(_cell(row, i).strip(), []).append((rec, row))
    return out


def _cells(records: list[_Record]) -> list[list[str]]:
    return [row for _, row in records]


def _ending(rec: bytes, eol: bytes) -> bytes:
    """`rec` with the line ending `eol`."""
    for end in (b"\r\n", b"\n", b"\r"):
        if rec.endswith(end):
            return rec[: -len(end)] + eol
    return rec + eol


def merge_table(old: bytes, head: bytes, new: bytes, table: TableMerge) -> bytes:
    """`new` with the changes from `old` to `head`, by id. The rows of `new`
    that do not change keep their bytes. Raise `TableConflict`.

    `old` is the commit that the branch started from, `head` the branch, and
    `new` the base branch now. A row that the branch adds goes at the end. A
    row that the branch changes or removes changes in place, when the base
    branch did not change it."""
    n = table.header_rows
    versions = [read_table(v, n) for v in (old, head, new)]
    if any(v.header_rows != versions[0].header_rows for v in versions):
        raise TableConflict([])
    i = _index(versions[0].header, table.id_column)
    bom, top, new_records = _split(new, n)
    before = _by_id(_split(old, n)[2], i)
    after = _by_id(_split(head, n)[2], i)
    now = _by_id(new_records, i)

    conflicts: list[str] = []
    replace: dict[str, list[_Record]] = {}
    append: list[_Record] = []
    for id_ in dict.fromkeys([*after, *before]):
        o = _cells(before.get(id_, []))
        h = _cells(after.get(id_, []))
        if o == h:
            continue
        b = _cells(now.get(id_, []))
        if not o:
            if b:
                conflicts.append(id_)
            else:
                append += after[id_]
        elif b == o:
            replace[id_] = after.get(id_, [])
        elif b != h:
            conflicts.append(id_)
    if conflicts:
        raise TableConflict(conflicts)
    if not replace and not append:
        return new

    eol = b"\r\n" if b"\r\n" in new else b"\n"
    out = [bom, *top]
    done: set[str] = set()
    for rec, row in new_records:
        id_ = _cell(row, i).strip() if row else None
        if id_ is None or id_ not in replace:
            out.append(rec)
        elif id_ not in done:
            done.add(id_)
            out += [_ending(r, eol) for r, _ in replace[id_]]
    if append:
        if not out[-1].endswith((b"\n", b"\r")):
            out[-1] = _ending(out[-1], eol)
        out += [_ending(r, eol) for r, _ in append]
    return b"".join(out)
