"""Read the open contributions of a repository, for a curation page."""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass

from enacit4r_contrib.pipeline import Person
from enacit4r_contrib.prepare import Base, RepoBase, read_base
from enacit4r_contrib.repo import Contribution, PullFile, PullInfo, Repo
from enacit4r_contrib.tables import TABLES_FILE, AddedRows, TableError, added_rows
from enacit4r_contrib.trailers import (
    SUBMITTED_BY,
    SUBMITTER_ID,
    parse_trailers,
    split_address,
)

MAX_IN_FLIGHT = 8


class NotAContribution(Exception):
    """Closed, from a fork, or with a branch that the library did not make. The
    router answers 404."""


class NotAllowed(Exception):
    """Not the owner and not a curator. The router answers 403."""


@dataclass(frozen=True)
class ContributionDetail:
    """One contribution, read from its pull request."""

    contribution: Contribution
    tables: dict[str, AddedRows]  # path -> rows, only the tables that changed
    files: list[PullFile]  # the other files


async def open_contributions(
    repo: Repo,
    base: str | None = None,
    *,
    branch_prefix: str = "contrib/",
    limit: int = 100,
) -> list[Contribution]:
    """The open pull requests whose head branch starts with `branch_prefix`,
    each with the trailers of its first commit that has a `Submitted-by`.

    A pull request from a fork is left out: its author can write each trailer
    that they want."""
    pulls = await repo.open_pulls(base, limit=limit)
    pulls = [p for p in pulls if p.head_ref.startswith(branch_prefix) and not p.fork]
    slots = asyncio.Semaphore(MAX_IN_FLIGHT)

    async def one(pull: PullInfo) -> Contribution:
        async with slots:
            return await read_submitter(repo, pull)

    return list(await asyncio.gather(*(one(p) for p in pulls)))


async def read_submitter(repo: Repo, pull: PullInfo) -> Contribution:
    """`pull` with its submitter. Only the first commit with a `Submitted-by`
    counts, so a later commit can't take the contribution."""
    trailers: dict[str, list[str]] = {}
    for c in await repo.pull_commits(pull.number):
        parsed = parse_trailers(c.message)
        if parsed.get(SUBMITTED_BY):
            trailers = parsed
            break
    name, email = split_address(trailers[SUBMITTED_BY][0]) if trailers else ("", "")
    id_ = trailers.get(SUBMITTER_ID, [""])[0]
    return Contribution(pull, trailers, name, email, id_)


async def get_contribution(
    repo: Repo, number: int, *, base: str, branch_prefix: str = "contrib/"
) -> Contribution:
    """One open contribution into `base`. Raise `NotAContribution`."""
    try:
        pull = await repo.get_pull(number)
    except LookupError as e:
        raise NotAContribution(f"There is no pull request #{number}") from e
    if (
        pull.state != "open"
        or pull.fork
        or not pull.head_ref.startswith(branch_prefix)
        or pull.base_ref != base
    ):
        raise NotAContribution(f"Pull request #{number} is not an open contribution")
    return await read_submitter(repo, pull)


async def read_contribution(
    repo: Repo, number: int, *, base: str, branch_prefix: str = "contrib/"
) -> ContributionDetail:
    """The rows, the files and the submitter of one open contribution. Raise
    `NotAContribution`."""
    found = await get_contribution(repo, number, base=base, branch_prefix=branch_prefix)
    return await read_detail(repo, found, base=base)


def is_owner(contribution: Contribution, person: Person) -> bool:
    """The `Submitter-id`, or the addresses when the contribution has no id.

    An id that does not match never falls back to the address."""
    if contribution.submitter_id:
        return contribution.submitter_id == person.id
    email = contribution.submitter_email.strip().lower()
    mine = {e.strip().lower() for e in (person.email, *person.other_emails)}
    return bool(email) and email in mine


async def read_start(repo: Repo, base: str, head: str) -> RepoBase:
    """The commit that the branch `head` started from, with its tables. A
    contribution older than `.contrib.toml` takes the one of the head of
    `base`."""
    start = await repo.merge_base(base, head)
    # No fallback yet: the head of `base` is read only when it is needed.
    old = await read_base(repo, start, fallback=())
    if TABLES_FILE not in old.paths:
        old.tables = (await read_base(repo, await repo.head(base))).tables
    return old


async def added_tables(
    repo: Repo,
    pull: PullInfo,
    old: Base,
    *,
    paths: Mapping[str, str] | None = None,
) -> dict[str, AddedRows]:
    """The rows that the head of `pull` adds to each table of `old`, the commit
    that it started from. `paths` is the tree of the head, when it was read."""
    if paths is None:
        paths = await repo.tree(pull.head_sha)
    out = {}
    for t in old.tables:
        before, after = old.paths.get(t.path), paths.get(t.path)
        if before is None or after is None or before == after:
            continue
        head = await repo.get_blob(after)
        try:
            out[t.path] = added_rows(head, await old.read(t.path), t)
        except (TableError, UnicodeDecodeError) as e:
            # Without its ids, the next number can be one of them.
            raise TableError(
                f"Can't read {t.path} in pull request #{pull.number}: {e}"
            ) from e
    return out


def added_files(old: Base, paths: Mapping[str, str]) -> list[PullFile]:
    """The files of the tree `paths` that `old` does not have, or has with
    another content. The tables are left out."""
    tables = {t.path for t in old.tables}
    return [
        PullFile(path, "modified" if path in old.paths else "added", sha)
        for path, sha in sorted(paths.items())
        if path not in tables and old.paths.get(path) != sha
    ]


async def read_detail(
    repo: Repo, contribution: Contribution, *, base: str
) -> ContributionDetail:
    """The rows and the files of a contribution, against the commit that it
    started from. After a refresh, this is the new head of `base`."""
    pull = contribution.pull
    old = await read_start(repo, base, pull.head_sha)
    paths = await repo.tree(pull.head_sha)
    tables = await added_tables(repo, pull, old, paths=paths)
    return ContributionDetail(contribution, tables, added_files(old, paths))
