import asyncio
import re
from datetime import date
from pathlib import Path

import pytest

from enacit4r_contrib import (
    Contributor,
    Issue,
    NotAContribution,
    NotAllowed,
    Person,
    Refused,
    Report,
)
from enacit4r_contrib.bundle import FileBundle, kept_files, source
from enacit4r_contrib.contributions import read_contribution
from enacit4r_contrib.ingest import IngestError, Plan, next_number
from enacit4r_contrib.prepare import Changes, merge_tables
from enacit4r_contrib.refresh import refresh_one
from enacit4r_contrib.repo import Blob, BranchMoved, blob_sha
from enacit4r_contrib.sinks import PullReceipt, PullRequestSink, build_pr_body, slug
from enacit4r_contrib.tables import TableError
from enacit4r_contrib.testing import FakeRepo
from enacit4r_contrib.trailers import (
    INSTITUTION,
    ORCID,
    SUBMITTED_BY,
    SUBMITTER_ID,
    parse_trailers,
)

ADA = Contributor(name="Ada Lovelace", email="ada@example.org", institution="EPFL")
BUNDLE = {"data/a.csv": b"id\n1\n", "readme.md": b"hi"}
EMPTY = Report([])
TOML = b"""
[[tables]]
path = "data/a.csv"

[[tables]]
path = "data/refs.csv"
id_column = "Nref"
"""


def fake(**kwargs):
    files = {
        ".contrib.toml": TOML,
        "data/a.csv": b"id\n0\n",
        "data/refs.csv": b"Nref,doi\n1,x\n",
        "tools/load.py": b"print()\n",
    }
    return FakeRepo(files=files, **kwargs)


def sink(repo, **kwargs):
    return PullRequestSink(
        repo, base="main", today=lambda: date(2026, 11, 19), **kwargs
    )


def merge(repo, number):
    """Fake the merge of a pull request that is up to date."""
    pull = repo.pulls[number - 1]
    repo.files = dict(repo.branches[pull["branch"]])
    pull["open"] = False


async def refused(coro):
    with pytest.raises(Refused) as e:
        await coro
    return [(i.file, i.message) for i in e.value.issues]


def nothing_written(repo):
    return not (repo.branches or repo.commits or repo.pulls or repo.deleted)


async def test_submit_commits_files_and_opens_a_pull():
    repo = fake()
    receipt = await sink(repo).submit(BUNDLE, ADA, EMPTY)

    assert re.match(r"^2026-11-19-ada-lovelace-[0-9a-f]{6}$", receipt.id)
    commit = repo.commits[0]
    branch = f"contrib/{receipt.id}"
    assert commit["branch"] == branch
    assert commit["base"] == "main"
    assert commit["files"] == {"data/a.csv": b"id\n0\n1\n", "readme.md": b"hi"}
    assert "author_name" not in commit  # the contributor is not the git author
    assert parse_trailers(commit["message"]) == {
        SUBMITTED_BY: ["Ada Lovelace <ada@example.org>"],
        INSTITUTION: ["EPFL"],
    }
    assert ORCID not in parse_trailers(commit["message"])
    pull = repo.pulls[0]
    assert pull["title"] == "Data contribution: Ada Lovelace (EPFL)"
    assert receipt == PullReceipt(receipt.id, pull["url"], 1, repo.heads[branch])
    assert repo.reviewers == {}


async def test_the_person_goes_in_a_trailer():
    repo = fake()
    await sink(repo).submit(BUNDLE, ADA, EMPTY, person=Person("4f1c"))
    assert parse_trailers(repo.commits[0]["message"])[SUBMITTER_ID] == ["4f1c"]


async def test_one_contribution_adds_rows_to_several_tables():
    repo = fake()
    bundle = {"data/a.csv": b"id\n1\n2\n", "data/refs.csv": b"doi,Nref\ny,2\n"}
    await sink(repo).submit(bundle, ADA, EMPTY)
    assert len(repo.pulls) == 1
    assert repo.commits[0]["files"] == {
        "data/a.csv": b"id\n0\n1\n2\n",
        "data/refs.csv": b"Nref,doi\n1,x\n2,y\n",
    }


# Ids that are a counter: the project gives them in `prepare`.


async def number_rows(bundle, base, taken):
    """Each line of `names.txt` is a new row of refs.csv, with the next number."""
    start = next_number(taken.ids("data/refs.csv"))
    names = bundle["names.txt"].decode().split()
    plan = Plan()
    plan.append("data/refs.csv", [[str(start + i), n] for i, n in enumerate(names)])
    for i, _ in enumerate(names):
        plan.create(f"photos/{start + i:04}.jpg", source(bundle, "photo.jpg"))
    plan.note(f"{len(names)} new references")
    return await plan.changes(base)


