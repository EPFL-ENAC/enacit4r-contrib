"""background=True: POST /contributions answers 202 and a job does the rest."""

import asyncio

import httpx
from fastapi import FastAPI
from test_api import PERSON, files, head, opened, put, validate

from enacit4r_contrib import Pipeline, contribution_router
from enacit4r_contrib.pipeline import Receipt


class BlockingSink:
    """Waits for `release` in submit, then reads the files of the bundle."""

    def __init__(self, open=0, fail=False):
        self.open = open
        self.fail = fail
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.read = []

    async def open_count(self):
        return self.open

    async def submit(self, bundle, contributor, report):
        self.started.set()
        await self.release.wait()
        if self.fail:
            raise RuntimeError("down")
        self.read.append(dict(bundle.items()))
        return Receipt("c1", "https://example.org/pull/1")


def make(tmp_path, sink=None, background=True, **kw):
    sink = sink or BlockingSink()
    app = FastAPI()
    app.include_router(
        contribution_router(
            Pipeline(validate, sink),
            allow=["*.csv"],
            tmpdir=str(tmp_path),
            background=background,
            **kw,
        )
    )
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://t")
    return client, sink


async def post(client, *names, person=PERSON):
    return await client.post("/contributions", data=person, files=files(*names))


async def poll(client, job):
    r = await client.get(f"/contributions/jobs/{job}")
    assert r.status_code == 200, r.text
    assert r.json()["job"] == job
    return r.json()


async def done(client, job):
    for _ in range(1000):
        body = await poll(client, job)
        if body["state"] == "done":
            return body
        await asyncio.sleep(0.001)
    raise AssertionError("the job did not end")


async def started(sink):
    await asyncio.wait_for(sink.started.wait(), 5)


async def test_post_answers_202_then_the_poll_shows_running_then_done(tmp_path):
    client, sink = make(tmp_path)
    r = await post(client, "good.csv", "warn.csv")
    assert r.status_code == 202, r.text
    job = r.json()["job"]
    assert r.json() == {"job": job, "state": "queued"} and len(job) >= 20
    await started(sink)
    assert await poll(client, job) == {"job": job, "state": "running"}
    assert len(list(tmp_path.iterdir())) == 1  # the folder outlives the request
    sink.release.set()
    body = await done(client, job)
    assert sink.read == [{"good.csv": b"a,b\n1,2\n", "warn.csv": b"a,b\n1,2\n"}]
    assert list(tmp_path.iterdir()) == []

    direct, sink = make(tmp_path, background=False)
    sink.release.set()
    r = await post(direct, "good.csv", "warn.csv")
    assert r.status_code == 201 and r.json()["url"] == "https://example.org/pull/1"
    assert body == {"job": job, "state": "done", "status": 201, "result": r.json()}


async def test_a_second_job_is_queued_while_the_first_runs(tmp_path):
    client, sink = make(tmp_path)
    first = (await post(client, "good.csv")).json()["job"]
    await started(sink)
    second = (await post(client, "good.csv")).json()["job"]
    assert first != second
    await asyncio.sleep(0.01)
    assert (await poll(client, first))["state"] == "running"
    assert await poll(client, second) == {"job": second, "state": "queued"}
    sink.release.set()
    assert (await done(client, first))["status"] == 201
    assert (await done(client, second))["status"] == 201
    assert list(tmp_path.iterdir()) == []


async def test_an_invalid_bundle_is_done_with_422_and_the_report(tmp_path):
    client, sink = make(tmp_path)
    job = (await post(client, "good.csv", "bad.csv")).json()["job"]
    body = await done(client, job)
    assert body["status"] == 422 and body["result"]["valid"] is False
    assert body["result"]["issues"][0]["file"] == "bad.csv"
    assert not sink.started.is_set()
    assert list(tmp_path.iterdir()) == []


async def test_a_sink_that_raises_is_done_with_502(tmp_path):
    client, sink = make(tmp_path, BlockingSink(fail=True))
    sink.release.set()
    job = (await post(client, "good.csv")).json()["job"]
    body = await done(client, job)
    assert body["status"] == 502
    assert body["result"]["detail"].startswith("Could not open the review request")
    assert list(tmp_path.iterdir()) == []


async def test_a_full_review_queue_is_done_with_429(tmp_path):
    client, _ = make(tmp_path, BlockingSink(open=25))
    job = (await post(client, "good.csv")).json()["job"]
    body = await done(client, job)
    assert body["status"] == 429 and "wait for review" in body["result"]["detail"]
    assert list(tmp_path.iterdir()) == []


async def test_an_unknown_job_is_404(tmp_path):
    client, _ = make(tmp_path)
    r = await client.get("/contributions/jobs/nope")
    assert r.status_code == 404 and r.json() == {"detail": "No such job"}


async def test_over_the_waiting_cap_is_429_and_its_files_are_removed(tmp_path):
    client, sink = make(tmp_path, max_waiting=1)
    first = (await post(client, "good.csv")).json()["job"]
    await started(sink)
    second = (await post(client, "good.csv")).json()["job"]
    r = await post(client, "good.csv")
    assert r.status_code == 429 and "wait on the server" in r.json()["detail"]
    assert len(list(tmp_path.iterdir())) == 2  # one folder for each live job
    sink.release.set()
    assert (await done(client, first))["status"] == 201
    assert (await done(client, second))["status"] == 201
    assert (await post(client, "good.csv")).status_code == 202


