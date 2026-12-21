import re

import pytest
from pydantic import ValidationError

from enacit4r_contrib import (
    Caps,
    Contributor,
    Issue,
    Person,
    Pipeline,
    QueueFull,
    Receipt,
)
from enacit4r_contrib.repo import BranchExists
from enacit4r_contrib.testing import FakeRepo

ADA = Contributor(name="Ada", email="ada@example.org", institution="EPFL")
PERSON = {"name": "Ada", "email": "ada@example.org", "institution": "EPFL"}


class RecordingSink:
    """A sink of 0.9.0: no `person`, no `person_id`."""

    def __init__(self, open_now=0):
        self.open_now = open_now
        self.calls = []

    async def submit(self, bundle, contributor, report):
        self.calls.append((bundle, contributor, report))
        return Receipt("r1", "https://example.org/r1")

    async def open_count(self):
        return self.open_now


class PersonSink(RecordingSink):
    """A sink for a project with an `identity`."""

    def __init__(self, open_now=0, mine=0):
        super().__init__(open_now)
        self.mine = mine
        self.persons = []

    async def submit(self, bundle, contributor, report, *, person=None):
        self.persons.append(person)
        return await super().submit(bundle, contributor, report)

    async def open_count(self, person_id=None):
        return self.open_now if person_id is None else self.mine


def validator(*issues):
    async def validate(bundle):
        return list(issues)

    return validate


async def test_check_returns_the_validator_issues():
    bad = Issue("bad")
    report = await Pipeline(validator(bad), RecordingSink()).check({"a": b""})
    assert report.issues == [bad] and not report.valid


async def test_invalid_report_skips_the_sink():
    sink = RecordingSink()
    report, receipt = await Pipeline(validator(Issue("bad")), sink).submit({}, ADA)
    assert receipt is None and not report.valid
    assert sink.calls == []


async def test_intake_warnings_come_first_and_reach_the_sink():
    sink = RecordingSink()
    intake = Issue("skipped", severity="warning")
    found = Issue("odd", severity="warning")
    report, receipt = await Pipeline(validator(found), sink).submit({}, ADA, [intake])
    assert report.issues == [intake, found]
    assert receipt == Receipt("r1", "https://example.org/r1")
    assert sink.calls[0][2].issues == [intake, found]


async def test_full_queue_raises():
    sink = RecordingSink(open_now=2)
    with pytest.raises(QueueFull):
        await Pipeline(validator(), sink, max_open=2).submit({}, ADA)
    assert sink.calls == []


async def test_below_max_open_submits():
    sink = RecordingSink(open_now=1)
    _, receipt = await Pipeline(validator(), sink, max_open=2).submit({}, ADA)
    assert receipt.id == "r1"


@pytest.mark.parametrize(
    "change",
    [
        {"orcid": "0000-0002-1825-009"},
        {"orcid": "0000-0002-1825-009Y"},
        {"email": "not-an-email"},
        {"email": "a b@example.org"},
        {"name": "Ada\nLovelace"},
        {"institution": "EPFL\rENAC"},
        {"note": "x" * 2001},
        {"name": ""},
    ],
)
def test_contributor_rejects(change):
    with pytest.raises(ValidationError):
        Contributor(**{**PERSON, **change})


def test_contributor_accepts_and_strips():
    c = Contributor(
        name="  Ada Lovelace ",
        email=" ada@example.org\n",
        institution="EPFL",
        orcid="0000-0002-1825-009X",
        note="first line\nsecond line",
    )
    assert c.name == "Ada Lovelace" and c.email == "ada@example.org"
    assert c.note == "first line\nsecond line"
    assert Contributor(**PERSON, note="x" * 2000).note == "x" * 2000


async def test_fake_repo_get_file():
    repo = FakeRepo(files={"a.txt": b"main"}, branches={"dev": {"a.txt": b"dev"}})
    assert await repo.get_file("a.txt") == b"main"
    assert await repo.get_file("a.txt", ref="dev") == b"dev"
    assert await repo.get_file("a.txt", ref="unknown") == b"main"
    with pytest.raises(FileNotFoundError):
        await repo.get_file("missing.txt")


async def test_fake_repo_branch_commit_carries_base_files():
    repo = FakeRepo(files={"schema.json": b"{}"})
    sha = await repo.create_branch_commit("b1", "main", {"new.csv": b"1"}, "msg")
    assert re.fullmatch(r"[0-9a-f]{40}", sha)
    assert repo.branches["b1"] == {"schema.json": b"{}", "new.csv": b"1"}
    assert await repo.get_file("new.csv", ref="b1") == b"1"
    await repo.create_branch_commit("b2", "b1", {"more.csv": b"2"}, "msg")
    assert set(repo.branches["b2"]) == {"schema.json", "new.csv", "more.csv"}
    assert repo.commits[0] == {
        "branch": "b1",
        "base": "main",
        "message": "msg",
        "files": {"new.csv": b"1"},
        "deletions": [],
        "sha": sha,
    }
    with pytest.raises(BranchExists):
        await repo.create_branch_commit("b1", "main", {}, "again")


