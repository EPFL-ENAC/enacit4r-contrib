"""From an upload to the final files of the pull request.

A project gives one function, `prepare(bundle, base, taken) -> Changes`. The
sink calls it after the validator, and before it writes anything. The default,
`merge_tables`, adds the rows to the tables of `.contrib.toml`.
"""

import asyncio
import shutil
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from enacit4r_contrib.bundle import source
from enacit4r_contrib.issues import Issue
from enacit4r_contrib.pipeline import Bundle
from enacit4r_contrib.repo import Blob, Repo, Source, blob_sha
from enacit4r_contrib.tables import (
    TABLES_FILE,
    AddedRows,
    DuplicateIds,
    TableError,
    TableMerge,
    duplicate_id_issues,
    merge_rows,
    read_tables,
    table_ids,
)


class Base(Protocol):
    """The files of the base branch at one commit."""

    sha: str
    paths: Mapping[str, str]  # path -> blob sha
    tables: Sequence[TableMerge]  # `.contrib.toml` at this commit

    async def read(self, path: str) -> bytes:
        """Raise FileNotFoundError."""


@dataclass(frozen=True)
class Taken:
    """The ids in use. Each key `path` is the path of a table."""

    base: Mapping[str, frozenset[str]]
    open: Mapping[int, Mapping[str, AddedRows]]  # pull request -> path -> rows
    own: Mapping[str, AddedRows] = field(default_factory=dict)  # on an edit

    def ids(self, path: str) -> set[str]:
        """All of them: base, open and own. Raise KeyError when `path` is not
        a table, because an empty set gives the number 1 again."""
        out = set(self.base[path])
        for tables in (*self.open.values(), self.own):
            if path in tables:
                out.update(tables[path].ids)
        return out


@dataclass(frozen=True)
class Changes:
    """The final files. `notes` are lines for the body of the pull request."""

    files: Mapping[str, Source]
    deletions: Sequence[str] = ()
    notes: Sequence[str] = ()


Prepare = Callable[[Bundle, Base, Taken], Awaitable[Changes]]


async def base_ids(base: Base) -> dict[str, frozenset[str]]:
    """The ids of each table of `base`: the first argument of `Taken`."""
    return {
        t.path: frozenset(
            await asyncio.to_thread(
                table_ids, await base.read(t.path), t.id_column, t.header_rows
            )
        )
        for t in base.tables
    }


async def merge_tables(bundle: Bundle, base: Base, taken: Taken) -> Changes:
    """The default: the rows at the end of the tables, the files as they are."""
    from enacit4r_contrib.ingest import IngestError  # it imports this module

    tables = [t for t in base.tables if t.path in bundle]
    if not tables:
        names = ", ".join(t.path for t in base.tables)
        raise IngestError(
            "The contribution has no table",
            [Issue(f"The contribution needs one of these files: {names}")],
        )
    files: dict[str, Source] = {}
    issues: list[Issue] = []
    for t in tables:
        rows, old = bundle[t.path], await base.read(t.path)
        try:
            merged, found = await asyncio.to_thread(_merge, old, rows, t, taken)
        except (TableError, UnicodeDecodeError) as e:
            merged, found = b"", [Issue(str(e), file=t.path)]
        files[t.path] = merged
        issues += found
    if issues:
        raise IngestError("The rows can't go in the tables", issues)
    files |= {p: source(bundle, p) for p in bundle if p not in files}
    return Changes(files)


def _merge(
    old: bytes, rows: bytes, t: TableMerge, taken: Taken
) -> tuple[bytes, list[Issue]]:
    """The new table, or the issues with the line of each duplicate."""
    in_base = set(taken.base[t.path])
    # On an edit, the rows of this contribution keep their ids.
    own = set(taken.own[t.path].ids) if t.path in taken.own else set()
    kw = {"file": t.path, "id_column": t.id_column, "header_rows": t.header_rows}
    issues = duplicate_id_issues(rows, in_base, **kw)
    issues += duplicate_id_issues(
        rows,
        taken.ids(t.path) - in_base - own,
        message="Identifier {id} is in a contribution that waits for review",
        **kw,
    )
    if issues:
        return b"", issues
    try:
        merged = merge_rows(
            old,
            rows,
            id_column=t.id_column,
            fill=t.fill,
            fixed=t.fixed,
            header_rows=t.header_rows,
        )
    except DuplicateIds as e:
        return b"", [
            Issue(
                f"Identifier {id_} appears twice",
                file=t.path,
                column=t.id_column,
                value=id_,
            )
            for id_ in e.ids
        ]
    return merged, []