async def test_two_uploads_at_the_same_time_get_two_numbers(tmp_path):
    repo = fake()
    s = sink(repo, prepare=number_rows)

    async def send(names):
        bundle = FileBundle(tmp_path)
        bundle.add("names.txt", names)
        bundle.add("photo.jpg", b"\xff\xd8")
        return await s.submit(bundle, ADA, EMPTY)

    await asyncio.gather(send(b"y"), send(b"z"))
    files = [c["files"] for c in repo.commits]
    assert [set(f) for f in files] == [
        {"data/refs.csv", "photos/0002.jpg"},
        {"data/refs.csv", "photos/0003.jpg"},
    ]
    # Each one starts from the base branch, without the rows of the other.
    assert files[0]["data/refs.csv"] == b"Nref,doi\n1,x\n2,y\n"
    assert files[1]["data/refs.csv"] == b"Nref,doi\n1,x\n3,z\n"
    assert "- 1 new references" in repo.pulls[0]["body"]


async def test_the_number_is_not_given_again_after_a_merge_or_by_another_process():
    repo = fake()
    bundle = {"names.txt": b"y", "photo.jpg": b"\xff"}
    await sink(repo, prepare=number_rows).submit(bundle, ADA, EMPTY)
    # A new sink has no memory: it reads the open contributions.
    await sink(repo, prepare=number_rows).submit(bundle, ADA, EMPTY)
    merge(repo, 1)
    await sink(repo, prepare=number_rows).submit(bundle, ADA, EMPTY)
    numbers = [c["files"]["data/refs.csv"].splitlines()[-1] for c in repo.commits]
    assert numbers == [b"2,y", b"3,y", b"4,y"]


async def test_a_closed_contribution_gives_its_ids_back():
    repo = fake()
    s = sink(repo)
    await s.submit(BUNDLE, ADA, EMPTY)
    repo.pulls[0]["open"] = False
    await s.submit(BUNDLE, ADA, EMPTY)
    assert len(repo.pulls) == 2


async def test_a_pull_request_that_the_list_misses_counts():
    class Late(FakeRepo):
        """The list of the host is late."""

        async def open_pulls(self, base=None, *, limit=100):
            return []

    repo = Late(files=fake().files)
    s = sink(repo)
    await s.submit(BUNDLE, ADA, EMPTY)
    assert await s.open_count() == 1
    assert await refused(s.submit(BUNDLE, ADA, EMPTY)) == [
        ("data/a.csv", "Identifier 1 is in a contribution that waits for review")
    ]


async def test_the_list_of_pulls_is_read_before_the_head_of_the_base():
    repo = fake()
    calls = []
    for name in ("open_pulls", "head"):
        method = getattr(repo, name)

        def record(*args, name=name, method=method, **kwargs):
            calls.append(name)
            return method(*args, **kwargs)

        setattr(repo, name, record)
    await sink(repo).submit(BUNDLE, ADA, EMPTY)
    assert calls[:2] == ["open_pulls", "head"]


async def test_the_rows_of_an_open_contribution_are_read_once():
    repo = fake()
    s = sink(repo)
    for i in (1, 2):
        await s.submit({"data/a.csv": b"id\n%d\n" % i}, ADA, EMPTY)
    read = []
    tree = repo.tree

    async def recording_tree(ref):
        read.append(ref)
        return await tree(ref)

    repo.tree = recording_tree
    await s.submit({"data/a.csv": b"id\n3\n"}, ADA, EMPTY)
    heads = [repo.heads[p["branch"]] for p in repo.pulls]
    assert heads[0] not in read and heads[1] in read


async def test_a_fork_and_another_base_take_no_id():
    repo = fake()
    s = sink(repo)
    await s.submit(BUNDLE, ADA, EMPTY)
    repo.pulls[0]["fork"] = True
    await s.submit(BUNDLE, ADA, EMPTY)
    repo.pulls[1]["base"] = "dev"
    await s.submit(BUNDLE, ADA, EMPTY)


async def test_a_contribution_older_than_contrib_toml_is_read_with_the_new_list():
    repo = fake()
    del repo.files[".contrib.toml"]
    old = {"data/a.csv": b"id\n0\n5\n"}
    await repo.create_branch_commit("contrib/old", "main", old, "old")
    await repo.open_pull("contrib/old", "main", "Old", "")
    s = sink(repo)
    with pytest.raises(TableError, match="has no .contrib.toml"):
        await s.submit(BUNDLE, ADA, EMPTY)
    repo.files = {**repo.files, ".contrib.toml": TOML}
    assert await refused(s.submit({"data/a.csv": b"id\n5\n"}, ADA, EMPTY)) == [
        ("data/a.csv", "Identifier 5 is in a contribution that waits for review")
    ]


async def test_an_open_contribution_that_we_cant_read_stops_the_submit():
    repo = fake()
    s = sink(repo)
    await s.submit(BUNDLE, ADA, EMPTY)
    branch = repo.pulls[0]["branch"]
    broken = {"data/a.csv": b"nope\n1\n"}
    await repo.commit_on_branch(branch, repo.heads[branch], broken, "by hand")
    with pytest.raises(TableError, match="pull request #1"):
        await s.submit({"data/a.csv": b"id\n9\n"}, ADA, EMPTY)
    assert len(repo.pulls) == 1


# What the sink refuses, before it writes anything.


