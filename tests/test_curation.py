"""The routes of a review page, on a `FakeRepo`."""

import httpx
import pytest
from fastapi import FastAPI

from enacit4r_contrib import Contributor, Person, Report, curation
from enacit4r_contrib.curation import curation_router
from enacit4r_contrib.prepare import Changes
from enacit4r_contrib.repo import blob_sha
from enacit4r_contrib.sinks import PullRequestSink
from enacit4r_contrib.testing import FakeRepo

FILES = {
    ".contrib.toml": b'[[tables]]\npath = "data/a.csv"\n',
    "data/a.csv": b"id,x\n0,a\n",
}
ADA = Contributor(name="Ada", email="ada@example.org", institution="EPFL")
OWNER = Person("a-1", "Ada", "ada@example.org")
CURATOR = Person("c-1", "Carl", curator=True)
EVE = Person("e-1", "Eve", "eve@example.org")
PHOTO = b"\xff\xd8 a photo"
BUNDLE = {"data/a.csv": b"id,x\n1,b\n", "w1.jpg": PHOTO, "report.pdf": b"%PDF"}


async def opened(person=OWNER, bundle=BUNDLE):
    repo = FakeRepo(files=dict(FILES))
    sink = PullRequestSink(repo, base="main")
    await sink.submit(bundle, ADA, Report([]), person=person)
    return repo, sink


def client(repo, person, **kwargs):
    async def identity():
        return person

    app = FastAPI()
    app.include_router(curation_router(repo, base="main", identity=identity, **kwargs))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://t")


