"""The refresh of the open contributions, on a `FakeRepo`."""

import asyncio

import pytest

from enacit4r_contrib import Contributor, NotAContribution, Report, refresh
from enacit4r_contrib.contributions import read_contribution
from enacit4r_contrib.prepare import Changes
from enacit4r_contrib.refresh import MARKER, refresh_all, refresh_one
from enacit4r_contrib.sinks import PullRequestSink
from enacit4r_contrib.testing import FakeRepo
from enacit4r_contrib.trailers import REFRESHED_FROM, parse_trailers

TABLE = b"id,x\n0,a\n"
FILES = {".contrib.toml": b'[[tables]]\npath = "data/a.csv"\n', "data/a.csv": TABLE}
ADA = Contributor(name="Ada", email="ada@example.org", institution="EPFL")


async def opened(*rows: bytes, repo=None):
    """A repository with one open contribution per row."""
    repo = repo or FakeRepo(files=dict(FILES))
    sink = PullRequestSink(repo, base="main")
    for row in rows:
        bundle = {"data/a.csv": b"id,x\n" + row, f"data/{row[:1].decode()}.txt": row}
        await sink.submit(bundle, ADA, Report([]))
    return repo, sink


def merge(repo: FakeRepo, number: int) -> None:
    """Merge the pull request by hand, as a curator does on the host."""
    pull = repo.pulls[number - 1]
    repo.files = dict(repo.branches[pull["branch"]])
    pull["open"] = False


def branch(repo: FakeRepo, number: int) -> dict[str, bytes]:
    return repo.branches[repo.pulls[number - 1]["branch"]]


async def test_after_a_merge_the_refresh_of_the_other_one_has_no_conflict():
    repo, sink = await opened(b"1,b\n", b"2,c\n")
    merge(repo, 1)
    old_head = repo.heads[repo.pulls[1]["branch"]]
    r = await refresh_one(repo, 2, base="main")
    assert (
        r.outcome == "refreshed" and r.head_sha == repo.heads[repo.pulls[1]["branch"]]
    )
    assert branch(repo, 2)["data/a.csv"] == b"id,x\n0,a\n1,b\n2,c\n"
    assert branch(repo, 2)["data/1.txt"] == b"1,b\n"  # from the base branch
    last = repo.commits[-1]
    assert last["merge"] == await repo.head("main") and last["head"] == old_head
    assert parse_trailers(last["message"]) == {REFRESHED_FROM: [old_head]}
    # The same bytes as a new submission on the base branch.
    again, _ = await opened(b"2,c\n", repo=FakeRepo(files=dict(repo.files)))
    assert branch(again, 1) == branch(repo, 2)
    # The read gives only the rows of the contribution.
    detail = await read_contribution(repo, 2, base="main")
    assert detail.tables["data/a.csv"].ids == ["2"]
    assert [f.path for f in detail.files] == ["data/2.txt"]
    assert (await refresh_one(repo, 2, base="main")).outcome == "current"


async def test_nothing_is_written_when_there_is_nothing_to_do():
    repo, _ = await opened(b"1,b\n", b"2,c\n")
    count = len(repo.commits)
    assert [r.outcome for r in await refresh_all(repo, base="main")] == [
        "current",
        "current",
    ]
    # The base branch changed, but no file of the contributions.
    repo.files["other.txt"] = b"x"
    assert {r.outcome for r in await refresh_all(repo, base="main")} == {"current"}
    assert len(repo.commits) == count and repo.comments == {}


async def test_a_conflict_writes_one_comment_and_not_a_second_one():
    repo, _ = await opened(b"1,b\n")
    head = repo.heads[repo.pulls[0]["branch"]]
    repo.files["data/a.csv"] = TABLE + b"1,other\n"
    repo.files["data/1.txt"] = b"not the same"
    r = await refresh_one(repo, 1, base="main")
    assert r.outcome == "conflict" and r.head_sha == head
    assert [(i.file, i.value) for i in r.issues] == [
        ("data/1.txt", None),
        ("data/a.csv", "1"),
    ]
    assert repo.heads[repo.pulls[0]["branch"]] == head
    (comment,) = repo.comments[1]
    assert comment.body.startswith(MARKER)
    assert "`data/a.csv`, id `1`" in comment.body
    await refresh_one(repo, 1, base="main")
    await refresh_all(repo, base="main")
    assert len(repo.comments[1]) == 1
    # Another conflict is another comment.
    repo.files["data/1.txt"] = b"1,b\n"
    await refresh_one(repo, 1, base="main")
    assert len(repo.comments[1]) == 2


async def test_the_comment_quotes_what_comes_from_a_stranger():
    repo, _ = await opened(b"1,b\n")
    issue = refresh.Issue("m", "a`b.csv", column="id", value="@ada\n/merge")
    body = refresh.conflict_comment([issue])
    assert "`a'b.csv`, id `@\u200bada /merge`" in body
    assert "\n/merge" not in body


