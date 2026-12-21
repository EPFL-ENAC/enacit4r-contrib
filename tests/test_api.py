import io
import json
import zipfile

import httpx
import pytest
from fastapi import FastAPI

from enacit4r_contrib import (
    Contributor,
    Issue,
    Person,
    Pipeline,
    Report,
    contribution_router,
)
from enacit4r_contrib.bundle import MAX_FILE_BYTES, MAX_TOTAL_BYTES, source
from enacit4r_contrib.prepare import Changes
from enacit4r_contrib.sinks import PullRequestSink
from enacit4r_contrib.testing import FakeRepo

PERSON = {"name": "Ada", "email": "ada@example.org", "institution": "EPFL"}
TABLES = {".contrib.toml": b'[[tables]]\npath = "table.csv"\n', "table.csv": b"id\n"}


async def as_is(bundle, base, taken):
    """Each file of the upload at its own path."""
    return Changes({p: source(bundle, p) for p in bundle})


def fake(**kwargs):
    return FakeRepo(files=dict(TABLES), **kwargs)


def sink(repo, prepare=as_is):
    return PullRequestSink(repo, base="main", prepare=prepare)


async def validate(bundle):
    issues = []
    if "bad.csv" in bundle:
        issues.append(Issue("bad data", file="bad.csv"))
    if "warn.csv" in bundle:
        issues.append(Issue("odd data", file="warn.csv", severity="warning"))
    return issues


def files(*names):
    return [("files", (n, b"a,b\n1,2\n", "text/csv")) for n in names]


def make(repo=None, max_open=25, prepare=as_is, **kw):
    repo = repo or fake()
    s = sink(repo, prepare=prepare)
    pipeline = Pipeline(validate, s, max_open=max_open)
    app = FastAPI()
    app.include_router(contribution_router(pipeline, allow=["*.csv"], **kw))
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://t")
    return client, repo


async def test_validate_valid_with_warning():
    client, _ = make()
    r = await client.post("/validate", files=files("good.csv", "warn.csv"))
    assert r.status_code == 200
    assert r.json()["valid"] is True
    assert [i["severity"] for i in r.json()["issues"]] == ["warning"]


async def test_validate_invalid():
    client, _ = make()
    r = await client.post("/validate", files=files("good.csv", "bad.csv"))
    assert r.status_code == 200 and r.json()["valid"] is False
    assert r.json()["issues"][0]["file"] == "bad.csv"


async def test_validate_unexpected_path_is_an_issue_and_validator_still_runs():
    client, _ = make()
    r = await client.post("/validate", files=files("bad.csv", "notes.txt"))
    messages = [i["message"] for i in r.json()["issues"]]
    assert r.status_code == 200 and r.json()["valid"] is False
    assert any(m.startswith("Unexpected file") for m in messages)
    assert "bad data" in messages


async def test_validate_hostile_path_is_400():
    client, _ = make()
    r = await client.post("/validate", files=files("../x.csv"))
    assert r.status_code == 400 and "Unsafe path" in r.json()["detail"]


async def test_file_over_cap_is_400():
    client, _ = make(max_file_bytes=4)
    r = await client.post("/validate", files=files("good.csv"))
    assert r.status_code == 400 and "too large" in r.json()["detail"]