async def test_fake_repo_pulls_and_cleanup():
    repo = FakeRepo()
    await repo.create_branch_commit("b1", "main", {}, "msg")
    pull = await repo.open_pull("b1", "main", "T", "body")
    assert (pull.number, pull.url) == (1, "https://github.test/pull/1")
    await repo.request_reviewers(1, ["alice"])
    assert repo.reviewers == {1: ["alice"]}
    assert await repo.open_pull_heads() == ["b1"]
    await repo.delete_branch("b1")
    assert repo.branches == {} and repo.deleted == ["b1"]


@pytest.mark.parametrize(
    "method,args",
    [
        ("get_file", ("a",)),
        ("create_branch_commit", ("b", "main", {}, "m")),
        ("head", ("main",)),
        ("tree", ("main",)),
        ("open_pull", ("b", "main", "t", "")),
        ("request_reviewers", (1, [])),
        ("open_pull_heads", ()),
        ("delete_branch", ("b",)),
    ],
)
async def test_fake_repo_fail_on(method, args):
    repo = FakeRepo(fail_on=method)
    with pytest.raises(RuntimeError, match=method):
        await getattr(repo, method)(*args)


# The person, the cap per account, and the caps.

ANN = Person("ann-1", "Ann", "ann@example.org")


async def test_the_person_goes_to_the_sink_only_when_there_is_one():
    sink = PersonSink()
    await Pipeline(validator(), sink).submit({}, ADA, person=ANN)
    assert sink.persons == [ANN]
    # A sink of 0.9.0 still works without an `identity`.
    old = RecordingSink()
    _, receipt = await Pipeline(validator(), old).submit({}, ADA)
    assert receipt.id == "r1"


async def test_the_cap_per_account():
    sink = PersonSink(mine=5)
    pipeline = Pipeline(validator(), sink, max_open_per_person=5)
    with pytest.raises(QueueFull, match="your contributions"):
        await pipeline.submit({}, ADA, person=ANN)
    assert sink.calls == []
    # It does not count for a curator, or with no person.
    curator = Person("cur-1", curator=True)
    await pipeline.submit({}, ADA, person=curator)
    await Pipeline(validator(), PersonSink(mine=99)).submit({}, ADA)
    assert len(sink.calls) == 1


async def test_the_full_queue_comes_before_the_cap_per_account():
    sink = PersonSink(open_now=25, mine=5)
    with pytest.raises(QueueFull, match="Too many contributions wait"):
        await Pipeline(validator(), sink).submit({}, ADA, person=ANN)


@pytest.mark.parametrize("bad", ["", "ada@example.org", "Ada Lovelace", "a\tb"])
def test_a_person_id_is_not_an_address(bad):
    with pytest.raises(ValueError):
        Person(bad)


async def test_the_caps_run_before_the_validator(monkeypatch):
    calls = []

    def check_caps(bundle, caps):
        calls.append(("caps", caps))
        return [Issue("too big", file="a.csv")]

    def cut_issues(issues, caps):
        calls.append(("cut", len(issues)))
        return list(issues)

    async def validate(bundle):
        calls.append(("validator",))
        return []

    monkeypatch.setattr("enacit4r_contrib.pipeline.check_caps", check_caps)
    monkeypatch.setattr("enacit4r_contrib.pipeline.cut_issues", cut_issues)
    caps = Caps(csv_cells=10)
    pipeline = Pipeline(validate, RecordingSink(), caps=caps)
    report = await pipeline.check({"a.csv": b""})
    # A file over a cap never reaches the validator.
    assert calls == [("caps", caps), ("cut", 1)]
    assert [i.message for i in report.issues] == ["too big"]
    calls.clear()
    intake = Issue("skipped", severity="warning")
    report, receipt = await pipeline.submit({"a.csv": b""}, ADA, [intake])
    assert receipt is None and report.issues == [intake, Issue("too big", "a.csv")]
    assert calls == [("caps", caps), ("cut", 2)]


async def test_no_caps():
    calls = []

    async def validate(bundle):
        calls.append("validator")
        return []

    await Pipeline(validate, RecordingSink(), caps=None).check({"a.csv": b""})
    assert calls == ["validator"]


def test_the_caps_do_nothing_yet():
    from enacit4r_contrib.caps import check_caps, cut_issues

    issues = [Issue("x")] * 3
    assert check_caps({"a.csv": b"x" * 100}, Caps(csv_bytes=1)) == []
    assert cut_issues(issues, Caps(issues=1)) == issues