async def test_duplicate_ids_make_no_branch():
    repo = fake()
    bundle = {"data/a.csv": b"id\n0\n7\n"}
    assert await refused(sink(repo).submit(bundle, ADA, EMPTY)) == [
        ("data/a.csv", "Identifier 0 already exists in the data repository")
    ]
    assert nothing_written(repo)


async def test_the_bundle_needs_a_table():
    repo = fake()
    issues = await refused(sink(repo).submit({"readme.md": b"hi"}, ADA, EMPTY))
    assert "data/a.csv, data/refs.csv" in issues[0][1]
    assert nothing_written(repo)


async def test_a_file_that_exists_is_refused():
    repo = fake()
    repo.files["readme.md"] = b"old"
    assert await refused(sink(repo).submit(BUNDLE, ADA, EMPTY)) == [
        ("readme.md", "This file already exists in the data repository")
    ]
    assert nothing_written(repo)


@pytest.mark.parametrize("path", ["tools", "data/a.csv/x.csv"])
async def test_a_file_never_replaces_a_folder(path):
    repo = fake()
    issues = await refused(sink(repo).submit({**BUNDLE, path: b"x"}, ADA, EMPTY))
    assert (path, "A folder and a file have the same path") in issues
    assert nothing_written(repo)


PROTECTED = [
    ".github/workflows/x.yml",
    "data/.gitattributes",
    ".gitmodules",
    ".contrib.toml",
    "tools/new.py",
    "Tools/New.py",
    "makefile",
    "../x.csv",
    "/etc/x.csv",
]


def refuses(path, repo):
    return sink(repo, protected=["tools/*", "Makefile"]), [
        (path, "This path is protected")
    ]


@pytest.mark.parametrize("path", PROTECTED)
async def test_submit_refuses_a_protected_path_of_the_upload(path):
    repo = fake()
    s, expected = refuses(path, repo)
    assert await refused(s.submit({**BUNDLE, path: b"x"}, ADA, EMPTY)) == expected
    assert nothing_written(repo)


@pytest.mark.parametrize("path", PROTECTED)
async def test_submit_refuses_a_protected_path_that_prepare_gives(path):
    repo = fake()
    s, expected = refuses(path, repo)

    async def prepare(bundle, base, taken):
        return Changes({path: b"x"})

    s.prepare = prepare
    assert await refused(s.submit(BUNDLE, ADA, EMPTY)) == expected
    assert nothing_written(repo)


@pytest.mark.parametrize("path", PROTECTED)
@pytest.mark.parametrize("kind", ["files", "deletions"])
async def test_propose_refuses_a_protected_path(path, kind):
    repo = fake()
    s, expected = refuses(path, repo)

    async def make(base, taken):
        return Changes({path: b"x"}) if kind == "files" else Changes({}, [path])

    assert await refused(s.propose("withdraw/1", make, title="T")) == expected
    assert nothing_written(repo)


def gives(files, deletions=()):
    async def prepare(bundle, base, taken):
        return Changes(files, deletions)

    return prepare


@pytest.mark.parametrize(
    "table,message",
    [
        (b"id\n0\n0\n", "Identifier 0 already exists in the data repository"),
        (b"id\n0\n4\n4\n", "Identifier 4 appears twice"),
        (b"id,x\n0,\n1,\n ,y\n", "The header rows are not the ones of the table: x"),
    ],
)
async def test_the_table_of_prepare_is_checked(table, message):
    repo = fake()
    s = sink(repo, prepare=gives({"data/a.csv": table}))
    issues = await refused(s.submit(BUNDLE, ADA, EMPTY))
    assert len(issues) == 1 and issues[0][1].startswith(message)
    assert nothing_written(repo)


async def test_a_new_row_of_prepare_needs_an_id():
    repo = fake()
    s = sink(repo, prepare=gives({"data/refs.csv": b"Nref,doi\n1,x\n,y\n"}))
    assert await refused(s.submit(BUNDLE, ADA, EMPTY)) == [
        ("data/refs.csv", "A new row has an empty 'Nref'")
    ]


@pytest.mark.parametrize(
    "prepare,error",
    [
        (gives({"data/refs.csv": b"Nref,doi\n1,changed\n"}), TableError),
        (gives({"data/refs.csv": b"Nref,doi\n"}), TableError),
        (gives({"new.csv": b"x"}, ["data/refs.csv"]), ValueError),
        (gives({}), ValueError),
    ],
)
async def test_a_bug_of_prepare_is_an_error_and_writes_nothing(prepare, error):
    repo = fake()
    with pytest.raises(error):
        await sink(repo, prepare=prepare).submit(BUNDLE, ADA, EMPTY)
    assert nothing_written(repo)


async def test_an_ingest_error_of_prepare_is_refused():
    async def prepare(bundle, base, taken):
        raise IngestError("No photo for W1")

    repo = fake()
    s = sink(repo, prepare=prepare)
    assert await refused(s.submit(BUNDLE, ADA, EMPTY)) == [(None, "No photo for W1")]


# A withdrawal, or another change by the project.


