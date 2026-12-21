"""The refresh of the open contributions.

Each contribution adds its rows at the end of the same table. So after a merge,
git sees a conflict on all the others. A refresh adds a merge commit to the
branch: the files of the base branch, with the changes of the contribution.
Rows are merged by id.

    python -m enacit4r_contrib.refresh \\
      --host enacit4r_contrib.github:GitHubRepo \\
      --repo EPFL-ENAC/my-data --base main --number 42

Without `--number`, it refreshes all of them. The token is in `CONTRIB_TOKEN`.
The functions use only the protocol `Repo`.
"""

import asyncio
import sys
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Literal

from enacit4r_contrib.command import open_repo, parser
from enacit4r_contrib.contributions import NotAContribution
from enacit4r_contrib.issues import Issue
from enacit4r_contrib.prepare import RepoBase, read_base
from enacit4r_contrib.repo import Blob, BranchMoved, PullInfo, Repo, Source
from enacit4r_contrib.sinks import MAX_PULLS, _line, _quiet
from enacit4r_contrib.tables import (
    TABLES_FILE,
    TableConflict,
    TableError,
    merge_table,
)
from enacit4r_contrib.trailers import REFRESHED_FROM, format_trailers

PREFIXES = ("contrib/", "withdraw/")
"""The branches that the library makes: the contributions and the withdrawals."""
TRIES = 3
"""How many times a refresh starts again when someone moves the branch."""
MARKER = "<!-- enacit4r-contrib: refresh conflict -->"
"""The first line of the comment on a conflict."""


@dataclass(frozen=True)
class Refreshed:
    """What a refresh did to one pull request.

    outcome: "current" (nothing to do), "refreshed" (a new merge commit),
    "conflict" (nothing written, the issues say why) or "moved" (someone moved
    the branch each time). head_sha: the head of the branch after it."""

    number: int
    outcome: Literal["current", "refreshed", "conflict", "moved"]
    head_sha: str
    issues: Sequence[Issue] = ()


def _ours(pull: PullInfo, base: str, prefixes: Sequence[str]) -> bool:
    return (
        pull.state == "open"
        and not pull.fork
        and pull.base_ref == base
        and pull.head_ref.startswith(tuple(prefixes))
    )


async def refresh_one(
    repo: Repo, number: int, *, base: str, prefixes: Sequence[str] = PREFIXES
) -> Refreshed:
    """Refresh one pull request into `base`. Raise `NotAContribution` when it
    is closed, from a fork, or with a branch that has none of `prefixes`."""
    try:
        pull = await repo.get_pull(number)
    except LookupError as e:
        raise NotAContribution(f"There is no pull request #{number}") from e
    if not _ours(pull, base, prefixes):
        raise NotAContribution(f"Pull request #{number} is not an open contribution")
    return await _refresh(repo, pull, base, None)


async def refresh_all(
    repo: Repo, *, base: str, prefixes: Sequence[str] = PREFIXES
) -> list[Refreshed]:
    """`refresh_one` for each open pull request into `base`, the oldest first.
    An error of the host stops the pass: the next pass does the rest."""
    return [r async for r in _pass(repo, base, prefixes)]


async def _pass(
    repo: Repo, base: str, prefixes: Sequence[str]
) -> AsyncIterator[Refreshed]:
    pulls = await repo.open_pulls(base, limit=MAX_PULLS)
    pulls = sorted((p for p in pulls if _ours(p, base, prefixes)), key=_number)
    if not pulls:
        return
    tip = await read_base(repo, await repo.head(base))
    for pull in pulls:
        yield await _refresh(repo, pull, base, tip)


def _number(pull: PullInfo) -> int:
    return pull.number


async def _refresh(
    repo: Repo, pull: PullInfo, base: str, tip: RepoBase | None
) -> Refreshed:
    """Refresh `pull` on `tip`, the head of the base branch. Start again from
    the new head when someone moves the branch."""
    for _ in range(TRIES):
        if tip is None:
            tip = await read_base(repo, await repo.head(base))
        try:
            return await _one(repo, pull, base, tip)
        except BranchMoved:
            pull = await repo.get_pull(pull.number)
            if pull.state != "open":
                break
            tip = None  # the base branch can have moved too
    return Refreshed(pull.number, "moved", pull.head_sha)


