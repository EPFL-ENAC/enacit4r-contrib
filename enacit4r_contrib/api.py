"""FastAPI router: the two HTTP endpoints of a data contribution.

    app.include_router(contribution_router(pipeline, allow=["02_fd_curve/*.csv"]))

Both endpoints take multipart/form-data. Each upload part is field `files`; its
filename carries the relative path ("masonry_walls/02_fd_curve/fd_curve_X.csv").
`allow` globs match after read_upload strips a top folder shared by all files.

With an `identity`, PUT /contributions/{number} edits an open contribution, if
the sink has an `update` (`PullRequestSink`). It strips no top folder.

The files of a request go to a temporary folder on disk (in `tmpdir`, default
the TMPDIR of the system) and the request removes it when it ends. With
`background=True`, a submission that passes intake becomes a job: the job owns
the folder and removes it when it ends.
"""

import asyncio
import json
import logging
import secrets
import tempfile
import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, replace

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from starlette.datastructures import UploadFile

from enacit4r_contrib.bundle import (
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_TOTAL_BYTES,
    BundleError,
    matches,
    read_upload,
    safe_path,
)
from enacit4r_contrib.contributions import NotAContribution, NotAllowed
from enacit4r_contrib.issues import Issue, Report
from enacit4r_contrib.pipeline import (
    Bundle,
    Contributor,
    Person,
    Pipeline,
    QueueFull,
    Refused,
)
from enacit4r_contrib.repo import BranchMoved

log = logging.getLogger(__name__)