def _tables(data: bytes, paths: Mapping[str, str]) -> list[TableMerge]:
    """The tables of `.contrib.toml`. Each one must be in `paths`."""
    tables = read_tables(data)
    if missing := [t.path for t in tables if t.path not in paths]:
        raise TableError(
            f"{TABLES_FILE} names a table that does not exist: {', '.join(missing)}"
        )
    return tables


class RepoBase:
    """A `Base` on a git host. It keeps in memory the tables that it read, and
    no other file. `read_base` makes it."""

    def __init__(self, repo: Repo, sha: str, paths: Mapping[str, str]) -> None:
        self.repo = repo
        self.sha = sha
        self.paths = paths
        self.tables: Sequence[TableMerge] = ()
        self._read: dict[str, bytes] = {}

    async def read(self, path: str) -> bytes:
        if path in self._read:
            return self._read[path]
        if path not in self.paths:
            raise FileNotFoundError(path)
        data = await self.repo.get_blob(self.paths[path])
        if any(t.path == path for t in self.tables):
            self._read[path] = data
        return data


async def read_base(
    repo: Repo, sha: str, *, fallback: Sequence[TableMerge] | None = None
) -> RepoBase:
    """The files at the commit `sha`, with the tables of its `.contrib.toml`.

    Raise `TableError` when this file is missing or not good. `fallback` is for
    the start of an old contribution: the tables to use when the commit has no
    `.contrib.toml`. Then a table that does not exist is not an error."""
    base = RepoBase(repo, sha, await repo.tree(sha))
    if TABLES_FILE in base.paths:
        data = await base.read(TABLES_FILE)
        strict = fallback is None
        base.tables = _tables(data, base.paths) if strict else read_tables(data)
    elif fallback is not None:
        base.tables = fallback
    else:
        raise TableError(f"The base branch has no {TABLES_FILE}")
    return base


class _FolderPaths(Mapping[str, str]):
    """The files of a folder now. The sha is computed only when asked."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def __getitem__(self, path: str) -> str:
        if path not in self:
            raise KeyError(path)
        return blob_sha((self.folder / path).read_bytes())

    def __contains__(self, path: object) -> bool:
        return isinstance(path, str) and (self.folder / path).is_file()

    def __iter__(self) -> Iterator[str]:
        for p in sorted(self.folder.rglob("*")):
            path = p.relative_to(self.folder)
            if p.is_file() and path.parts[0] != ".git":
                yield path.as_posix()

    def __len__(self) -> int:
        return sum(1 for _ in self)


class FolderBase:
    """A `Base` on a checkout, for tests. `sha` is empty. The folder has a
    `.contrib.toml` too."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.sha = ""
        self.paths: Mapping[str, str] = _FolderPaths(self.folder)
        if TABLES_FILE not in self.paths:
            raise TableError(f"{self.folder} has no {TABLES_FILE}")
        data = (self.folder / TABLES_FILE).read_bytes()
        self.tables: Sequence[TableMerge] = _tables(data, self.paths)

    async def read(self, path: str) -> bytes:
        if path not in self.paths:
            raise FileNotFoundError(path)
        return (self.folder / path).read_bytes()

    def write(self, changes: Changes) -> None:
        """Write the files in the folder, and remove the deletions."""
        for path, content in changes.files.items():
            target = self.folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, Blob):
                old = next(p for p, sha in self.paths.items() if sha == content.sha)
                content = self.folder / old
            if isinstance(content, bytes):
                target.write_bytes(content)
            elif content != target:
                shutil.copyfile(content, target)
        for path in changes.deletions:
            (self.folder / path).unlink()