async def _one(repo: Repo, pull: PullInfo, base: str, tip: RepoBase) -> Refreshed:
    head_sha = pull.head_sha
    start = await repo.merge_base(tip.sha, head_sha)
    if start == tip.sha:
        return Refreshed(pull.number, "current", head_sha)
    # A branch older than `.contrib.toml` takes the tables of the base branch.
    old = await read_base(repo, start, fallback=tip.tables)
    head = await repo.tree(head_sha)
    changed = sorted(
        p for p in head.keys() | old.paths.keys() if head.get(p) != old.paths.get(p)
    )
    # If the base branch did not change a file of the branch, git sees no
    # conflict.
    if all(tip.paths.get(p) == old.paths.get(p) for p in changed):
        return Refreshed(pull.number, "current", head_sha)

    tables = {t.path: t for t in old.tables}
    now = {t.path: t for t in tip.tables}
    files: dict[str, Source] = {}
    deletions: list[str] = []
    issues: list[Issue] = []
    for path in changed:
        was, mine, theirs = old.paths.get(path), head.get(path), tip.paths.get(path)
        if theirs == was:
            if mine is None:
                deletions.append(path)
            else:
                files[path] = Blob(mine)
        elif theirs == mine:
            continue
        elif path not in tables or None in (was, mine, theirs):
            issues.append(Issue("The base branch changed this file too", path))
        elif now.get(path) != tables[path]:
            message = f"The entry of this table changed in {TABLES_FILE}"
            issues.append(Issue(message, path))
        else:
            t = tables[path]
            try:
                files[path] = await asyncio.to_thread(
                    merge_table,
                    await old.read(path),
                    await repo.get_blob(mine),
                    await tip.read(path),
                    t,
                )
            except TableConflict as e:
                issues += [
                    Issue(
                        "The base branch has another version of this row",
                        path,
                        column=t.id_column,
                        value=id_,
                    )
                    for id_ in e.ids
                ] or [Issue("The header rows of the table changed", path)]
            except (TableError, UnicodeDecodeError) as e:
                issues.append(Issue(f"The table can't be merged: {e}", path))
    if issues:
        issues.sort(key=lambda i: (i.file or "", i.value or ""))
        await _tell(repo, pull.number, issues)
        return Refreshed(pull.number, "conflict", head_sha, issues)
    message = format_trailers(
        f"Merge {base} into {pull.head_ref}", [(REFRESHED_FROM, head_sha)]
    )
    sha = await repo.merge_commit(
        pull.head_ref, head_sha, tip.sha, files, message, deletions=deletions
    )
    return Refreshed(pull.number, "refreshed", sha)


def _code(value: str) -> str:
    """One line in backticks. The text can come from a stranger."""
    return "`" + _line(value).replace("`", "'") + "`"


def conflict_comment(issues: Sequence[Issue]) -> str:
    """The comment that a conflict writes on the pull request."""
    lines = [
        MARKER,
        "The base branch changed since this contribution started, and the "
        "refresh can't merge it:",
        "",
    ]
    for i in issues:
        where = _code(i.file or "")
        if i.value is not None:
            where += f", {_line(i.column or 'id')} {_code(i.value)}"
        lines.append(f"- {where}: {_line(i.message)}")
    lines += [
        "",
        "The owner or a curator can edit the contribution, or a curator can close it.",
    ]
    return _quiet("\n".join(lines))


async def _tell(repo: Repo, number: int, issues: Sequence[Issue]) -> None:
    """Comment on the conflict, but not twice the same comment in a row."""
    body = conflict_comment(issues)
    comments = await repo.pull_comments(number)
    last = next((c.body for c in reversed(comments) if c.body.startswith(MARKER)), "")
    if last != body:
        await repo.comment(number, body)


def _show(r: Refreshed) -> None:
    print(f"#{r.number} {r.outcome} {r.head_sha[:12]}")
    for i in r.issues:
        where = ", ".join(v for v in (i.file, i.value) if v)
        print(f"  {where}: {i.message}")


async def _run(repo: Repo, base: str, number: int | None) -> int:
    done: list[Refreshed] = []
    try:
        if number is not None:
            done.append(await refresh_one(repo, number, base=base))
            _show(done[-1])
        else:
            async for r in _pass(repo, base, PREFIXES):
                done.append(r)
                _show(r)
    except Exception as e:
        print(f"The refresh stopped: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    outcomes = [r.outcome for r in done]
    summary = ", ".join(
        f"{outcomes.count(o)} {o}"
        for o in ("refreshed", "current", "conflict", "moved")
        if o in outcomes
    )
    print(f"{len(done)} pull requests" + (f": {summary}" if summary else ""))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """The command. Exit 0 when each pull request was read, also with a
    conflict, and 1 when the host or `.contrib.toml` failed."""
    args = parser("python -m enacit4r_contrib.refresh").parse_args(argv)
    return asyncio.run(_run(open_repo(args), args.base, args.number))


if __name__ == "__main__":
    raise SystemExit(main())
