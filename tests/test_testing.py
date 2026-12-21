import pytest

from enacit4r_contrib.repo import (
    Blob,
    BranchExists,
    BranchMoved,
    PullFile,
    blob_sha,
)
from enacit4r_contrib.testing import FakeRepo


async def make():
    repo = FakeRepo(files={"a.txt": b"a", "b.txt": b"b"})
    head = await repo.create_branch_commit("c", "main", {"new.txt": b"n"}, "m")
    await repo.open_pull("c", "main", "T", "B")
    return repo, head


async def test_commit_on_branch_adds_a_commit_and_moves_the_head():
    repo, head = await make()
    assert repo.heads["c"] == head
    sha = await repo.commit_on_branch(
        "c", head, {"a.txt": b"A"}, "edit", deletions=["b.txt"], author=("A", "a@x")
    )
    assert sha != head
    assert repo.heads["c"] == sha
    assert repo.branches["c"] == {"a.txt": b"A", "new.txt": b"n"}
    assert repo.commits[-1] == {
        "branch": "c",
        "head": head,
        "message": "edit",
        "files": {"a.txt": b"A"},
        "deletions": ["b.txt"],
        "author": ("A", "a@x"),
    }
    assert await repo.pull_files(1) == [
        PullFile("a.txt", "modified", blob_sha(b"A")),
        PullFile("new.txt", "added", blob_sha(b"n")),
    ]


async def test_commit_on_branch_raises_when_the_branch_moved():
    repo, _ = await make()
    with pytest.raises(BranchMoved) as info:
        await repo.commit_on_branch("c", "old", {"a.txt": b"A"}, "edit")
    assert info.value.branch == "c"


async def test_commit_on_branch_with_nothing_to_write_returns_head():
    repo, head = await make()
    known = {"a.txt": blob_sha(b"A")}
    assert (
        await repo.commit_on_branch("c", head, {"a.txt": b"A"}, "m", known=known)
        == head
    )
    assert await repo.commit_on_branch("c", head, {"new.txt": b"n"}, "m") == head
    assert len(repo.commits) == 1


async def test_update_pull_body():
    repo, _ = await make()
    await repo.update_pull_body(1, "new")
    assert repo.pulls[0]["body"] == "new"


async def test_a_commit_keeps_its_content_when_the_base_moves():
    repo = FakeRepo(files={"a.txt": b"a"})
    first = await repo.head("main")
    assert await repo.head("main") == first
    await repo.create_branch_commit("c", "main", {"n": b"n"}, "m")
    repo.files = {"a.txt": b"A"}  # a merge, by hand
    second = await repo.head("main")
    assert second != first
    assert await repo.tree(first) == {"a.txt": blob_sha(b"a")}
    assert await repo.get_file("a.txt", ref=first) == b"a"
    assert await repo.get_file("a.txt", ref=second) == b"A"
    assert await repo.merge_base("main", "c") == first
    assert await repo.merge_base(second, repo.heads["c"]) == first
    assert await repo.tree("c") == {"a.txt": blob_sha(b"a"), "n": blob_sha(b"n")}
    # A commit on the branch does not change where it started.
    await repo.commit_on_branch("c", repo.heads["c"], {"n": b"N"}, "m")
    assert await repo.merge_base("main", "c") == first


async def test_merge_base_of_a_branch_made_from_a_branch():
    repo, head = await make()
    await repo.create_branch_commit("d", "c", {"x": b"x"}, "m")
    assert await repo.merge_base("c", "d") == head


async def test_create_branch_commit_with_start_deletions_and_sources(tmp_path):
    repo = FakeRepo(files={"a.txt": b"a", "b.txt": b"b"})
    start = await repo.head("main")
    repo.files = {"a.txt": b"later"}
    local = tmp_path / "photo"
    local.write_bytes(b"\xff")
    files = {"p.jpg": local, "copy.txt": Blob(blob_sha(b"b")), "t": b"t"}
    sha = await repo.create_branch_commit(
        "c", "main", files, "m", deletions=["b.txt"], start=start
    )
    assert repo.branches["c"] == {
        "a.txt": b"a",
        "p.jpg": b"\xff",
        "copy.txt": b"b",
        "t": b"t",
    }
    assert await repo.head("c") == sha
    assert await repo.get_blob(blob_sha(b"\xff")) == b"\xff"
    with pytest.raises(FileNotFoundError):
        await repo.get_blob("0" * 40)
    with pytest.raises(BranchExists):
        await repo.create_branch_commit("c", "main", {}, "m")


async def test_a_pull_from_a_fork():
    repo, _ = await make()
    assert (await repo.get_pull(1)).fork is False
    repo.pulls[0]["fork"] = True
    assert [p.fork for p in await repo.open_pulls()] == [True]


async def test_commit_on_branch_takes_a_blob_and_a_path(tmp_path):
    repo, head = await make()
    (tmp_path / "t.txt").write_bytes(b"T")
    files = {"n2.txt": Blob(blob_sha(b"n")), "t.txt": tmp_path / "t.txt"}
    known = {"new.txt": blob_sha(b"n")}
    sha = await repo.commit_on_branch(
        "c", head, {**files, "new.txt": Blob(blob_sha(b"n"))}, "m", known=known
    )
    assert repo.branches["c"]["n2.txt"] == b"n" and repo.branches["c"]["t.txt"] == b"T"
    assert set(repo.commits[-1]["files"]) == {"n2.txt", "t.txt"}
    assert repo.heads["c"] == sha


async def test_branch_moved_gives_the_head_and_get_pull_an_unknown_number():
    repo, head = await make()
    with pytest.raises(BranchMoved) as info:
        await repo.commit_on_branch("c", "old", {"a.txt": b"A"}, "edit")
    assert (info.value.reason, info.value.head_sha) == ("edited", head)
    for number in (0, 2):
        with pytest.raises(LookupError):
            await repo.get_pull(number)