async def test_a_refusal_by_the_waiting_cap_does_not_count_for_the_rate_limit(
    tmp_path,
):
    client, sink = make(tmp_path, max_waiting=0, rate_limit=(2, 3600))
    job = (await post(client, "good.csv")).json()["job"]
    await started(sink)
    assert (await post(client, "good.csv")).status_code == 429
    sink.release.set()
    await done(client, job)
    assert (await post(client, "good.csv")).status_code == 202
    r = await post(client, "good.csv")
    assert r.status_code == 429 and "from you" in r.json()["detail"]


async def test_an_expired_job_is_404(tmp_path):
    now = [100.0]
    client, sink = make(tmp_path, job_ttl=60, clock=lambda: now[0])
    sink.release.set()
    job = (await post(client, "good.csv")).json()["job"]
    await done(client, job)
    now[0] += 59
    assert (await poll(client, job))["state"] == "done"
    now[0] += 1
    r = await client.get(f"/contributions/jobs/{job}")
    assert r.status_code == 404 and r.json() == {"detail": "No such job"}


async def test_a_cancelled_job_removes_its_files_and_is_404(tmp_path):
    client, sink = make(tmp_path)
    running = (await post(client, "good.csv")).json()["job"]
    await started(sink)
    waiting = (await post(client, "good.csv")).json()["job"]
    tasks = [t for t in asyncio.all_tasks() if t.get_coro().__name__ == "run"]
    assert len(tasks) == 2
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await asyncio.sleep(0)  # let the done callbacks run
    assert list(tmp_path.iterdir()) == []
    for job in (running, waiting):
        assert (await client.get(f"/contributions/jobs/{job}")).status_code == 404


async def test_refused_requests_still_answer_in_the_request(tmp_path):
    client, sink = make(tmp_path)
    r = await post(client, "good.csv", "notes.txt")
    assert r.status_code == 422 and r.json()["valid"] is False
    r = await post(client, "good.csv", person={**PERSON, "email": "nope"})
    assert r.status_code == 422 and r.json()["detail"][0]["loc"] == ["email"]
    r = await post(client, "../x.csv")
    assert r.status_code == 400 and "Unsafe path" in r.json()["detail"]
    assert not sink.started.is_set()
    assert list(tmp_path.iterdir()) == []

    client, _ = make(tmp_path, enabled=False)
    assert (await post(client, "good.csv")).status_code == 503
    client, sink = make(tmp_path, rate_limit=(1, 3600))
    sink.release.set()
    assert (await post(client, "good.csv")).status_code == 202
    r = await post(client, "good.csv")
    assert r.status_code == 429 and "from you" in r.json()["detail"]


async def test_no_jobs_route_without_background(tmp_path):
    client, _ = make(tmp_path, background=False)
    assert (await client.get("/contributions/jobs/x")).status_code == 404


async def test_the_jobs_route_and_the_state_route_live_together(tmp_path):
    asked = []

    async def public_state(id):
        asked.append(id)
        return "open"

    client, sink = make(tmp_path, public_state=public_state)
    sink.release.set()
    job = (await post(client, "good.csv")).json()["job"]
    assert (await done(client, job))["status"] == 201
    r = await client.get("/contributions/c1/state")
    assert r.json() == {"id": "c1", "state": "open"} and asked == ["c1"]
    # The one path that the two routes match goes to the state route, as before.
    r = await client.get("/contributions/jobs/state")
    assert r.json() == {"id": "jobs", "state": "open"}


async def test_a_refusal_of_the_sink_is_done_with_422_and_its_issues(tmp_path):
    from enacit4r_contrib import Issue, Refused

    class RefusingSink(BlockingSink):
        async def submit(self, bundle, contributor, report):
            raise Refused([Issue("This path is protected", file="good.csv")])

    client, _ = make(tmp_path, RefusingSink())
    job = (await post(client, "good.csv")).json()["job"]
    body = await done(client, job)
    assert body["status"] == 422 and body["result"]["valid"] is False
    assert body["result"]["issues"][0]["message"] == "This path is protected"
    assert list(tmp_path.iterdir()) == []


async def test_put_answers_202_then_the_job_gives_the_answer_of_the_edit(tmp_path):
    client, repo = await opened(background=True, tmpdir=str(tmp_path))
    r = await put(client, repo, "good.csv", "more.csv")
    assert r.status_code == 202, r.text
    body = await done(client, r.json()["job"])
    assert body["status"] == 200 and body["result"]["number"] == 1
    assert body["result"]["head_sha"] == head(repo)
    # A branch that moved is the status of the job, with the head.
    old = head(repo)
    branch = repo.pulls[0]["branch"]
    await repo.commit_on_branch(branch, old, {"x.csv": b"x"}, "by hand")
    r = await put(client, repo, "good.csv", head_sha=old)
    body = await done(client, r.json()["job"])
    assert body["status"] == 409 and body["result"]["head_sha"] == head(repo)
    assert list(tmp_path.iterdir()) == []  # each job removed its folder