async def test_the_list_is_for_a_curator_and_is_kept_for_a_minute(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(curation, "monotonic", lambda: now[0])
    repo, sink = await opened()
    c = client(repo, CURATOR)
    r = await c.get("/contributions")
    assert r.status_code == 200
    (one,) = r.json()
    assert one["number"] == 1 and one["submitter"]["id"] == "a-1"
    assert one["head_sha"] == repo.heads[repo.pulls[0]["branch"]]
    await sink.submit({"data/a.csv": b"id,x\n2,c\n"}, ADA, Report([]))
    assert len((await c.get("/contributions")).json()) == 1
    numbers = [p["number"] for p in (await c.get("/contributions?fresh=true")).json()]
    assert numbers == [2, 1]  # newest first
    await sink.submit({"data/a.csv": b"id,x\n3,c\n"}, ADA, Report([]))
    now[0] += 60
    assert len((await c.get("/contributions")).json()) == 3
    assert (await client(repo, OWNER).get("/contributions")).status_code == 403
    assert (await client(repo, None).get("/contributions")).status_code == 401


async def test_the_owner_reads_the_detail():
    repo, _ = await opened()
    r = await client(repo, OWNER).get("/contributions/1")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mine"] is True and body["number"] == 1
    assert body["head_sha"] == repo.heads[repo.pulls[0]["branch"]]
    assert body["submitter"] == {"name": "Ada", "email": "ada@example.org", "id": "a-1"}
    assert body["tables"] == {
        "data/a.csv": {
            "header": ["id", "x"],
            "ids": ["1"],
            "rows": [["1", "b"]],
            "changed": [],
        }
    }
    assert body["files"] == [
        {"path": "report.pdf", "status": "added", "sha": blob_sha(b"%PDF")},
        {"path": "w1.jpg", "status": "added", "sha": blob_sha(PHOTO)},
    ]
    assert body["issues"] == []


async def test_a_curator_reads_the_detail_and_another_person_gets_403():
    repo, _ = await opened()
    r = await client(repo, CURATOR).get("/contributions/1")
    assert r.status_code == 200 and r.json()["mine"] is False
    assert (await client(repo, EVE).get("/contributions/1")).status_code == 403
    assert (await client(repo, None).get("/contributions/1")).status_code == 401
    r = await client(repo, EVE).get("/contributions/1/files/w1.jpg")
    assert r.status_code == 403


async def test_the_owner_of_an_old_contribution_is_found_by_the_address():
    repo, _ = await opened(person=None)
    person = Person("x-1", email="a@x.org", other_emails=["ada@example.org"])
    r = await client(repo, person).get("/contributions/1")
    assert r.status_code == 200 and r.json()["mine"] is True


@pytest.mark.parametrize("case", ["closed", "fork", "unknown", "withdrawal"])
async def test_what_is_not_an_open_contribution_is_404(case):
    repo, sink = await opened()
    number = 1
    if case == "closed":
        repo.pulls[0]["open"] = False
    elif case == "fork":
        repo.pulls[0]["fork"] = True
    elif case == "unknown":
        number = 9
    else:

        async def make(base, taken):
            return Changes({"data/a.csv": b"id,x\n0,\n"})

        number = (await sink.propose("withdraw/0", make, title="W")).number
    c = client(repo, CURATOR)
    assert (await c.get(f"/contributions/{number}")).status_code == 404
    assert (await c.get(f"/contributions/{number}/files/w1.jpg")).status_code == 404


async def test_a_changed_row_of_the_base_is_a_warning():
    repo, _ = await opened()
    branch = repo.pulls[0]["branch"]
    by_hand = {"data/a.csv": b"id,x\n0,changed\n1,b\n"}
    await repo.commit_on_branch(branch, repo.heads[branch], by_hand, "by hand")
    body = (await client(repo, CURATOR).get("/contributions/1")).json()
    assert body["tables"]["data/a.csv"]["changed"] == ["0"]
    (issue,) = body["issues"]
    assert issue["severity"] == "warning" and issue["value"] == "0"
    assert issue["file"] == "data/a.csv"


async def test_the_detail_is_read_once_for_each_head():
    repo, _ = await opened()
    reads = []
    tree = repo.tree

    async def recording(ref):
        reads.append(ref)
        return await tree(ref)

    repo.tree = recording
    c = client(repo, OWNER)
    await c.get("/contributions/1")
    count = len(reads)
    await c.get("/contributions/1")
    await c.get("/contributions/1/files/w1.jpg")
    assert len(reads) == count
    branch = repo.pulls[0]["branch"]
    await repo.commit_on_branch(branch, repo.heads[branch], {"n.md": b"n"}, "m")
    files = [f["path"] for f in (await c.get("/contributions/1")).json()["files"]]
    assert "n.md" in files and len(reads) > count


async def test_a_photo_opens_in_the_page_and_another_file_is_a_download():
    repo, _ = await opened()
    c = client(repo, OWNER)
    r = await c.get("/contributions/1/files/w1.jpg")
    assert r.status_code == 200 and r.content == PHOTO
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-security-policy"] == "sandbox"
    r = await c.get("/contributions/1/files/report.pdf")
    assert r.status_code == 200 and r.content == b"%PDF"
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"] == "attachment; filename*=utf-8''report.pdf"
    assert r.headers["content-security-policy"] == "sandbox"


@pytest.mark.parametrize("path", ["data/a.csv", ".contrib.toml", "nope.jpg", "../x"])
async def test_only_a_file_that_the_contribution_adds_can_be_read(path):
    repo, _ = await opened()
    r = await client(repo, CURATOR).get(f"/contributions/1/files/{path}")
    assert r.status_code == 404


async def test_a_failure_of_the_host_is_502():
    repo, _ = await opened()
    repo.fail_on = "get_pull"
    c = client(repo, CURATOR)
    assert (await c.get("/contributions/1")).status_code == 502
    repo.fail_on = "open_pulls"
    assert (await c.get("/contributions")).status_code == 502
    repo.fail_on = "tree"
    assert (await c.get("/contributions/1")).status_code == 502


async def test_the_refresh_route_is_for_a_curator(monkeypatch):
    monkeypatch.setattr(curation, "monotonic", lambda: 1000.0)
    repo, sink = await opened()
    await sink.submit({"data/a.csv": b"id,x\n2,c\n"}, ADA, Report([]))
    pull = repo.pulls[1]
    repo.files = dict(repo.branches[pull["branch"]])  # merge the second one
    pull["open"] = False
    old = repo.heads[repo.pulls[0]["branch"]]
    c = client(repo, CURATOR)
    assert (await c.get("/contributions")).json()[0]["head_sha"] == old
    assert (
        await client(repo, None).post("/contributions/1/refresh")
    ).status_code == 401
    assert (
        await client(repo, OWNER).post("/contributions/1/refresh")
    ).status_code == 403
    r = await c.post("/contributions/1/refresh")
    assert r.status_code == 200
    new = repo.heads[repo.pulls[0]["branch"]]
    assert r.json() == {
        "number": 1,
        "outcome": "refreshed",
        "head_sha": new,
        "issues": [],
    }
    # The list is read again, with the new head.
    assert (await c.get("/contributions")).json()[0]["head_sha"] == new
    r = await c.post("/contributions/1/refresh")
    assert r.json()["outcome"] == "current"
    assert (await c.post("/contributions/2/refresh")).status_code == 404


async def test_the_refresh_route_gives_the_conflict_and_404_for_a_withdrawal():
    repo, sink = await opened()

    async def make(base, taken):
        return Changes({"data/a.csv": b"id,x\n0,gone\n"})

    await sink.propose("withdraw/0", make, title="Withdraw 0")
    repo.files["data/a.csv"] += b"1,other\n"
    c = client(repo, CURATOR)
    assert (await c.post("/contributions/2/refresh")).status_code == 404
    r = await c.post("/contributions/1/refresh")
    assert r.status_code == 200
    body = r.json()
    assert (
        body["outcome"] == "conflict"
        and body["head_sha"] == repo.heads[repo.pulls[0]["branch"]]
    )
    assert [(i["file"], i["value"]) for i in body["issues"]] == [("data/a.csv", "1")]
    repo.fail_on = "merge_base"
    assert (await c.post("/contributions/1/refresh")).status_code == 502
