"""A sink that submits each contribution as one pull request on the data repository.

The project gives `prepare`, which makes the final files. The sink checks them,
then writes them in one branch, one commit and one pull request. It asks the git
host only through the protocol `Repo`.
"""

import asyncio
import fnmatch
import logging
import re
import secrets
import time
import unicodedata
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from enacit4r_contrib.bundle import BundleError, keep_file, safe_path
from enacit4r_contrib.contributions import (
    MAX_IN_FLIGHT,
    NotAllowed,
    added_files,
    added_tables,
    get_contribution,
    is_owner,
    read_start,
    read_submitter,
)
from enacit4r_contrib.ingest import IngestError
from enacit4r_contrib.issues import Issue, Report
from enacit4r_contrib.pipeline import Bundle, Contributor, Person, Receipt, Refused
from enacit4r_contrib.prepare import (
    Base,
    Changes,
    Prepare,
    RepoBase,
    Taken,
    base_ids,
    merge_tables,
    read_base,
)
from enacit4r_contrib.repo import (
    Blob,
    BranchExists,
    BranchMoved,
    PullInfo,
    PullRef,
    Repo,
    Source,
)
from enacit4r_contrib.tables import (
    TABLES_FILE,
    AddedRows,
    TableError,
    TableMerge,
    added_rows,
    read_table,
)
from enacit4r_contrib.trailers import (
    REFRESHED_FROM,
    address,
    build_commit_message,
    format_trailers,
    parse_trailers,
)

if TYPE_CHECKING:
    from enacit4r_contrib.lfs import LfsStore

log = logging.getLogger(__name__)

_MENTION = re.compile(r"(?<![A-Za-z0-9_.])@")

MAX_PULLS = 10_000
"""A missing pull request gives an id twice, so the sink reads the full list."""
RECENT_SECONDS = 60
"""How long the list of the host can miss a pull request that we opened."""
EDITED_BY = "Edited-by"
"""The trailer of an edit by a person who is not the owner."""
FILES_MARKER = "<!-- enacit4r-contrib: files -->"
"""In the body of a pull request, an edit writes again all that follows this line."""


@dataclass(frozen=True)
class PullReceipt(Receipt):
    number: int
    head_sha: str  # give it back to the next edit


def slug(value: str) -> str:
    ascii_ = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    cut = re.sub(r"[^a-z0-9]+", "-", ascii_.lower()).strip("-")[:40].strip("-")
    return cut or "contribution"


def _line(value: str) -> str:
    """One line: a text from a stranger never starts a line of the body, where
    some hosts run a command (`/merge`)."""
    return " ".join(value.split())


def _notes(notes: Sequence[str]) -> list[str]:
    return ["", "## Notes", "", *(f"- {_line(n)}" for n in notes)] if notes else []


def build_pr_body(
    contributor: Contributor,
    paths: Sequence[str],
    report: Report,
    notes: Sequence[str] = (),
) -> str:
    """The part on the contributor, then `FILES_MARKER`, then the files, the
    warnings and the notes. An edit changes only the part after the marker."""
    c = contributor
    lines = [
        "## Contributor",
        "",
        f"- Name: {c.name}",
        f"- Email: {c.email}",
        f"- Institution: {c.institution}",
    ]
    if c.orcid:
        lines.append(f"- ORCID: {c.orcid}")
    if c.note:
        lines += ["", *(f"> {line}" for line in c.note.splitlines())]
    return _quiet("\n".join([*lines, "", _files_part(paths, report, notes)]))


def _files_part(paths: Sequence[str], report: Report, notes: Sequence[str]) -> str:
    lines = [
        FILES_MARKER,
        "",
        f"<details><summary>Files ({len(paths)})</summary>",
        "",
        *(f"- `{_line(p)}`" for p in paths),
        "",
        "</details>",
    ]
    warnings = [i for i in report.issues if i.severity == "warning"]
    if warnings:
        lines += ["", "## Warnings", ""]
        for w in warnings:
            where = ", ".join(
                f"{label} {value}"
                for label, value in (
                    ("file", w.file),
                    ("row", w.row),
                    ("column", w.column),
                )
                if value is not None
            )
            lines.append(_line(f"- {w.message}" + (f" ({where})" if where else "")))
    lines += [*_notes(notes), "", "Checked by enacit4r-contrib"]
    return "\n".join(lines)