async def withdraw_ref(base, taken):
    plan = Plan()
    plan.rewrite_rows("data/refs.csv", lambda r: [r[0], ""] if r[0] == "1" else r)
    plan.delete("photos/0001.jpg")
    plan.note("The number 1 stays taken")
    return await plan.changes(base)


async def test_a_withdrawal_changes_rows_and_deletes_files_with_no_checkout():
    repo = fake()
    repo.files["photos/0001.jpg"] = b"\xff"
    receipt = await sink(repo).propose(
        "withdraw/1", withdraw_ref, title="Withdraw 1", body="Wrong data\n/merge @bob"
    )
    tree = repo.branches["withdraw/1"]
    assert tree["data/refs.csv"] == b"Nref,doi\n1,\n"
    assert "photos/0001.jpg" not in tree and "data/a.csv" in tree
    assert repo.commits[0]["deletions"] == ["photos/0001.jpg"]
    assert repo.commits[0]["message"] == "Withdraw 1"
    pull = repo.pulls[0]
    assert receipt == PullReceipt(
        "withdraw/1", pull["url"], 1, repo.heads["withdraw/1"]
    )
    assert pull["title"] == "Withdraw 1"
    lines = pull["body"].splitlines()
    assert lines[:2] == ["> Wrong data", "> /merge @\u200bbob"]
    assert "- The number 1 stays taken" in lines


async def test_a_withdrawal_is_not_in_the_queue():
    repo = fake()
    repo.files["photos/0001.jpg"] = b"\xff"
    s = sink(repo)
    await s.propose("withdraw/1", withdraw_ref, title="W")
    assert await s.open_count() == 0


async def test_the_same_withdrawal_twice_is_refused_and_keeps_the_first():
    repo = fake()
    repo.files["photos/0001.jpg"] = b"\xff"
    s = sink(repo)
    await s.propose("withdraw/1", withdraw_ref, title="W")
    issues = await refused(s.propose("withdraw/1", withdraw_ref, title="W"))
    assert "withdraw/1 exists" in issues[0][1]
    assert "withdraw/1" in repo.branches and len(repo.pulls) == 1


async def test_a_failed_commit_of_propose_deletes_no_branch():
    # The branch can be the one of an open pull request.
    repo = fake(fail_on="create_branch_commit")
    repo.files["photos/0001.jpg"] = b"\xff"
    with pytest.raises(RuntimeError):
        await sink(repo).propose("withdraw/1", withdraw_ref, title="W")
    assert repo.deleted == []


async def test_propose_does_not_take_the_branch_of_a_contribution():
    repo = fake()
    with pytest.raises(ValueError, match="contrib/"):
        await sink(repo).propose("contrib/x", withdraw_ref, title="W")
    assert nothing_written(repo)


# Reviewers, failures and counts.


async def test_reviewers_are_requested():
    repo = fake()
    await sink(repo, reviewers=("alice", "bob")).submit(BUNDLE, ADA, EMPTY)
    assert repo.reviewers == {1: ["alice", "bob"]}


async def test_reviewers_can_be_a_function():
    async def admins():
        return ["carol"]

    repo = fake()
    await sink(repo, reviewers=admins).submit(BUNDLE, ADA, EMPTY)
    assert repo.reviewers == {1: ["carol"]}


async def test_reviewer_failure_does_not_raise():
    async def broken():
        raise OSError("down")

    repo = fake(fail_on="request_reviewers")
    receipt = await sink(repo, reviewers=("alice",)).submit(BUNDLE, ADA, EMPTY)
    assert receipt.url == repo.pulls[0]["url"]
    bundle = {"data/a.csv": b"id\n2\n"}
    receipt = await sink(repo, reviewers=broken).submit(bundle, ADA, EMPTY)
    assert receipt.url == repo.pulls[1]["url"]


@pytest.mark.parametrize("method", ["open_pull", "create_branch_commit"])
async def test_failure_deletes_the_branch_and_reraises(method):
    repo = fake(fail_on=method)
    with pytest.raises(RuntimeError, match=method):
        await sink(repo).submit(BUNDLE, ADA, EMPTY)
    assert len(repo.deleted) == 1
    assert repo.deleted[0].startswith("contrib/2026-11-19-")
    assert repo.branches == {}


async def test_delete_failure_keeps_the_original_error():
    repo = fake(fail_on="open_pull")

    async def broken_delete(branch):
        raise OSError("gone")

    repo.delete_branch = broken_delete
    with pytest.raises(RuntimeError, match="open_pull"):
        await sink(repo).submit(BUNDLE, ADA, EMPTY)


async def test_the_commit_is_on_the_version_that_prepare_saw():
    repo = fake()

    async def prepare(bundle, base, taken):
        repo.files = {**repo.files, "late.csv": b"merged in between"}
        return Changes({"new.csv": b"x"})

    await sink(repo, prepare=prepare).submit(BUNDLE, ADA, EMPTY)
    assert "late.csv" not in repo.branches[repo.pulls[0]["branch"]]


