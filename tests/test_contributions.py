from enacit4r_contrib import open_contributions
from enacit4r_contrib.issues import Report
from enacit4r_contrib.pipeline import Contributor, Person
from enacit4r_contrib.repo import CommentInfo
from enacit4r_contrib.sinks import PullRequestSink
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