def _edited_body(
    old: str, paths: Sequence[str], report: Report, notes: Sequence[str]
) -> str:
    """`old` with a new part after `FILES_MARKER`. With no marker, the new part
    goes at the end."""
    kept, found, _ = old.partition(FILES_MARKER)
    top = kept if found else old.rstrip() + "\n\n"
    return top + _quiet(_files_part(paths, report, notes))


def _quiet(body: str) -> str:
    """A zero-width space after a word-initial "@" stops the host from pinging
    anyone."""
    return _MENTION.sub("@\u200b", body)


def _parents(path: str) -> list[str]:
    """The folders of `path`: `a/b/c.csv` gives `a` and `a/b`."""
    parts = path.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


def _table_issues(
    t: TableMerge, old: bytes, new: bytes, taken: Taken, *, adding: bool
) -> list[Issue]:
    """What is wrong in the version `new` of a table. `adding`: raise when a row
    of the base changed, because this is a bug of the project."""
    before, after = read_table(old, t.header_rows), read_table(new, t.header_rows)
    if after.header_rows != before.header_rows:
        extra = [c for c in after.header if c not in before.header]
        detail = f": {', '.join(extra)} not in the table" if extra else ""
        return [Issue(f"The header rows are not the ones of the table{detail}", t.path)]
    added = added_rows(new, old, t)
    if adding and added.changed:
        raise TableError(
            f"prepare changed rows of {t.path}: {', '.join(added.changed)}"
        )
    in_base = taken.base[t.path]
    own = taken.own.get(t.path)
    # On an edit, the rows of this contribution keep their ids.
    in_use = taken.ids(t.path) - set(own.ids if own else ())
    issues, seen = [], set()
    for id_ in added.ids:
        if not id_:
            message = f"A new row has an empty {t.id_column!r}"
        elif id_ in in_base:
            message = f"Identifier {id_} already exists in the data repository"
        elif id_ in in_use:
            message = f"Identifier {id_} is in a contribution that waits for review"
        elif id_ in seen:
            message = f"Identifier {id_} appears twice"
        else:
            seen.add(id_)
            continue
        issues.append(Issue(message, t.path, column=t.id_column, value=id_))
    return issues


def _name(person: Person) -> str:
    return _line(person.name) or person.id


def _editor(person: Person) -> str:
    """`Name <address>`, or the name alone when there is no address."""
    return address(_name(person), person.email) if person.email else _name(person)


def _own(
    own: Mapping[str, AddedRows],
    base: Mapping[str, frozenset[str]],
    older: Sequence[Mapping[str, AddedRows]],
) -> dict[str, AddedRows]:
    """The rows of the contribution, without an id that the base branch or an
    older open contribution has. So `prepare` gives a new one to such a row."""
    out = {}
    for path, rows in own.items():
        used = set(base.get(path, ())).union(*(o[path].ids for o in older if path in o))
        keep = [i for i, id_ in enumerate(rows.ids) if id_ not in used]
        out[path] = AddedRows(
            rows.header,
            [rows.ids[i] for i in keep],
            [rows.rows[i] for i in keep],
            rows.changed,
        )
    return out