async def test_open_count_counts_only_its_prefix_and_no_fork():
    repo = fake()
    s = sink(repo)
    await s.submit(BUNDLE, ADA, EMPTY)
    await repo.open_pull("feature/x", "main", "other", "")
    await sink(repo, branch_prefix="other/").submit(BUNDLE, ADA, EMPTY)
    assert await s.open_count() == 1
    repo.pulls[0]["fork"] = True
    assert await s.open_count() == 0


async def test_open_count_of_one_person():
    repo = fake()
    s = sink(repo)
    for i, person in enumerate([Person("ada"), Person("bob"), Person("ada"), None]):
        bundle = {"data/a.csv": b"id\n%d\n" % (i + 1)}
        await s.submit(bundle, ADA, EMPTY, person=person)
    assert await s.open_count() == 4
    assert [await s.open_count(p) for p in ("ada", "bob", "eve")] == [2, 1, 0]
    repo.fail_on = "pull_commits"  # the owners are in memory now
    repo.pulls[0]["open"] = False
    assert await s.open_count("ada") == 1


async def test_a_local_file_goes_to_the_repo_as_a_path(tmp_path):
    """The sink never reads a photo, so the memory does not grow."""
    bundle = FileBundle(tmp_path)
    bundle.add("data/a.csv", b"id\n1\n")
    bundle.add("photo.jpg", b"\xff\xd8")
    repo = fake()
    given = {}
    create = repo.create_branch_commit

    async def recording(branch, base, files, message, **kwargs):
        given.update(files)
        return await create(branch, base, files, message, **kwargs)

    repo.create_branch_commit = recording
    await sink(repo).submit(bundle, ADA, EMPTY)
    assert isinstance(given["photo.jpg"], Path)
    assert given["photo.jpg"] == bundle.path("photo.jpg")


def test_slug():
    assert slug("Ève Ñoño") == "eve-nono"
    assert slug("北京") == "contribution"
    assert slug("  --Ada  Lovelace!!  ") == "ada-lovelace"
    long = slug("a" * 39 + " b" * 10)
    assert len(long) <= 40 and not long.endswith("-")
    assert slug("x" * 100) == "x" * 40


def test_pr_body_breaks_mentions_but_not_emails():
    c = ADA.model_copy(
        update={"note": "Thanks @octocat!\nSecond line", "orcid": "0000-0002-1825-0097"}
    )
    report = Report(
        [
            Issue(
                "odd value", file="data/a.csv", row=3, column="x", severity="warning"
            ),
            Issue("blocking", severity="error"),
        ]
    )
    body = build_pr_body(c, list(BUNDLE), report, ["see @bob\n/merge"])
    assert "@\u200boctocat" in body and "@octocat" not in body
    assert "ada@example.org" in body
    assert "0000-0002-1825-0097" in body
    assert "> Thanks" in body and "> Second line" in body
    assert "<details>" in body and "data/a.csv" in body and "readme.md" in body
    assert "odd value" in body and "row 3" in body and "column x" in body
    assert "blocking" not in body
    # A note is one line of a list, so it never starts a line with a command.
    assert "- see @\u200bbob /merge" in body.splitlines()
    assert body.splitlines()[-1] == "Checked by enacit4r-contrib"


async def test_a_table_can_not_be_in_lfs():
    class Lfs:
        patterns = ["*.csv"]

        async def store(self, files):
            raise AssertionError("nothing goes to LFS")

    repo = fake()
    with pytest.raises(TableError, match="Git LFS"):
        await sink(repo, lfs=Lfs()).submit(BUNDLE, ADA, EMPTY)
    assert nothing_written(repo)


# The edit of an open contribution.

OWNER = Person("ada-1", "Ada Lovelace", "ada@example.org")
CURATOR = Person("carl-1", "Carl", "carl@example.org", curator=True)
EVE = Person("eve-1", "Eve", "eve@example.org")
PHOTO = b"\xff\xd8 a photo"


async def no_issue(bundle):
    return EMPTY


async def opened(repo, bundle=BUNDLE, person=OWNER, **kwargs):
    s = sink(repo, **kwargs)
    return s, await s.submit(bundle, ADA, EMPTY, person=person)


def edit(s, receipt, bundle, person=OWNER, *, check=no_issue, **kwargs):
    return s.update(
        receipt.number, receipt.head_sha, bundle, person, check=check, **kwargs
    )


def tree(repo, receipt):
    return repo.branches[repo.pulls[receipt.number - 1]["branch"]]


async def test_the_owner_edits_a_contribution():
    repo = fake()
    s, first = await opened(repo)
    report, receipt = await edit(
        s, first, {"data/a.csv": b"id\n1\n2\n", "notes.md": b"new"}
    )
    assert report == EMPTY
    branch = repo.pulls[0]["branch"]
    assert receipt == PullReceipt(first.id, first.url, 1, repo.heads[branch])
    assert receipt.head_sha != first.head_sha
    # The rows of the base and the row 1 of this contribution stay, 2 is new.
    assert tree(repo, receipt)["data/a.csv"] == b"id\n0\n1\n2\n"
    commit = repo.commits[-1]
    assert commit["files"] == {"data/a.csv": b"id\n0\n1\n2\n", "notes.md": b"new"}
    assert commit["deletions"] == ["readme.md"]
    assert parse_trailers(commit["message"]) == {
        SUBMITTED_BY: ["Ada Lovelace <ada@example.org>"],
        SUBMITTER_ID: ["ada-1"],
        INSTITUTION: ["EPFL"],
    }
    body = repo.pulls[0]["body"]
    assert body.startswith("## Contributor") and "notes.md" in body
    assert "readme.md" not in body and body.count("<details>") == 1


