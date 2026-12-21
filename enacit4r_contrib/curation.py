"""The routes of a review page: the open contributions, one contribution, one
of its files, and the refresh of one contribution.

    app.include_router(curation_router(repo, base="main", identity=identity))

The routes read the git host only through the protocol `Repo`.
"""

import logging
import posixpath
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import asdict
from time import monotonic
from typing import TYPE_CHECKING
from urllib.parse import quote

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, Response, StreamingResponse

from enacit4r_contrib.contributions import (
    ContributionDetail,
    NotAContribution,
    get_contribution,
    is_owner,
    open_contributions,
    read_detail,
)
from enacit4r_contrib.issues import Issue
from enacit4r_contrib.pipeline import Person
from enacit4r_contrib.refresh import refresh_one
from enacit4r_contrib.repo import Contribution, Repo

if TYPE_CHECKING:
    from enacit4r_contrib.lfs import LfsStore

log = logging.getLogger(__name__)

DETAIL_SECONDS = 600
"""How long the detail of one head sha stays in memory."""
MAX_LIST = 1000
INLINE = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
"""The only files that open in the page. The others are a download."""
POINTER = b"version https://git-lfs.github.com/spec/"
MAX_POINTER_BYTES = 1024  # The Git LFS specification.

# The file comes from a stranger, and the browser opens it on the domain of the app.
SAFE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox",
}


