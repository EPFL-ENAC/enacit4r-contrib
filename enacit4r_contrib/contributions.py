"""Read the open contributions of a repository, for a curation page."""

import asyncio

from enacit4r_contrib.repo import Contribution, PullInfo, Repo
from enacit4r_contrib.trailers import (
    SUBMITTED_BY,
    SUBMITTER_ID,
    parse_trailers,
    split_address,
)

MAX_IN_FLIGHT = 8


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