async def test_a_curator_edits_with_edited_by():
    repo = fake()
    s, first = await opened(repo)
    await edit(s, first, {"data/a.csv": b"id\n1\n"}, CURATOR)
    trailers = parse_trailers(repo.commits[-1]["message"])
    assert trailers["Edited-by"] == ["Carl <carl@example.org>"]
    assert trailers[SUBMITTER_ID] == ["ada-1"]


@pytest.mark.parametrize(
    "person",
    [
        EVE,
        Person("ada-1", contributor=False),  # the owner who can't contribute now
        Person("other", email="ada@example.org"),  # the id wins over the address
    ],
)
async def test_another_person_can_not_edit(person):
    repo = fake()
    s, first = await opened(repo)
    with pytest.raises(NotAllowed):
        await edit(s, first, BUNDLE, person)
    assert len(repo.commits) == 1


async def test_the_owner_of_an_old_contribution_is_found_by_the_address():
    repo = fake()
    s, first = await opened(repo, person=None)
    for person in (
        Person("x-1", email="ADA@example.org"),
        Person("x-1", email="a@x.org", other_emails=["ada@example.org"]),
    ):
        _, receipt = await edit(s, first, {"data/a.csv": b"id\n1\n"}, person)
        first = receipt
    assert SUBMITTER_ID not in parse_trailers(repo.commits[-1]["message"])
    with pytest.raises(NotAllowed):
        await edit(s, first, BUNDLE, EVE)


async def test_a_branch_that_moved_gives_branch_moved_with_the_new_head():
    repo = fake()
    s, first = await opened(repo)
    branch = repo.pulls[0]["branch"]
    await repo.commit_on_branch(branch, first.head_sha, {"x.md": b"x"}, "by hand")
    with pytest.raises(BranchMoved) as e:
        await edit(s, first, BUNDLE)
    assert (e.value.reason, e.value.head_sha) == ("edited", repo.heads[branch])
    assert len(repo.commits) == 2


async def test_a_branch_that_moves_during_the_edit_gives_branch_moved():
    repo = fake()
    s, first = await opened(repo)
    branch = repo.pulls[0]["branch"]

    async def moves(bundle, base, taken):
        await repo.commit_on_branch(branch, repo.heads[branch], {"x": b"x"}, "m")
        return await merge_tables(bundle, base, taken)

    s.prepare = moves
    with pytest.raises(BranchMoved) as e:
        await edit(s, first, BUNDLE)
    assert e.value.head_sha == repo.heads[branch]


@pytest.mark.parametrize("case", ["closed", "fork", "unknown", "withdrawal", "base"])
async def test_only_an_open_contribution_can_be_edited(case):
    repo = fake()
    s, first = await opened(repo)
    if case == "closed":
        repo.pulls[0]["open"] = False
    elif case == "fork":
        repo.pulls[0]["fork"] = True
    elif case == "unknown":
        first = PullReceipt("x", "", 9, first.head_sha)
    elif case == "withdrawal":
        make = gives({"data/refs.csv": b"Nref,doi\n1,\n"})
        first = await s.propose("withdraw/1", lambda b, t: make(None, b, t), title="W")
    else:
        repo.pulls[0]["base"] = "dev"
    with pytest.raises(NotAContribution):
        await edit(s, first, BUNDLE)


async def photo_per_row(bundle, base, taken):
    """The rows of data/a.csv, and photo.jpg named after the last id."""
    changes = await merge_tables({"data/a.csv": bundle["data/a.csv"]}, base, taken)
    last = bundle["data/a.csv"].split()[-1].decode()
    return Changes({**changes.files, f"photos/{last}.jpg": source(bundle, "photo.jpg")})


async def test_a_kept_photo_is_not_sent_again_and_gets_its_new_name():
    repo = fake()
    bundle = {"data/a.csv": b"id\n1\n", "photo.jpg": PHOTO}
    s, first = await opened(repo, bundle, prepare=photo_per_row)
    assert tree(repo, first)["photos/1.jpg"] == PHOTO
    given, seen = {}, []
    commit = repo.commit_on_branch

    async def recording(branch, head, files, message, **kwargs):
        given.update(files)
        return await commit(branch, head, files, message, **kwargs)

    async def check(bundle):
        seen.append((bundle["photo.jpg"], dict(kept_files(bundle))))
        return EMPTY

    repo.commit_on_branch = recording
    _, receipt = await edit(
        s,
        first,
        {"data/a.csv": b"id\n2\n"},
        check=check,
        keep={"photo.jpg": "photos/1.jpg"},
    )
    blob = Blob(blob_sha(PHOTO))
    assert seen == [(PHOTO, {"photo.jpg": blob})]  # the validator reads it
    assert given["photos/2.jpg"] == blob
    assert tree(repo, receipt)["photos/2.jpg"] == PHOTO
    assert "photos/1.jpg" not in tree(repo, receipt)
    assert repo.commits[-1]["deletions"] == ["photos/1.jpg"]