def _detail(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


class _Answer(Exception):
    """Stop a route with this answer."""

    def __init__(self, status: int, detail: str) -> None:
        self.response = _detail(status, detail)


def _summary(c: Contribution) -> dict:
    p = c.pull
    return {
        "number": p.number,
        "url": p.url,
        "title": p.title,
        "head_sha": p.head_sha,
        "created_at": p.created_at,
        "updated_at": p.updated_at,
        "submitter": {
            "name": c.submitter_name,
            "email": c.submitter_email,
            "id": c.submitter_id,
        },
    }


def detail_json(detail: ContributionDetail, *, mine: bool) -> dict:
    """The answer of `GET /contributions/{number}`. Each base row that the
    branch changes or removes is also a warning in `issues`."""
    issues = [
        Issue(
            "The branch changes or removes this row of the base table",
            file=path,
            value=id_,
            severity="warning",
        )
        for path, rows in detail.tables.items()
        for id_ in rows.changed
    ]
    return {
        **_summary(detail.contribution),
        "mine": mine,
        "tables": {path: asdict(rows) for path, rows in detail.tables.items()},
        "files": [asdict(f) for f in detail.files],
        "issues": [asdict(i) for i in issues],
    }


def _is_pointer(data: bytes) -> bool:
    return len(data) < MAX_POINTER_BYTES and data.startswith(POINTER)


def _file_headers(path: str) -> dict[str, str]:
    name = posixpath.basename(path)
    kind = INLINE.get(posixpath.splitext(name)[1].lower())
    if kind:
        return {**SAFE_HEADERS, "Content-Type": kind}
    return {
        **SAFE_HEADERS,
        "Content-Type": "application/octet-stream",
        "Content-Disposition": f"attachment; filename*=utf-8''{quote(name)}",
    }


def curation_router(
    repo: Repo,
    *,
    base: str,
    identity: Callable[..., Awaitable[Person | None] | Person | None],
    branch_prefix: str = "contrib/",
    list_seconds: float = 60,
    lfs: "LfsStore | None" = None,
) -> APIRouter:
    """GET /contributions (curators), GET /contributions/{number} and
    GET /contributions/{number}/files/{path} (the owner and the curators), and
    POST /contributions/{number}/refresh (curators).

    identity: the same FastAPI dependency as for `contribution_router`. A
    visitor gets 401, a person without the right 403.
    list_seconds: how long the list stays in memory. `?fresh=true` reads it again.
    lfs: where the files route reads a file that git holds as an LFS pointer.
    Without it, the route gives the pointer."""
    router = APIRouter()
    listed: list = []  # [time, list of contributions], when it was read
    details: dict[tuple[int, str], tuple[float, ContributionDetail]] = {}

    def signed_in(person: Person | None) -> Person:
        if person is None:
            raise _Answer(401, "Sign in to read the contributions")
        return person

    async def one(number: int, person: Person) -> tuple[ContributionDetail, bool]:
        """The detail of a contribution that `person` can read, and `mine`."""
        try:
            found = await get_contribution(
                repo, number, base=base, branch_prefix=branch_prefix
            )
        except NotAContribution as e:
            raise _Answer(404, str(e)) from e
        except Exception as e:
            log.exception("could not read pull request #%s", number)
            raise _Answer(502, "Could not read the contribution") from e
        mine = is_owner(found, person)
        if not (mine or person.curator):
            raise _Answer(403, "Only the owner or a curator can read it")
        now = monotonic()
        for key in [k for k, (t, _) in details.items() if now - t >= DETAIL_SECONDS]:
            del details[key]
        key = (number, found.pull.head_sha)
        if key not in details:
            try:
                details[key] = (now, await read_detail(repo, found, base=base))
            except Exception as e:
                log.exception("could not read the files of #%s", number)
                raise _Answer(502, "Could not read the contribution") from e
        return details[key][1], mine

    @router.get("/contributions")
    async def list_contributions(
        fresh: bool = False, person: Person | None = Depends(identity)
    ):
        try:
            if not signed_in(person).curator:
                raise _Answer(403, "Only a curator can see the queue")
        except _Answer as e:
            return e.response
        if fresh or not listed or monotonic() - listed[0] >= list_seconds:
            try:
                found = await open_contributions(
                    repo, base, branch_prefix=branch_prefix, limit=MAX_LIST
                )
            except Exception:
                log.exception("could not list the contributions")
                return _detail(502, "Could not read the contributions")
            listed[:] = [monotonic(), found]
        return [_summary(c) for c in listed[1]]

    @router.get("/contributions/{number:int}")
    async def get_one(number: int, person: Person | None = Depends(identity)):
        try:
            detail, mine = await one(number, signed_in(person))
        except _Answer as e:
            return e.response
        return detail_json(detail, mine=mine)

    @router.get("/contributions/{number:int}/files/{path:path}")
    async def get_file(
        number: int, path: str, person: Person | None = Depends(identity)
    ):
        try:
            detail, _ = await one(number, signed_in(person))
        except _Answer as e:
            return e.response
        sha = next((f.sha for f in detail.files if f.path == path), None)
        if sha is None:
            return _detail(404, "The contribution does not add this file")
        headers = _file_headers(path)
        try:
            data = await repo.get_blob(sha)
            if lfs is None or not _is_pointer(data):
                return Response(data, headers=headers)
            chunks = lfs.download(data)
            # Read the first chunk here, so an error of the LFS server is a 502.
            first = await anext(chunks, b"")
        except Exception:
            log.exception("could not read %s of #%s", path, number)
            return _detail(502, "Could not read the file")
        return StreamingResponse(_stream(first, chunks), headers=headers)

    @router.post("/contributions/{number:int}/refresh")
    async def refresh(number: int, person: Person | None = Depends(identity)):
        try:
            if not signed_in(person).curator:
                raise _Answer(403, "Only a curator can refresh a contribution")
        except _Answer as e:
            return e.response
        try:
            done = await refresh_one(repo, number, base=base, prefixes=(branch_prefix,))
        except NotAContribution as e:
            return _detail(404, str(e))
        except Exception:
            log.exception("could not refresh #%s", number)
            return _detail(502, "Could not refresh the contribution")
        if done.outcome == "refreshed":
            listed.clear()  # it has the old head sha
        return {
            "number": done.number,
            "outcome": done.outcome,
            "head_sha": done.head_sha,
            "issues": [asdict(i) for i in done.issues],
        }

    return router


async def _stream(first: bytes, rest: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    try:
        if first:
            yield first
        async for chunk in rest:
            yield chunk
    finally:
        if aclose := getattr(rest, "aclose", None):
            await aclose()