def default_client_key(request: Request) -> str:
    """The last X-Forwarded-For entry (appended by our ingress), else the peer."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def _detail(status: int, detail) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


def _no_identity() -> None:
    return None


@dataclass
class _Job:
    """One background submission. `status` and `result` are the status code
    and the JSON body that the synchronous route answers."""

    state: str = "queued"  # then "running", then "done"
    status: int | None = None
    result: dict | None = None
    ended: float = 0.0


def contribution_router(
    pipeline: Pipeline,
    *,
    enabled: bool = True,
    allow: list[str],
    skip: list[str] = (),
    rate_limit: tuple[int, int] = (10, 3600),
    client_key: Callable[[Request], str] = default_client_key,
    max_files: int = MAX_FILES,
    max_file_bytes: int = MAX_FILE_BYTES,
    max_total_bytes: int = MAX_TOTAL_BYTES,
    contributor: type[BaseModel] = Contributor,
    public_state: Callable[[str], Awaitable[str | None]] | None = None,
    ignore_case: bool = False,
    unexpected: str = "Unexpected file: not part of the template",
    identity: Callable[..., Awaitable[Person | None] | Person | None] | None = None,
    tmpdir: str | None = None,
    background: bool = False,
    max_waiting: int = 5,
    job_ttl: float = 3600,
    clock: Callable[[], float] = time.monotonic,
) -> APIRouter:
    """POST /validate checks an upload; POST /contributions submits it.

    enabled=False: POST /contributions answers 503, /validate still works.
    contributor: the model built from the form fields that it declares, or from
    one JSON form field `contributor`. A sink can need the `Contributor` fields.
    public_state: adds GET /contributions/{id}/state, which returns only the state.
    ignore_case: `allow` and `skip` globs match in any case.
    identity: a FastAPI dependency that returns the `Person` who is signed in, or
    None. The name, the email and the `fields` of the person replace the same
    fields of the form. POST /contributions then answers 401 to a visitor, and
    403 to a person who is not a `contributor`. It also adds
    PUT /contributions/{number}, the edit, when the sink has an `update`.
    tmpdir: where each request writes its files, then removes them. The default
    is the TMPDIR of the system, where Starlette also spools the upload.
    background=True: POST /contributions answers 202 with a job id when the
    upload passes intake, and the submission runs in a task of this process.
    GET /contributions/jobs/{job} gives the state of the job, then its result.
    One job runs at a time. Use it when a proxy cuts a long request.
    max_waiting: the most jobs that can wait for the running one. Over it,
    POST /contributions answers 429.
    job_ttl: the seconds that a finished job stays readable.
    clock: the clock of the job table, in seconds. A test can replace it.
    """
    router = APIRouter()
    max_attempts, window = rate_limit
    # Sliding window kept in this process: lost on restart, and not shared
    # between replicas (several replicas need a shared store such as Redis).
    # Keys are never dropped, so memory grows with distinct clients.
    attempts: dict[str, deque[float]] = defaultdict(deque)
    # Job table kept in this process: a restart loses the running and the
    # waiting jobs, and their clients then get 404. It is not shared between
    # replicas or processes (several of them need a shared store such as Redis).
    jobs: dict[str, _Job] = {}
    tasks: set[asyncio.Task] = set()  # asyncio holds only weak references
    slot = asyncio.Semaphore(1)

    async def read_files(form, dir: str, strip_top_folder: bool = True) -> tuple:
        """Write every `files` part to `dir`, archives expanded, refusing past
        the caps. Starlette spooled each part to a temporary file before."""
        items = []
        total = 0
        for part in form.getlist("files"):
            if not isinstance(part, UploadFile):
                raise BundleError("Field 'files' must hold file uploads")
            name = part.filename or ""
            size = part.size or 0
            total += size
            if size > max_file_bytes:
                raise BundleError(
                    f"File too large: {name} (max {max_file_bytes} bytes)"
                )
            if total > max_total_bytes:
                raise BundleError(f"Upload too large (max {max_total_bytes} bytes)")
            await part.seek(0)
            items.append((name, part.file))
        return await asyncio.to_thread(
            read_upload,
            items,
            allow=allow,
            skip=skip,
            max_files=max_files,
            max_file_bytes=max_file_bytes,
            max_total_bytes=max_total_bytes,
            ignore_case=ignore_case,
            unexpected=unexpected,
            dir=dir,
            strip_top_folder=strip_top_folder,
        )

    def read_contributor(form, person: Person | None) -> BaseModel:
        """Raise ValidationError or ValueError when the fields are not valid."""
        if isinstance(raw := form.get("contributor"), str):
            values = json.loads(raw)
            if not isinstance(values, dict):
                raise ValueError("Field 'contributor' must hold a JSON object")
        else:
            values = {
                k: v
                for k in contributor.model_fields
                if isinstance(v := form.get(k), str)
            }
        if person is not None:
            verified = {**person.fields, "name": person.name, "email": person.email}
            # A blank verified value (an account with no name) keeps the form value.
            values |= {
                k: v for k, v in verified.items() if v is not None and str(v).strip()
            }
        # A blank optional input arrives as "": treat it as absent.
        return contributor(
            **{
                k: v
                for k, v in values.items()
                if k in contributor.model_fields
                and v is not None
                and not (
                    isinstance(v, str)
                    and not v.strip()
                    and not contributor.model_fields[k].is_required()
                )
            }
        )

    @router.post("/validate")
    async def validate(request: Request):
        with tempfile.TemporaryDirectory(dir=tmpdir, prefix="contrib-") as dir:
            return await check(request, dir)

    async def check(request: Request, dir: str):
        async with request.form(max_files=max_files) as form:
            try:
                bundle, issues = await read_files(form, dir)
            except BundleError as e:
                return _detail(400, str(e))
        if bundle:
            try:
                issues += (await pipeline.check(bundle)).issues
            except Exception:
                log.exception("validator failed")
                return _detail(503, "The files cannot be checked now. Try again later.")
        return Report(issues).to_dict()

    def recent(request: Request) -> tuple[deque[float], float]:
        """The attempts of the client in the window, and the time now."""
        now = time.monotonic()
        seen = attempts[client_key(request)]
        while seen and seen[0] <= now - window:
            seen.popleft()
        return seen, now

    async def answer(tmp, ready, work, success: int):
        """The answer of the request, or the job that gives it later."""
        if isinstance(ready, JSONResponse):
            return ready
        if not background:
            status, body = await work(*ready)
            return body if status == success else JSONResponse(body, status)
        id = start_job(tmp, lambda: work(*ready))
        return JSONResponse({"job": id, "state": "queued"}, status_code=202)

    @router.post("/contributions", status_code=201)
    async def contribute(
        request: Request, person: Person | None = Depends(identity or _no_identity)
    ):
        if not enabled:
            return _detail(503, "Contributions are not open yet")
        if identity is not None:
            if person is None:
                return _detail(401, "Sign in to send a contribution")
            if not person.contributor:
                return _detail(403, "Your account can't send a contribution")
        seen, now = recent(request)
        if len(seen) >= max_attempts:
            return _detail(429, "Too many contributions from you. Try again later.")
        tmp = tempfile.TemporaryDirectory(dir=tmpdir, prefix="contrib-")
        try:
            ready = await intake(request, person, seen, now, tmp.name)
            response = await answer(tmp, ready, outcome, 201)
            if background and not isinstance(ready, JSONResponse):
                tmp = None  # the job owns the folder now
            return response
        finally:
            if tmp is not None:
                tmp.cleanup()

    def admit(seen, now) -> JSONResponse | None:
        """The last checks before a request takes its place. No await between
        this check and the insert into `jobs`."""
        # Re-check after the awaits: parallel requests passed the first check.
        if len(seen) >= max_attempts:
            return _detail(429, "Too many contributions from you. Try again later.")
        if background:
            drop_expired_jobs()
            if sum(job.state != "done" for job in jobs.values()) > max_waiting:
                return _detail(
                    429, "Too many submissions wait on the server. Try again later."
                )
        seen.append(now)
        return None

    async def intake(request: Request, person, seen, now, dir: str):
        """The answer of a refused upload, else (bundle, values, issues, person).
        `values` is the contributor model."""
        async with request.form(max_files=max_files) as form:
            try:
                values = read_contributor(form, person)
            except ValidationError as e:
                return _detail(422, json.loads(e.json(include_url=False)))
            except ValueError as e:  # json.JSONDecodeError is a ValueError
                return _detail(422, str(e))
            try:
                bundle, issues = await read_files(form, dir)
            except BundleError as e:
                return _detail(400, str(e))

        intake = Report(issues)
        if not intake.valid:
            return JSONResponse(intake.to_dict(), status_code=422)
        if refused := admit(seen, now):
            return refused
        return bundle, values, issues, person

    async def outcome(bundle, values, issues, person) -> tuple[int, dict]:
        """Submit, and give the status code and the JSON body of the answer."""
        try:
            report, receipt = await pipeline.submit(
                bundle, values, issues, person=person
            )
        except QueueFull as e:
            return 429, {"detail": str(e)}
        except Refused as e:
            # An issue of a refusal is always an error, or `valid` would be true.
            refused = [replace(i, severity="error") for i in e.issues]
            return 422, Report([*issues, *refused]).to_dict()
        except Exception:
            log.exception("contribution submit failed")
            detail = "Could not open the review request. Nothing was submitted."
            return 502, {"detail": detail}
        if receipt is None:
            return 422, report.to_dict()
        return 201, {**report.to_dict(), "id": receipt.id, "url": receipt.url}

    def start_job(tmp, work: Callable[[], Awaitable[tuple[int, dict]]]) -> str:
        """Run `work` in a task. The task owns the folder `tmp` and removes it."""
        # The result holds the review URL, so the id must not be guessable.
        id = secrets.token_urlsafe(16)
        job = jobs[id] = _Job()

        def ended(task: asyncio.Task) -> None:
            tasks.discard(task)
            # A task cancelled before its first step never ran its `finally`.
            tmp.cleanup()
            if job.state != "done":  # cancelled: no result to read
                jobs.pop(id, None)

        task = asyncio.create_task(run(job, tmp, work))
        tasks.add(task)
        task.add_done_callback(ended)
        return id

    async def run(job: _Job, tmp, work) -> None:
        """The job: wait for the slot, submit, keep the answer, remove the folder."""
        try:
            async with slot:
                job.state = "running"
                job.status, job.result = await work()
            job.ended = clock()
            job.state = "done"
        finally:
            tmp.cleanup()

    def drop_expired_jobs() -> None:
        now = clock()
        for id in [
            id
            for id, job in jobs.items()
            if job.state == "done" and now - job.ended >= job_ttl
        ]:
            del jobs[id]

    if identity is not None and hasattr(pipeline.sink, "update"):

        @router.put("/contributions/{number:int}")
        async def edit(number: int, request: Request, person=Depends(identity)):
            if not enabled:
                return _detail(503, "Contributions are not open yet")
            if person is None:
                return _detail(401, "Sign in to edit a contribution")
            if not (person.contributor or person.curator):
                return _detail(403, "Your account can't edit a contribution")
            seen, now = recent(request)
            if len(seen) >= max_attempts:
                return _detail(429, "Too many contributions from you. Try again later.")
            tmp = tempfile.TemporaryDirectory(dir=tmpdir, prefix="contrib-")
            try:
                ready = await edit_intake(request, number, person, seen, now, tmp.name)
                response = await answer(tmp, ready, edit_outcome, 200)
                if background and not isinstance(ready, JSONResponse):
                    tmp = None  # the job owns the folder now
                return response
            finally:
                if tmp is not None:
                    tmp.cleanup()

    def read_keep(raw) -> dict[str, str]:
        """The field `keep`: a JSON object of paths. Raise ValueError."""
        if raw is None or raw == "":
            return {}
        if not isinstance(raw, str):
            raise ValueError("Field 'keep' must hold a JSON object")
        keep = json.loads(raw)
        if not isinstance(keep, dict) or not all(
            isinstance(v, str) for v in keep.values()
        ):
            raise ValueError("Field 'keep' must map each path to a path")
        return keep

    def keep_issues(keep: dict[str, str], bundle: Bundle) -> list[Issue]:
        """The paths of the upload in `keep` follow the rules of the sent files."""
        issues = []
        for path in keep:
            try:
                ok = safe_path(path) == path
            except BundleError:
                ok = False
            if not ok:
                issues.append(Issue(f"Unsafe path: {path!r}", file=path))
            elif matches(path, skip, ignore_case=ignore_case) or not matches(
                path, allow, ignore_case=ignore_case
            ):
                issues.append(Issue(unexpected, file=path))
            elif path in bundle:
                issues.append(
                    Issue("This file is sent and kept at the same time", path)
                )
        return issues

    async def edit_intake(request: Request, number: int, person, seen, now, dir: str):
        """The answer of a refused edit, else the arguments of `edit_outcome`."""
        async with request.form(max_files=max_files) as form:
            head_sha = form.get("head_sha")
            if not isinstance(head_sha, str) or not head_sha.strip():
                return _detail(422, "Field 'head_sha' is required")
            try:
                keep = read_keep(form.get("keep"))
            except ValueError as e:  # json.JSONDecodeError is a ValueError
                return _detail(422, str(e))
            try:
                bundle, issues = await read_files(form, dir, strip_top_folder=False)
            except BundleError as e:
                return _detail(400, str(e))
        issues += keep_issues(keep, bundle)
        intake = Report(issues)
        if not intake.valid:
            return JSONResponse(intake.to_dict(), status_code=422)
        if refused := admit(seen, now):
            return refused
        return number, head_sha.strip(), bundle, keep, issues, person

    async def edit_outcome(number, head_sha, bundle, keep, issues, person):
        """Edit, and give the status code and the JSON body of the answer."""

        async def check(bundle: Bundle) -> Report:
            return Report([*issues, *(await pipeline.check(bundle)).issues])

        try:
            report, receipt = await pipeline.sink.update(
                number, head_sha, bundle, person, check=check, keep=keep or None
            )
        except NotAContribution as e:
            return 404, {"detail": str(e)}
        except NotAllowed as e:
            return 403, {"detail": str(e)}
        except BranchMoved as e:
            detail = "The contribution changed since you opened it"
            return 409, {"detail": detail, "reason": e.reason, "head_sha": e.head_sha}
        except Refused as e:
            refused = [replace(i, severity="error") for i in e.issues]
            return 422, Report([*issues, *refused]).to_dict()
        except Exception:
            log.exception("contribution edit failed")
            return 502, {"detail": "Could not save the edit. Nothing was changed."}
        if receipt is None:
            return 422, report.to_dict()
        return 200, {**report.to_dict(), **asdict(receipt)}

    if public_state is not None:

        @router.get("/contributions/{id}/state")
        async def contribution_state(id: str):
            state = await public_state(id)
            if state is None:
                return _detail(404, "No such contribution")
            return {"id": id, "state": state}

    if background:

        @router.get("/contributions/jobs/{job}")
        async def contribution_job(job: str):
            drop_expired_jobs()
            found = jobs.get(job)
            if found is None:
                return _detail(404, "No such job")
            if found.state != "done":
                return {"job": job, "state": found.state}
            return {
                "job": job,
                "state": "done",
                "status": found.status,
                "result": found.result,
            }

    return router
