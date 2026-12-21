import pytest

from enacit4r_contrib import (
    NotAContribution,
    get_contribution,
    is_owner,
    open_contributions,
    read_contribution,
)
from enacit4r_contrib.issues import Report
from enacit4r_contrib.pipeline import Contributor, Person
from enacit4r_contrib.repo import CommentInfo, PullFile, blob_sha
from enacit4r_contrib.sinks import PullRequestSink
from enacit4r_contrib.tables import AddedRows
from enacit4r_contrib.testing import FakeRepo

FILES = {".contrib.toml": b'[[tables]]\npath = "a.csv"\n', "a.csv": b"id\n"}

ADA = Contributor(name="Ada", email="ada@example.org", institution="EPFL")
BOB = Contributor(
    name="Bob", email="bob@example.org", institution="ETH", orcid="0000-0002-1825-0097"
)


async def test_open_contributions_reads_the_submitter_from_the_trailers():
    repo = FakeRepo(files=dict(FILES))
    sink = PullRequestSink(repo, base="main")
    await sink.submit({"a.csv": b"id\n1\n"}, ADA, Report([]))
    await sink.submit({"a.csv": b"id\n2\n"}, BOB, Report([]), person=Person("b-1"))
    await repo.create_branch_commit("fix/x", "main", {"x": b"x"}, "fix")
    await repo.open_pull("fix/x", "main", "Fix", "")

    got = await open_contributions(repo)
    assert [c.pull.number for c in got] == [2, 1]
    bob, ada = got
    assert (bob.submitter_name, bob.submitter_email) == ("Bob", "bob@example.org")
    assert bob.trailers["ORCID"] == ["0000-0002-1825-0097"]
    assert (ada.submitter_name, ada.submitter_email) == ("Ada", "ada@example.org")
    assert ada.trailers["Institution"] == ["EPFL"]
    assert (bob.submitter_id, ada.submitter_id) == ("b-1", "")

    everything = await open_contributions(repo, branch_prefix="")
    assert [c.pull.number for c in everything] == [3, 2, 1]
    assert everything[0].trailers == {} and everything[0].submitter_name == ""


async def test_a_pull_request_from_a_fork_is_not_a_contribution():
    repo = FakeRepo(files=dict(FILES))
    await PullRequestSink(repo, base="main").submit(
        {"a.csv": b"id\n1\n"}, ADA, Report([])
    )
    repo.pulls[0]["fork"] = True
    assert await open_contributions(repo) == []


async def test_a_later_commit_does_not_take_the_contribution():
    repo = FakeRepo(files=dict(FILES))
    sink = PullRequestSink(repo, base="main")
    await sink.submit({"a.csv": b"id\n1\n"}, ADA, Report([]), person=Person("a-1"))
    branch = repo.pulls[0]["branch"]
    message = "Edit\n\nSubmitted-by: Eve <eve@x.org>\nSubmitter-id: eve-1"
    await repo.commit_on_branch(branch, repo.heads[branch], {"x": b"x"}, message)
    (got,) = await open_contributions(repo)
    assert (got.submitter_name, got.submitter_id) == ("Ada", "a-1")


async def test_fake_repo_reads():
    repo = FakeRepo(files={"d/a.json": b"a", "d/sub/b.json": b"b", "top": b"t"})
    await repo.create_branch_commit("c", "main", {"d/n.json": b"n"}, "add")
    head = repo.heads["c"]
    await repo.commit_on_branch(
        "c", head, {"d/a.json": b"A"}, "edit", author=("E", "e@x")
    )
    await repo.open_pull("c", "main", "T", "B")
    await repo.create_branch_commit("old", "main", {}, "old")
    await repo.open_pull("old", "main", "Old", "")
    repo.pulls[1]["open"] = False
    note = CommentInfo(1, "u", "User", "ok", "h", "c", "u")
    repo.comments[1] = [note]

    pulls = await repo.open_pulls()
    assert [p.number for p in pulls] == [1]
    assert pulls[0].head_ref == "c" and pulls[0].head_sha == repo.heads["c"]
    assert await repo.open_pulls("dev") == []
    assert (await repo.get_pull(2)).state == "closed"
    commits = await repo.pull_commits(1)
    assert [c.message for c in commits] == ["add", "edit"]
    assert (commits[1].author_name, commits[1].author_email) == ("E", "e@x")
    assert commits[0].author_name == "" and commits[0].sha != commits[1].sha
    assert await repo.pull_comments(1) == [note]
    assert await repo.pull_comments(2) == []
    assert await repo.list_dir("d") == ["a.json"]
    assert await repo.list_dir("d", ref="c") == ["a.json", "n.json"]
    assert await repo.list_dir("") == ["top"]