class PullRequestSink:
    """Submits a contribution as one branch, one commit and one pull request.

    prepare: makes the final files. The default adds the rows to the tables.
    protected: patterns of paths that `submit`, `update` and `propose` refuse,
    in any case. A path with a part that starts with a dot is always refused.
    reviewers: logins of the host, or an async function that gives them.
    lfs: where the files that match its patterns go.

    Run one process: the lock that keeps two uploads from the same number, and
    the list of the last pull requests, live in its memory."""

    def __init__(
        self,
        repo: Repo,
        *,
        base: str,
        prepare: Prepare = merge_tables,
        protected: Sequence[str] = (),
        branch_prefix: str = "contrib/",
        reviewers: Sequence[str] | Callable[[], Awaitable[Sequence[str]]] = (),
        title: str = "Data contribution",
        today: Callable[[], date] = date.today,
        lfs: "LfsStore | None" = None,
    ) -> None:
        self.repo = repo
        self.base = base
        self.prepare = prepare
        self.protected = [p.lower() for p in protected]
        self.branch_prefix = branch_prefix
        self.reviewers = reviewers
        self.title = title
        self.today = today
        self.lfs = lfs
        self._lock = asyncio.Lock()
        # The rows of each open contribution, by its head sha and the blob sha of
        # `.contrib.toml`: a new commit or a new list of tables makes a new entry.
        self._rows: dict[tuple[str, str], dict[str, AddedRows]] = {}
        self._owners: dict[str, str] = {}  # head sha -> `Submitter-id`
        self._recent: dict[int, float] = {}  # pull request -> when we opened it

    async def submit(
        self,
        bundle: Bundle,
        contributor: Contributor,
        report: Report,
        *,
        person: Person | None = None,
    ) -> PullReceipt:
        """Raise `Refused` when the files can't go in the data repository."""
        c = contributor
        id_ = f"{self.today():%Y-%m-%d}-{slug(c.name)}-{secrets.token_hex(3)}"
        branch = self.branch_prefix + id_
        async with self._lock:
            base, changes = await self._changes(
                lambda base, taken: self.prepare(bundle, base, taken), adding=True
            )
            files = await self._stored(changes.files, base)
            message = build_commit_message(
                f"{self.title} from {c.name}", c, person=person
            )
            try:
                sha = await self.repo.create_branch_commit(
                    branch, self.base, files, message, start=base.sha
                )
            except BranchExists:
                raise  # not our branch
            except Exception:
                await self._drop(branch)
                raise
            pull = await self._open_pull(
                branch,
                f"{self.title}: {c.name} ({c.institution})",
                build_pr_body(c, list(bundle), report, changes.notes),
            )
            self._recent[pull.number] = time.monotonic()
        await self._ask_reviewers(pull.number)
        return PullReceipt(id_, pull.url, pull.number, sha)

    async def update(
        self,
        number: int,
        head_sha: str,
        bundle: Bundle,
        person: Person,
        *,
        check: Callable[[Bundle], Awaitable[Report]],
        keep: Mapping[str, str] | None = None,
    ) -> tuple[Report, PullReceipt | None]:
        """Add one commit to an open contribution, from a new upload.

        head_sha: the head of the branch that the person saw. keep: the files of
        the pull request that stay, path in the upload -> path in the pull
        request. `check` runs when the kept files are in the bundle. No receipt
        when its report has errors. Raise `NotAContribution`, `NotAllowed`,
        `BranchMoved` or `Refused`."""
        found = await get_contribution(
            self.repo, number, base=self.base, branch_prefix=self.branch_prefix
        )
        pull, owner = found.pull, is_owner(found, person)
        if not (person.curator or (owner and person.contributor)):
            raise NotAllowed("Only the owner or a curator can edit this contribution")
        if head_sha != pull.head_sha:
            raise await self._moved(number, pull.head_ref, head_sha, pull.head_sha)
        # `prepare` gets the commit that the branch started from, so the rows of
        # other people are not in the diff. An edit also works with a conflict.
        old = await read_start(self.repo, self.base, head_sha)
        head = await self.repo.tree(head_sha)
        added = {f.path: f.sha for f in added_files(old, head) if f.status == "added"}
        if keep:
            bundle = await self._keep(bundle, keep, added)
        report = await check(bundle)
        if not report.valid:
            return report, None
        async with self._lock:
            tip, ids, open_rows = await self._read(leave_out=number)
            own = await added_tables(self.repo, pull, old, paths=head)
            if changed := [(p, r.changed) for p, r in own.items() if r.changed]:
                raise Refused(
                    Issue(
                        "Rows of the table changed on the branch: "
                        f"{', '.join(c)}. Finish this contribution on the git host",
                        p,
                    )
                    for p, c in changed
                )
            # A table that left `.contrib.toml` since the start has no ids here.
            ids = {t.path: frozenset() for t in old.tables} | ids
            older = [rows for n, rows in open_rows.items() if n < number]
            taken = Taken(ids, open_rows, _own(own, ids, older))
            changes = await self._make(
                lambda base, taken: self.prepare(bundle, base, taken), old, taken
            )
            issues = await self._check(changes, old, taken, adding=True)
            for path in changes.files:
                # The same rule as `submit`: no file of the base branch.
                if path not in head and path in tip.paths and path not in ids:
                    message = "This file already exists in the data repository"
                    issues.append(Issue(message, path))
            if issues:
                raise Refused(issues)
            files = dict(changes.files)
            for t in old.tables:
                # A table that `prepare` does not give anymore gets back its rows.
                was = old.paths.get(t.path)
                if t.path not in files and was and head.get(t.path) not in (was, None):
                    files[t.path] = Blob(was)
            files = await self._stored(files, old)
            gone = [p for p in added if p not in files]
            message = format_trailers(
                f"{self.title}: edit by {_name(person)}",
                [
                    *((k, v) for k, values in found.trailers.items() for v in values),
                    *([] if owner else [(EDITED_BY, _editor(person))]),
                ],
            )
            try:
                sha = await self.repo.commit_on_branch(
                    pull.head_ref, head_sha, files, message, deletions=gone, known=head
                )
            except BranchMoved as e:
                now = ""
                try:
                    now = await self.repo.head(pull.head_ref)
                except Exception:
                    log.exception("could not read the head of %s", pull.head_ref)
                raise await self._moved(number, e.branch, head_sha, now) from e
        try:
            body = _edited_body(pull.body, list(bundle), report, changes.notes)
            await self.repo.update_pull_body(number, body)
        except Exception:
            log.exception("could not write the body of #%s", number)
        id_ = pull.head_ref.removeprefix(self.branch_prefix)
        return report, PullReceipt(id_, pull.url, number, sha)

    async def _moved(
        self, number: int, branch: str, seen: str, now: str
    ) -> BranchMoved:
        """The error of an edit that started from `seen`, when the head of the
        branch is `now`. The reason is "refreshed" when each commit since `seen`
        is a refresh: the rows of the person did not change."""
        reason = "edited"
        try:
            commits = await self.repo.pull_commits(number)
            shas = [c.sha for c in commits]
            if seen in shas:
                since = commits[shas.index(seen) + 1 :]
                if since and all(
                    parse_trailers(c.message).get(REFRESHED_FROM) for c in since
                ):
                    reason = "refreshed"
        except Exception:
            log.exception("could not read the commits of #%s", number)
        return BranchMoved(branch, reason=reason, head_sha=now)

    async def _keep(
        self, bundle: Bundle, keep: Mapping[str, str], added: Mapping[str, str]
    ) -> Bundle:
        """`bundle` with each kept file. Raise `Refused` when one can't stay."""
        issues = []
        for left, right in keep.items():
            if not isinstance(left, str) or not self._safe(left):
                issues.append(Issue("This path is not valid", str(left)))
            elif right not in added:
                message = "This file is not one that the contribution adds"
                issues.append(Issue(message, left, value=str(right)))
            elif left in bundle:
                issues.append(
                    Issue("This file is sent and kept at the same time", left)
                )
        if issues:
            raise Refused(issues)
        for left, right in keep.items():
            blob = Blob(added[right])
            bundle = keep_file(bundle, left, await self.repo.get_blob(blob.sha), blob)
        return bundle

    async def propose(
        self,
        branch: str,
        make: Callable[[Base, Taken], Awaitable[Changes]],
        *,
        title: str,
        body: str = "",
    ) -> PullReceipt:
        """A pull request that is not a contribution, like a withdrawal. It can
        change rows of the base and delete files. Raise `Refused` for a protected
        path or when the branch exists, and ValueError when `branch` starts with
        `branch_prefix`."""
        if branch.startswith(self.branch_prefix):
            raise ValueError(f"{self.branch_prefix!r} is for the contributions")
        async with self._lock:
            base, changes = await self._changes(make, adding=False)
            files = await self._stored(changes.files, base)
            # The name is not random. After another error, the branch can be the
            # one of an open pull request, so nothing deletes it here.
            try:
                sha = await self.repo.create_branch_commit(
                    branch,
                    self.base,
                    files,
                    _line(title),
                    deletions=changes.deletions,
                    start=base.sha,
                )
            except BranchExists as e:
                message = (
                    f"The branch {branch} exists. The same request is open, "
                    "or nobody deleted the branch after the merge"
                )
                raise Refused([Issue(message)]) from e
            quote = [f"> {line}".rstrip() for line in body.splitlines()]
            text = "\n".join([*quote, *_notes(changes.notes)]).strip()
            pull = await self._open_pull(branch, _line(title), _quiet(text))
        await self._ask_reviewers(pull.number)
        return PullReceipt(branch, pull.url, pull.number, sha)

    async def open_count(self, person_id: str | None = None) -> int:
        """The open contributions into each base branch, or only the ones with
        the `Submitter-id` `person_id`."""
        pulls = await self._open_pulls()
        if person_id is None:
            return len(pulls)
        slots = asyncio.Semaphore(MAX_IN_FLIGHT)

        async def owner(pull: PullInfo) -> str:
            if pull.head_sha in self._owners:
                return self._owners[pull.head_sha]
            async with slots:
                return (await read_submitter(self.repo, pull)).submitter_id

        owners = await asyncio.gather(*(owner(p) for p in pulls))
        shas = (p.head_sha for p in pulls)
        self._owners = dict(zip(shas, owners, strict=True))
        return owners.count(person_id)

    async def _changes(
        self, make: Callable[[Base, Taken], Awaitable[Changes]], *, adding: bool
    ) -> tuple[RepoBase, Changes]:
        """Read the repository, call `make` and check what it gives."""
        base, ids, open_rows = await self._read()
        taken = Taken(ids, open_rows)
        changes = await self._make(make, base, taken)
        if issues := await self._check(changes, base, taken, adding=adding):
            raise Refused(issues)
        return base, changes

    async def _read(
        self, *, leave_out: int | None = None
    ) -> tuple[RepoBase, dict[str, frozenset[str]], dict[int, dict[str, AddedRows]]]:
        """The head of the base branch, its ids, and the rows of each open
        contribution but `leave_out`."""
        pulls = await self._open_pulls(self.base)
        pulls = [p for p in pulls if p.number != leave_out]
        # The head comes after the list. In the other order, a contribution that
        # is merged between the two is in neither, and its number is given again.
        base = await read_base(self.repo, await self.repo.head(self.base))
        return base, await base_ids(base), await self._open_rows(pulls, base)

    @staticmethod
    async def _make(
        make: Callable[[Base, Taken], Awaitable[Changes]], base: Base, taken: Taken
    ) -> Changes:
        try:
            return await make(base, taken)
        except IngestError as e:
            raise Refused(e.issues or [Issue(e.message)]) from e

    async def _check(
        self, changes: Changes, base: Base, taken: Taken, *, adding: bool
    ) -> list[Issue]:
        """What is wrong in `changes`. Raise `Refused` for a path that the sink
        never writes, before it reads a table."""
        if adding and changes.deletions:
            raise ValueError("prepare can't delete a file in a contribution")
        if not changes.files and not changes.deletions:
            raise ValueError("there is no change to write")
        if issues := self._path_issues(changes, base, adding=adding):
            raise Refused(issues)
        for t in base.tables:
            if t.path in changes.files:
                old = await base.read(t.path)
                new = await self._bytes(changes.files[t.path])
                issues += await asyncio.to_thread(
                    _table_issues, t, old, new, taken, adding=adding
                )
        return issues

    def _path_issues(
        self, changes: Changes, base: Base, *, adding: bool
    ) -> list[Issue]:
        """One issue per path that the sink does not write."""
        tables = {t.path for t in base.tables}
        folders = {f for p in (*base.paths, *changes.files) for f in _parents(p)}
        issues = []
        for path in dict.fromkeys((*changes.files, *changes.deletions)):
            if not self._writable(path):
                message = "This path is protected"
            elif path not in changes.files:
                continue
            elif adding and path in base.paths and path not in tables:
                message = "This file already exists in the data repository"
            elif path in folders or any(f in base.paths for f in _parents(path)):
                message = "A folder and a file have the same path"
            else:
                continue
            issues.append(Issue(message, path))
        return issues

    @staticmethod
    def _safe(path: str) -> bool:
        try:
            return safe_path(path) == path
        except BundleError:
            return False

    def _writable(self, path: str) -> bool:
        if not self._safe(path):
            return False
        if any(part.startswith(".") for part in path.split("/")):
            return False
        return not any(fnmatch.fnmatchcase(path.lower(), p) for p in self.protected)

    async def _open_pulls(self, base: str | None = None) -> list[PullInfo]:
        """The open contributions, also the ones that the list misses because
        they are too new."""
        pulls = await self.repo.open_pulls(base, limit=MAX_PULLS)
        now = time.monotonic()
        self._recent = {
            n: t for n, t in self._recent.items() if now - t < RECENT_SECONDS
        }
        for number in sorted(self._recent.keys() - {p.number for p in pulls}):
            pull = await self.repo.get_pull(number)
            # Else it is merged, closed, or on another base branch now.
            if pull.state == "open" and base in (None, pull.base_ref):
                pulls.append(pull)
        return [
            p for p in pulls if p.head_ref.startswith(self.branch_prefix) and not p.fork
        ]

    async def _open_rows(
        self, pulls: Sequence[PullInfo], base: RepoBase
    ) -> dict[int, dict[str, AddedRows]]:
        """The rows that each contribution adds, the oldest first."""
        tables_sha = base.paths[TABLES_FILE]
        keys = {p.number: (p.head_sha, tables_sha) for p in pulls}
        new = [p for p in pulls if keys[p.number] not in self._rows]
        slots = asyncio.Semaphore(MAX_IN_FLIGHT)

        async def start(pull: PullInfo) -> str:
            async with slots:
                return await self.repo.merge_base(base.sha, pull.head_sha)

        async def read_start(sha: str) -> RepoBase:
            async with slots:
                return await read_base(self.repo, sha, fallback=base.tables)

        async def read_rows(pull: PullInfo, old: RepoBase) -> dict[str, AddedRows]:
            async with slots:
                return await added_tables(self.repo, pull, old)

        starts = await asyncio.gather(*(start(p) for p in new))
        shas = list(dict.fromkeys(starts))
        olds = dict(
            zip(shas, await asyncio.gather(*map(read_start, shas)), strict=True)
        )
        found = await asyncio.gather(
            *(read_rows(p, olds[sha]) for p, sha in zip(new, starts, strict=True))
        )
        known = {**self._rows, **{keys[p.number]: r for p, r in zip(new, found)}}
        self._rows = {key: known[key] for key in keys.values()}
        return {number: known[keys[number]] for number in sorted(keys)}

    async def _bytes(self, content: Source) -> bytes:
        if isinstance(content, Blob):
            return await self.repo.get_blob(content.sha)
        return content.read_bytes() if isinstance(content, Path) else content

    async def _stored(
        self, files: Mapping[str, Source], base: Base
    ) -> Mapping[str, Source]:
        """`files` with a pointer in place of each file that goes to LFS."""
        if self.lfs is None:
            return files
        from enacit4r_contrib.lfs import tracked  # it needs an extra

        for t in base.tables:
            if tracked(t.path, self.lfs.patterns):
                raise TableError(f"The table {t.path} can't be in Git LFS")
        large = {
            p: content
            for p, content in files.items()
            if not isinstance(content, Blob) and tracked(p, self.lfs.patterns)
        }
        return {**files, **await self.lfs.store(large)} if large else files

    async def _open_pull(self, branch: str, title: str, body: str) -> PullRef:
        """Open the pull request of the branch that we just made."""
        try:
            return await self.repo.open_pull(branch, self.base, title, body)
        except Exception:
            await self._drop(branch)
            raise

    async def _drop(self, branch: str) -> None:
        try:
            await self.repo.delete_branch(branch)
        except Exception:
            log.exception("could not delete branch %s", branch)

    async def _ask_reviewers(self, number: int) -> None:
        try:
            ask = self.reviewers
            logins = list(await ask() if callable(ask) else ask)
            if logins:
                await self.repo.request_reviewers(number, logins)
        except Exception:
            log.exception("could not request reviewers on #%s", number)