class Stops(FakeRepo):
    """Fails at the second refresh, as a cancelled workflow."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.merges = 0

    async def merge_commit(self, *args, **kwargs):
        self.merges += 1
        if self.merges == 2:
            raise RuntimeError("cancelled")
        return await super().merge_commit(*args, **kwargs)


async def test_a_pass_that_stops_then_a_new_pass_is_the_same_as_one_pass():
    async def three(repo):
        repo, _ = await opened(b"1,b\n", b"2,c\n", b"3,d\n", b"4,e\n", repo=repo)
        merge(repo, 1)
        return repo

    full = await three(FakeRepo(files=dict(FILES)))
    stops = await three(Stops(files=dict(FILES)))
    await refresh_all(full, base="main")
    with pytest.raises(RuntimeError):
        await refresh_all(stops, base="main")
    assert [r.outcome for r in await refresh_all(stops, base="main")] == [
        "current",
        "refreshed",
        "refreshed",
    ]
    assert [branch(stops, n) for n in (2, 3, 4)] == [branch(full, n) for n in (2, 3, 4)]


class Moves(FakeRepo):
    """Someone edits the branch while the refresh runs."""

    def __init__(self, times, **kwargs):
        super().__init__(**kwargs)
        self.times = times

    async def merge_commit(self, branch, head, *args, **kwargs):
        if self.times:
            self.times -= 1
            text = f"edit {self.times}".encode()
            await self.commit_on_branch(branch, head, {"data/2.txt": text}, "edit")
        return await super().merge_commit(branch, head, *args, **kwargs)


async def test_the_branch_moves_during_the_refresh():
    repo, _ = await opened(b"1,b\n", b"2,c\n", repo=Moves(1, files=dict(FILES)))
    merge(repo, 1)
    r = await refresh_one(repo, 2, base="main")
    assert r.outcome == "refreshed"
    assert branch(repo, 2)["data/2.txt"] == b"edit 0"
    assert branch(repo, 2)["data/a.csv"] == b"id,x\n0,a\n1,b\n2,c\n"


async def test_a_branch_that_moves_each_time_is_moved():
    repo, _ = await opened(b"1,b\n", b"2,c\n", repo=Moves(3, files=dict(FILES)))
    merge(repo, 1)
    r = await refresh_one(repo, 2, base="main")
    assert (r.outcome, r.head_sha) == ("moved", repo.heads[repo.pulls[1]["branch"]])
    assert "merge" not in repo.commits[-1]


async def test_a_withdrawal_is_refreshed_and_keeps_its_change():
    repo, sink = await opened(b"1,b\n")

    async def make(base, taken):
        return Changes({"data/a.csv": b"id,x\n0,withdrawn\n"})

    await sink.propose("withdraw/0", make, title="Withdraw 0")
    merge(repo, 1)
    r = await refresh_one(repo, 2, base="main")
    assert r.outcome == "refreshed"
    assert branch(repo, 2)["data/a.csv"] == b"id,x\n0,withdrawn\n1,b\n"
    with pytest.raises(NotAContribution):
        await refresh_one(repo, 2, base="main", prefixes=("contrib/",))


async def test_a_fork_a_closed_one_an_unknown_one_and_another_base_are_left_out():
    repo, _ = await opened(b"1,b\n", b"2,c\n", b"3,d\n")
    repo.pulls[0]["fork"] = True
    repo.pulls[1]["open"] = False
    repo.pulls[2]["base"] = "dev"
    for number in (1, 2, 3, 9):
        with pytest.raises(NotAContribution):
            await refresh_one(repo, number, base="main")
    assert await refresh_all(repo, base="main") == []


async def test_a_new_table_entry_is_a_conflict():
    repo, _ = await opened(b"1,b\n")
    repo.files[".contrib.toml"] += b'fill = "NA"\n'
    repo.files["data/a.csv"] = TABLE + b"5,f\n"
    r = await refresh_one(repo, 1, base="main")
    assert r.outcome == "conflict"
    assert [i.message for i in r.issues] == [
        "The entry of this table changed in .contrib.toml"
    ]


def run(monkeypatch, capsys, repo, *args):
    monkeypatch.setenv("CONTRIB_TOKEN", "t")
    monkeypatch.setattr(refresh, "open_repo", lambda args: repo)
    argv = ["--host", "x:Y", "--repo", "o/r", "--base", "main", *args]
    code = refresh.main(argv)
    out = capsys.readouterr()
    return code, out.out, out.err


def test_the_command_prints_one_line_per_pull_request(monkeypatch, capsys):
    repo, _ = asyncio.run(opened(b"1,b\n", b"2,c\n", b"3,d\n"))
    merge(repo, 1)
    repo.files["data/a.csv"] += b"3,other\n"
    code, out, err = run(monkeypatch, capsys, repo)
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert lines[0].startswith("#2 refreshed ")
    assert lines[1].startswith("#3 conflict ")
    assert (
        lines[2] == "  data/a.csv, 3: The base branch has another version of this row"
    )
    assert lines[3] == "2 pull requests: 1 refreshed, 1 conflict"
    code, out, _ = run(monkeypatch, capsys, repo, "--number", "2")
    assert code == 0 and out.startswith("#2 current ")


def test_the_command_fails_with_one_line(monkeypatch, capsys):
    repo, _ = asyncio.run(opened(b"1,b\n"))
    code, out, err = run(monkeypatch, capsys, repo, "--number", "7")
    assert code == 1 and "no pull request #7" in err and len(err.splitlines()) == 1
    merge(repo, 1)
    asyncio.run(opened(b"2,c\n", repo=repo))
    del repo.files[".contrib.toml"]
    code, out, err = run(monkeypatch, capsys, repo)
    assert code == 1 and "has no .contrib.toml" in err