# One contribution, read back.

PHOTO = b"\xff\xd8 a photo"


async def submitted(files=None, person=None, bundle=None):
    repo = FakeRepo(files=dict(files or FILES))
    sink = PullRequestSink(repo, base="main")
    bundle = bundle or {"a.csv": b"id\n1\n2\n", "p/w1.jpg": PHOTO}
    await sink.submit(bundle, ADA, Report([]), person=person)
    return repo


async def test_read_contribution_gives_the_new_rows_and_the_files():
    repo = await submitted(
        {**FILES, "a.csv": b"id,x\n0,a\n"},
        Person("a-1"),
        {
            "a.csv": b"id,x\n1,b\n2,c\n",
            "p/w1.jpg": PHOTO,
        },
    )
    detail = await read_contribution(repo, 1, base="main")
    assert detail.contribution.submitter_id == "a-1"
    assert detail.tables == {
        "a.csv": AddedRows(["id", "x"], ["1", "2"], [["1", "b"], ["2", "c"]], [])
    }
    assert detail.files == [PullFile("p/w1.jpg", "added", blob_sha(PHOTO))]


async def test_the_rows_are_new_against_the_start_also_after_a_merge():
    repo = await submitted()
    # A row leaves the base branch after the start: it is not a new row.
    repo.files = {**repo.files, "a.csv": b"id\n", "other.md": b"x"}
    detail = await read_contribution(repo, 1, base="main")
    assert detail.tables["a.csv"].ids == ["1", "2"]
    assert [f.path for f in detail.files] == ["p/w1.jpg"]


async def test_a_changed_row_of_the_base_is_listed():
    repo = await submitted({**FILES, "a.csv": b"id\n0\n9\n", "notes.md": b"old"})
    branch = repo.pulls[0]["branch"]
    by_hand = {"a.csv": b"id\n0\n1\n2\n", "notes.md": b"n"}
    await repo.commit_on_branch(branch, repo.heads[branch], by_hand, "by hand")
    detail = await read_contribution(repo, 1, base="main")
    assert detail.tables["a.csv"].changed == ["9"]
    assert PullFile("notes.md", "modified", blob_sha(b"n")) in detail.files


async def test_a_contribution_older_than_contrib_toml_takes_the_one_of_the_base():
    old = {"a.csv": b"id\n"}
    repo = FakeRepo(files=dict(old))
    await repo.create_branch_commit("contrib/x", "main", {"a.csv": b"id\n1\n"}, "x")
    await repo.open_pull("contrib/x", "main", "X", "")
    repo.files = {**old, ".contrib.toml": FILES[".contrib.toml"]}
    detail = await read_contribution(repo, 1, base="main")
    assert detail.tables["a.csv"].ids == ["1"]


@pytest.mark.parametrize("case", ["closed", "fork", "prefix", "base", "unknown"])
async def test_get_contribution_refuses_what_is_not_an_open_contribution(case):
    repo = await submitted()
    number = 1
    if case == "closed":
        repo.pulls[0]["open"] = False
    elif case == "fork":
        repo.pulls[0]["fork"] = True
    elif case == "prefix":
        repo.pulls[0]["branch"] = "fix/x"
    elif case == "base":
        repo.pulls[0]["base"] = "dev"
    else:
        number = 2
    with pytest.raises(NotAContribution):
        await get_contribution(repo, number, base="main")


async def test_is_owner_takes_the_id_or_the_address_of_an_old_contribution():
    with_id = await get_contribution(
        await submitted(person=Person("a-1")), 1, base="main"
    )
    old = await get_contribution(await submitted(), 1, base="main")
    ada = Person("a-1", email="ada@example.org")
    other = Person("x-1", email="ada@example.org")
    assert is_owner(with_id, ada) and not is_owner(with_id, other)
    assert is_owner(old, Person("x-1", email=" Ada@Example.org"))
    assert is_owner(
        old, Person("x-1", email="a@x.org", other_emails=["ADA@example.org"])
    )
    assert not is_owner(old, Person("x-1", email="bob@example.org"))
    assert not is_owner(old, Person("x-1"))  # no address