async def test_a_photo_kept_at_its_path_is_not_in_the_commit():
    repo = fake()
    s, first = await opened(repo, {"data/a.csv": b"id\n1\n", "photo.jpg": PHOTO})
    await edit(s, first, {"data/a.csv": b"id\n1\n3\n"}, keep={"photo.jpg": "photo.jpg"})
    commit = repo.commits[-1]
    assert set(commit["files"]) == {"data/a.csv"} and commit["deletions"] == []


async def test_a_file_that_is_not_in_files_or_keep_leaves_the_pull_request():
    repo = fake()
    bundle = {"data/a.csv": b"id\n1\n", "data/refs.csv": b"Nref,doi\n2,y\n"}
    s, first = await opened(repo, {**bundle, "photo.jpg": PHOTO})
    _, receipt = await edit(s, first, {"data/a.csv": b"id\n1\n"})
    files = tree(repo, receipt)
    assert "photo.jpg" not in files
    # A table that the edit does not give gets back the rows of the base.
    assert files["data/refs.csv"] == repo.files["data/refs.csv"]


@pytest.mark.parametrize(
    "keep,sent,issue",
    [
        (
            {"p.jpg": "data/a.csv"},
            {},
            "This file is not one that the contribution adds",
        ),
        (
            {"p.jpg": "tools/load.py"},
            {},
            "This file is not one that the contribution adds",
        ),
        ({"p.jpg": "nope.jpg"}, {}, "This file is not one that the contribution adds"),
        (
            {"photo.jpg": "photo.jpg"},
            {"photo.jpg": b"x"},
            "This file is sent and kept at the same time",
        ),
        ({"../p.jpg": "photo.jpg"}, {}, "This path is not valid"),
    ],
)
async def test_a_kept_file_must_be_one_that_the_contribution_adds(keep, sent, issue):
    repo = fake()
    s, first = await opened(repo, {"data/a.csv": b"id\n1\n", "photo.jpg": PHOTO})
    bundle = {"data/a.csv": b"id\n1\n", **sent}
    assert (await refused(edit(s, first, bundle, keep=keep)))[0][1] == issue
    assert len(repo.commits) == 1


@pytest.mark.parametrize("path", PROTECTED)
async def test_update_refuses_a_protected_path(path):
    repo = fake()
    s, first = await opened(repo)
    s.protected = ["tools/*", "makefile"]
    s.prepare = gives({"data/a.csv": b"id\n0\n1\n", path: b"x"})
    assert await refused(edit(s, first, BUNDLE)) == [(path, "This path is protected")]
    assert len(repo.commits) == 1


async def test_an_edit_with_errors_writes_nothing():
    repo = fake()
    s, first = await opened(repo)

    async def bad(bundle):
        return Report([Issue("bad data", "data/a.csv")])

    report, receipt = await edit(s, first, BUNDLE, check=bad)
    assert receipt is None and not report.valid
    assert len(repo.commits) == 1


async def test_rows_of_the_base_changed_by_hand_refuse_the_edit():
    repo = fake()
    s, first = await opened(repo)
    branch = repo.pulls[0]["branch"]
    sha = await repo.commit_on_branch(
        branch, first.head_sha, {"data/a.csv": b"id\n9\n1\n"}, "by hand"
    )
    first = PullReceipt(first.id, first.url, 1, sha)
    issues = await refused(edit(s, first, BUNDLE))
    assert issues[0][0] == "data/a.csv"
    assert "Rows of the table changed on the branch: 0." in issues[0][1]


async def test_an_edit_works_after_a_merge_and_takes_no_rows_of_other_people():
    repo = fake()
    s, first = await opened(repo)
    await s.submit({"data/a.csv": b"id\n2\n"}, ADA, EMPTY)
    merge(repo, 2)  # GitHub now shows a conflict on the first one
    _, receipt = await edit(s, first, {"data/a.csv": b"id\n1\n3\n"})
    assert tree(repo, receipt)["data/a.csv"] == b"id\n0\n1\n3\n"
    # An id that was merged since is refused.
    assert await refused(edit(s, receipt, {"data/a.csv": b"id\n2\n"})) == [
        ("data/a.csv", "Identifier 2 already exists in the data repository")
    ]


async def test_an_edit_refuses_an_id_of_another_open_contribution():
    repo = fake()
    s, first = await opened(repo)
    await s.submit({"data/a.csv": b"id\n2\n"}, ADA, EMPTY)
    assert await refused(edit(s, first, {"data/a.csv": b"id\n1\n2\n"})) == [
        ("data/a.csv", "Identifier 2 is in a contribution that waits for review")
    ]