async def test_contribution_success_opens_a_pr():
    client, repo = make()
    r = await client.post(
        "/contributions", data=PERSON, files=files("good.csv", "warn.csv")
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["valid"] is True and body["url"] == repo.pulls[0]["url"]
    assert set(repo.commits[0]["files"]) == {"good.csv", "warn.csv"}


async def test_invalid_contribution_is_422_and_opens_no_pr():
    client, repo = make()
    r = await client.post("/contributions", data=PERSON, files=files("bad.csv"))
    assert r.status_code == 422 and r.json()["valid"] is False
    assert repo.pulls == []


async def test_intake_error_is_422_and_opens_no_pr():
    client, repo = make()
    r = await client.post(
        "/contributions", data=PERSON, files=files("good.csv", "notes.txt")
    )
    assert r.status_code == 422 and r.json()["valid"] is False
    assert repo.pulls == []


async def test_missing_name_is_422():
    client, repo = make()
    data = {k: v for k, v in PERSON.items() if k != "name"}
    r = await client.post("/contributions", data=data, files=files("good.csv"))
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["name"]
    assert repo.pulls == []


async def test_blank_optional_fields_are_ignored():
    client, _ = make()
    data = {**PERSON, "orcid": "", "note": ""}
    r = await client.post("/contributions", data=data, files=files("good.csv"))
    assert r.status_code == 201, r.text


async def test_disabled_is_503_and_validate_still_works():
    client, _ = make(enabled=False)
    r = await client.post("/contributions", data=PERSON, files=files("good.csv"))
    assert r.status_code == 503
    assert r.json() == {"detail": "Contributions are not open yet"}
    r = await client.post("/validate", files=files("good.csv"))
    assert r.status_code == 200


async def test_rate_limit():
    client, repo = make(rate_limit=(2, 3600))
    codes = [
        (
            await client.post("/contributions", data=PERSON, files=files("good.csv"))
        ).status_code
        for _ in range(3)
    ]
    assert codes == [201, 201, 429]
    assert len(repo.pulls) == 2


async def test_queue_full_is_429():
    repo = fake(pulls=[{"branch": "contrib/old", "open": True}])
    client, _ = make(repo, max_open=1)
    r = await client.post("/contributions", data=PERSON, files=files("good.csv"))
    assert r.status_code == 429 and "wait for review" in r.json()["detail"]


async def test_sink_failure_is_502():
    client, _ = make(fake(fail_on="open_pull"))
    r = await client.post("/contributions", data=PERSON, files=files("good.csv"))
    assert r.status_code == 502
    assert r.json()["detail"].startswith("Could not open the review request")


@pytest.mark.parametrize(
    "first,second,expected",
    [("1.1.1.1, 2.2.2.2", "9.9.9.9, 2.2.2.2", 429), ("1.1.1.1", "2.2.2.2", 201)],
)
async def test_rate_limit_keys_on_last_forwarded_for(first, second, expected):
    client, _ = make(rate_limit=(1, 3600))
    post = client.post
    r1 = await post(
        "/contributions",
        data=PERSON,
        files=files("good.csv"),
        headers={"X-Forwarded-For": first},
    )
    r2 = await post(
        "/contributions",
        data=PERSON,
        files=files("good.csv"),
        headers={"X-Forwarded-For": second},
    )
    assert (r1.status_code, r2.status_code) == (201, expected)


async def test_nested_paths_keep_their_folders():
    client, repo = make()
    r = await client.post(
        "/contributions", data=PERSON, files=files("walls/01/a.csv", "walls/02/b.csv")
    )
    assert r.status_code == 201, r.text
    assert set(repo.commits[0]["files"]) == {"01/a.csv", "02/b.csv"}


async def test_validate_answers_503_when_the_validator_fails():
    async def broken(bundle):
        raise RuntimeError("dataset unreachable")

    app = FastAPI()
    pipeline = Pipeline(broken, sink(fake()))
    app.include_router(contribution_router(pipeline, allow=["*.csv"]))
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://t")
    r = await client.post("/validate", files=files("good.csv"))
    assert r.status_code == 503
    assert "cannot be checked" in r.json()["detail"]


async def test_skipped_files_show_in_the_answer_and_the_pr():
    repo = fake()
    pipeline = Pipeline(validate, sink(repo))
    app = FastAPI()
    app.include_router(contribution_router(pipeline, allow=["*.csv"], skip=["*.jpg"]))
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://t")
    up = files("good.csv") + [("files", ("photo.jpg", b"\xff\xd8", "image/jpeg"))]
    r = await client.post("/contributions", files=up, data=PERSON)
    assert r.status_code == 201
    assert [i["file"] for i in r.json()["issues"]] == ["photo.jpg"]
    assert "photo.jpg" in repo.pulls[0]["body"]
    assert list(repo.commits[0]["files"]) == ["good.csv"]


async def test_contributor_json_field_is_accepted():
    client, repo = make()
    data = {"contributor": json.dumps(PERSON), "name": "ignored"}
    r = await client.post("/contributions", data=data, files=files("good.csv"))
    assert r.status_code == 201, r.text


async def test_contributor_invalid_json_is_422():
    client, _ = make()
    r = await client.post(
        "/contributions", data={"contributor": "{not json"}, files=files("good.csv")
    )
    assert r.status_code == 422


async def test_contributor_json_is_validated():
    client, _ = make()
    bad = json.dumps({**PERSON, "email": "nope"})
    r = await client.post(
        "/contributions", data={"contributor": bad}, files=files("good.csv")
    )
    assert r.status_code == 422


async def test_ignore_case_in_router():
    up = [("files", ("X.CSV", b"a,b\n1,2\n", "text/csv"))]
    client, _ = make()
    r = await client.post("/validate", files=up)
    assert r.json()["valid"] is False
    client, _ = make(ignore_case=True)
    r = await client.post("/validate", files=up)
    assert r.json()["valid"] is True


async def test_no_state_route_without_public_state():
    client, _ = make()
    r = await client.get("/contributions/x/state")
    assert r.status_code in (404, 405)


def signed_in(person):
    async def identity():
        return person

    return identity


async def test_identity_overrides_form_name_email_and_fields():
    grace = Person(
        "g-1", "Grace", "grace@example.org", fields={"institution": "ETH Zurich"}
    )
    client, repo = make(identity=signed_in(grace))
    r = await client.post("/contributions", data=PERSON, files=files("good.csv"))
    assert r.status_code == 201, r.text
    assert repo.pulls[0]["title"] == "Data contribution: Grace (ETH Zurich)"
    message = repo.commits[0]["message"]
    assert "grace@example.org" in message and "ada@example.org" not in message
    assert "Submitter-id: g-1" in message


async def test_with_identity_a_visitor_gets_401():
    client, repo = make(identity=signed_in(None))
    r = await client.post("/contributions", data=PERSON, files=files("good.csv"))
    assert r.status_code == 401 and repo.pulls == []
    # /validate stays open to each visitor.
    assert (await client.post("/validate", files=files("good.csv"))).status_code == 200


async def test_a_person_who_is_not_a_contributor_gets_403():
    client, repo = make(identity=signed_in(Person("p-1", contributor=False)))
    r = await client.post("/contributions", data=PERSON, files=files("good.csv"))
    assert r.status_code == 403 and repo.pulls == []


async def test_blank_identity_value_keeps_form_value():
    client, repo = make(identity=signed_in(Person("p-1", name=" ")))
    r = await client.post("/contributions", data=PERSON, files=files("good.csv"))
    assert r.status_code == 201, r.text
    assert repo.pulls[0]["title"] == "Data contribution: Ada (EPFL)"


async def test_without_identity_no_trailer_of_the_owner():
    client, repo = make()
    r = await client.post("/contributions", data=PERSON, files=files("good.csv"))
    assert r.status_code == 201
    assert "Submitter-id" not in repo.commits[0]["message"]


async def test_the_cap_per_account_is_429():
    repo = fake()
    client, _ = make(repo, identity=signed_in(Person("p-1")))
    s = sink(repo)
    for i in range(5):
        bundle = {f"{i}.csv": b"x"}
        await s.submit(bundle, Contributor(**PERSON), Report([]), person=Person("p-1"))
    r = await client.post("/contributions", data=PERSON, files=files("good.csv"))
    assert r.status_code == 429 and "your contributions" in r.json()["detail"]


async def test_a_refusal_of_the_sink_is_422_with_its_issues():
    repo = fake()
    repo.files["good.csv"] = b"old"
    client, _ = make(repo)
    r = await client.post(
        "/contributions", data=PERSON, files=files("good.csv", "warn.csv")
    )
    assert r.status_code == 422
    assert r.json()["valid"] is False
    assert r.json()["issues"] == [
        {
            "message": "This file already exists in the data repository",
            "file": "good.csv",
            "row": None,
            "column": None,
            "value": None,
            "severity": "error",
        }
    ]
    assert repo.pulls == []


async def test_a_duplicate_id_is_422_with_the_default_prepare():
    from enacit4r_contrib.prepare import merge_tables

    repo = fake()
    repo.files["table.csv"] = b"a,b\n1,9\n"
    repo.files[".contrib.toml"] = b'[[tables]]\npath = "table.csv"\nid_column = "a"'
    client, _ = make(repo, prepare=merge_tables)
    r = await client.post("/contributions", data=PERSON, files=files("table.csv"))
    assert r.status_code == 422, r.text
    (issue,) = r.json()["issues"]
    assert issue["message"] == "Identifier 1 already exists in the data repository"
    assert (issue["file"], issue["row"]) == ("table.csv", 2)


async def test_no_contrib_toml_is_502():
    client, repo = make(FakeRepo())
    r = await client.post("/contributions", data=PERSON, files=files("good.csv"))
    assert r.status_code == 502 and repo.pulls == []


# Files on disk: each request writes to its own folder in `tmpdir`, then removes it.


def _disk(tmp_path, repo=None, check=validate, **kw):
    repo = repo or fake()
    pipeline = Pipeline(check, sink(repo))
    app = FastAPI()
    app.include_router(
        contribution_router(pipeline, allow=["*.csv"], tmpdir=str(tmp_path), **kw)
    )
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://t")
    return client, repo


async def test_the_validator_reads_files_from_disk_then_they_are_removed(tmp_path):
    seen = {}

    async def check(bundle):
        seen["bundle"] = type(bundle).__name__
        seen["on disk"] = [f.name for f in tmp_path.iterdir()]
        return await validate(bundle)

    client, repo = _disk(tmp_path, check=check)
    r = await client.post("/validate", files=files("good.csv"))
    assert r.status_code == 200
    assert seen["bundle"] == "FileBundle" and len(seen["on disk"]) == 1
    assert list(tmp_path.iterdir()) == []
    r = await client.post("/contributions", data=PERSON, files=files("good.csv"))
    assert r.status_code == 201
    assert repo.commits[0]["files"]["good.csv"] == b"a,b\n1,2\n"
    assert list(tmp_path.iterdir()) == []


async def test_a_zip_upload_goes_through_the_disk(tmp_path):
    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w") as zf:
        zf.writestr("up/good.csv", b"a,b\n1,2\n")
        zf.writestr("up/warn.csv", b"a,b\n1,2\n")
    upload = [("files", ("up.zip", zipped.getvalue(), "application/zip"))]
    client, repo = _disk(tmp_path)
    r = await client.post("/contributions", data=PERSON, files=upload)
    assert r.status_code == 201, r.text
    assert len(repo.commits[0]["files"]) == 2
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "case",
    ["sink fails", "validator fails", "too large", "invalid", "bad contributor"],
)
async def test_the_files_are_removed_when_a_request_fails(tmp_path, case):
    async def broken(bundle):
        raise RuntimeError("down")

    repo = fake(fail_on="open_pull") if case == "sink fails" else None
    check = broken if case == "validator fails" else validate
    kw = {"max_total_bytes": 10} if case == "too large" else {}
    client, _ = _disk(tmp_path, repo, check=check, **kw)
    names = {"invalid": ("good.csv", "bad.csv"), "too large": ("a.csv", "b.csv")}
    names = names.get(case, ("good.csv",))
    person = {**PERSON, "email": "nope"} if case == "bad contributor" else PERSON
    r = await client.post("/contributions", data=person, files=files(*names))
    assert r.status_code >= 400
    r = await client.post("/validate", files=files(*names))
    assert list(tmp_path.iterdir()) == []


async def test_the_total_limit_is_configurable(tmp_path):
    client, _ = _disk(tmp_path, max_total_bytes=10)
    r = await client.post("/validate", files=files("a.csv", "b.csv"))
    assert r.status_code == 400 and "Upload too large" in r.json()["detail"]
    client, _ = _disk(tmp_path, max_total_bytes=16)
    assert (await client.post("/validate", files=files("a.csv", "b.csv"))).is_success


def test_default_limits_take_a_large_archive():
    assert MAX_FILE_BYTES == 2**30 and MAX_TOTAL_BYTES == 2 * 2**30


async def test_default_file_limit_is_5000(tmp_path):
    # More than the 1000 parts that Starlette accepts by default.
    client, _ = _disk(tmp_path)
    r = await client.post("/validate", files=files(*(f"{i}.csv" for i in range(5000))))
    assert r.status_code == 200, r.text
    r = await client.post("/validate", files=files(*(f"{i}.csv" for i in range(5001))))
    assert r.status_code == 400 and "Too many files" in r.json()["detail"]