async def test_an_edit_refuses_a_file_that_the_base_branch_has_now():
    repo = fake()
    s, first = await opened(repo)
    repo.files = {**repo.files, "notes.md": b"merged"}
    assert await refused(edit(s, first, {**BUNDLE, "notes.md": b"x"})) == [
        ("notes.md", "This file already exists in the data repository")
    ]


async def test_taken_own_leaves_out_an_id_of_an_older_contribution():
    repo = fake()
    s = sink(repo)
    await s.submit({"data/a.csv": b"id\n5\n"}, ADA, EMPTY)
    _, second = await opened(repo, {"data/a.csv": b"id\n6\n"})
    s = sink(repo)
    branch = repo.pulls[1]["branch"]
    sha = await repo.commit_on_branch(
        branch, second.head_sha, {"data/a.csv": b"id\n0\n6\n5\n"}, "by hand"
    )
    seen = []

    async def prepare(bundle, base, taken):
        seen.append(taken)
        return await merge_tables(bundle, base, taken)

    s.prepare = prepare
    second = PullReceipt(second.id, second.url, 2, sha)
    await edit(s, second, {"data/a.csv": b"id\n6\n"})
    (taken,) = seen
    assert taken.own["data/a.csv"].ids == ["6"]
    assert set(taken.open) == {1} and taken.ids("data/a.csv") == {"0", "5", "6"}


async def test_the_body_keeps_the_contributor_and_a_failed_body_is_not_an_error():
    repo = fake()
    s, first = await opened(repo)
    repo.pulls[0]["body"] = "Written by hand"  # no marker
    _, receipt = await edit(s, first, {"data/a.csv": b"id\n1\n", "n.md": b"n"})
    body = repo.pulls[0]["body"]
    assert body.startswith("Written by hand\n\n") and "n.md" in body
    repo.fail_on = "update_pull_body"
    _, receipt = await edit(s, receipt, {"data/a.csv": b"id\n1\n"})
    assert receipt is not None and repo.pulls[0]["body"] == body


# A save after a refresh.


async def merged_and_refreshed(repo):
    """The first contribution, after the merge of a second one and a refresh."""
    s, first = await opened(repo)
    await s.submit({"data/a.csv": b"id\n2\n"}, ADA, EMPTY)
    merge(repo, 2)
    return s, first


async def test_a_save_after_a_refresh_gets_refreshed_then_works():
    repo = fake()
    s, first = await merged_and_refreshed(repo)
    assert (await refresh_one(repo, 1, base="main")).outcome == "refreshed"
    branch = repo.pulls[0]["branch"]
    with pytest.raises(BranchMoved) as e:
        await edit(s, first, {"data/a.csv": b"id\n1\n3\n"})
    assert (e.value.reason, e.value.head_sha) == ("refreshed", repo.heads[branch])
    # The page takes the new head and sends again, without a question.
    _, receipt = await s.update(
        1, e.value.head_sha, {"data/a.csv": b"id\n1\n3\n"}, OWNER, check=no_issue
    )
    assert tree(repo, receipt)["data/a.csv"] == b"id\n0\n2\n1\n3\n"
    detail = await read_contribution(repo, 1, base="main")
    assert detail.tables["data/a.csv"].ids == ["1", "3"]


async def test_an_edit_since_the_head_that_the_person_saw_is_edited():
    repo = fake()
    s, first = await opened(repo)
    _, second = await edit(s, first, {"data/a.csv": b"id\n1\n4\n"}, CURATOR)
    await s.submit({"data/a.csv": b"id\n2\n"}, ADA, EMPTY)
    merge(repo, 2)
    assert (await refresh_one(repo, 1, base="main")).outcome == "refreshed"
    with pytest.raises(BranchMoved) as e:
        await edit(s, first, BUNDLE)  # an edit, then a refresh
    assert e.value.reason == "edited"
    with pytest.raises(BranchMoved) as e:
        await edit(s, second, BUNDLE)  # only a refresh
    assert e.value.reason == "refreshed"


async def test_a_refresh_during_the_edit_gives_refreshed():
    repo = fake()
    s, first = await merged_and_refreshed(repo)

    async def refreshes(bundle, base, taken):
        await refresh_one(repo, 1, base="main")
        return await merge_tables(bundle, base, taken)

    s.prepare = refreshes
    with pytest.raises(BranchMoved) as e:
        await edit(s, first, BUNDLE)
    branch = repo.pulls[0]["branch"]
    assert (e.value.reason, e.value.head_sha) == ("refreshed", repo.heads[branch])


async def test_the_reason_is_edited_when_the_commits_can_not_be_read():
    repo = fake()
    s, first = await merged_and_refreshed(repo)
    await refresh_one(repo, 1, base="main")
    read = repo.pull_commits
    calls = []

    async def fails_the_second_time(number):
        calls.append(number)
        if len(calls) == 2:
            raise RuntimeError("down")
        return await read(number)

    repo.pull_commits = fails_the_second_time
    with pytest.raises(BranchMoved) as e:
        await edit(s, first, BUNDLE)
    assert e.value.reason == "edited"
