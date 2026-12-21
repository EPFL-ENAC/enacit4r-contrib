import asyncio
import base64
from types import SimpleNamespace

import httpx
import pytest
from githubkit import (
    AppInstallationAuthStrategy,
    GitHub,
    Response,
    TokenAuthStrategy,
)
from githubkit.exception import RequestFailed

from enacit4r_contrib.github import GitHubRepo, blob_sha
from enacit4r_contrib.repo import Blob, BranchExists, BranchMoved, PullFile, PullRef


def ok(data):
    parsed = SimpleNamespace(**data) if isinstance(data, dict) else data
    return SimpleNamespace(json=lambda: data, parsed_data=parsed)


def failed(status):
    request = httpx.Request("GET", "https://api.github.com/x")
    return RequestFailed(Response(httpx.Response(status, request=request), dict))


class FakeGit:
    def __init__(self):
        self.calls = []
        self.blobs = {}
        self.in_flight = 0
        self.max_in_flight = 0
        self.stored_blobs = {}

    async def async_get_ref(self, owner, repo, ref):
        self.calls.append(("get_ref", ref))
        return ok({"object": {"sha": "base-sha"}})

    async def async_get_commit(self, owner, repo, sha):
        self.calls.append(("get_commit", sha))
        return ok({"sha": sha, "tree": {"sha": "base-tree"}})

    async def async_create_blob(self, owner, repo, *, content, encoding):
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        await asyncio.sleep(0.01)
        self.in_flight -= 1
        sha = f"blob{len(self.blobs)}"
        self.blobs[sha] = (content, encoding)
        return ok({"sha": sha})

    async def async_create_tree(self, owner, repo, *, base_tree, tree):
        self.tree = {"base_tree": base_tree, "tree": tree}
        self.trees = [*getattr(self, "trees", []), self.tree]
        return ok({"sha": "new-tree"})

    async def async_create_commit(self, owner, repo, **kwargs):
        self.commit = kwargs
        return ok({"sha": "new-commit"})

    async def async_create_ref(self, owner, repo, *, ref, sha):
        self.ref = (ref, sha)
        return ok({})

    async def async_get_blob(self, owner, repo, sha):
        return ok({"content": self.stored_blobs[sha], "encoding": "base64"})

    async def async_delete_ref(self, owner, repo, ref):
        self.calls.append(("delete_ref", ref))
        raise failed(422)


class FakeRepos:
    def __init__(self):
        self.contents = {}
        self.kwargs = None

    async def async_get_content(self, owner, repo, path, **kwargs):
        self.kwargs = kwargs
        if path not in self.contents:
            raise failed(404)
        return ok(self.contents[path])


class FakePulls:
    def __init__(self):
        self.calls = []
        self.open = []

    async def async_create(self, owner, repo, **kwargs):
        self.calls.append(("create", kwargs))
        return ok({"number": 7, "html_url": "https://github.com/o/r/pull/7"})

    async def async_request_reviewers(self, owner, repo, number, *, data):
        self.calls.append(("reviewers", number, data["reviewers"]))

    async def async_update(self, owner, repo, number, *, data):
        self.calls.append(("update", number, data))

    async def async_list_files(self, owner, repo, number, *, per_page, page):
        self.calls.append(("files", number, page))
        n = per_page if page == 1 else 1
        return ok(
            [
                SimpleNamespace(filename=f"f{page}-{i}", status="added", sha=f"s{i}")
                for i in range(n)
            ]
        )

    async def async_list(self, owner, repo, *, state, per_page, page):
        self.calls.append(("list", page))
        start = (page - 1) * per_page
        return ok([{"head": {"ref": b}} for b in self.open[start : start + per_page]])


@pytest.fixture
def repo():
    r = GitHubRepo("owner/name", token="t")
    r._gh = SimpleNamespace(
        rest=SimpleNamespace(git=FakeGit(), repos=FakeRepos(), pulls=FakePulls())
    )
    return r


async def test_create_branch_commit_sends_binary_as_base64_on_the_base_commit(repo):
    png = b"\x89PNG\x00\xff"
    sha = await repo.create_branch_commit(
        "contrib/x",
        "main",
        {"img.png": png, "a.csv": b"id\n1\n"},
        "msg",
    )
    git = repo._gh.rest.git
    assert sha == "new-commit"
    assert ("get_ref", "heads/main") in git.calls
    # GitHub takes a commit sha as base_tree and uses that commit's tree.
    assert git.tree["base_tree"] == "base-sha"
    # Binary goes as a base64 blob, text inside the tree: GitHub stores the same bytes.
    assert list(git.blobs.values()) == [(base64.b64encode(png).decode(), "base64")]
    entries = {e["path"]: e for e in git.tree["tree"]}
    assert set(entries) == {"img.png", "a.csv"}
    assert entries["a.csv"]["content"] == "id\n1\n"
    assert all(e["mode"] == "100644" and e["type"] == "blob" for e in entries.values())
    assert base64.b64decode(git.blobs[entries["img.png"]["sha"]][0]) == png
    assert git.commit["tree"] == "new-tree"
    assert git.commit["parents"] == ["base-sha"]
    assert "author" not in git.commit  # the App is the author
    assert git.commit["message"] == "msg"
    assert git.ref == ("refs/heads/contrib/x", "new-commit")


async def test_binary_blobs_upload_one_at_a_time(repo):
    files = {f"f{i}.bin": bytes([0xFF, i]) for i in range(30)}
    await repo.create_branch_commit("b", "main", files, "m")
    assert repo._gh.rest.git.max_in_flight == 1
    assert len(repo._gh.rest.git.blobs) == 30


async def test_get_file_decodes_newline_wrapped_base64(repo):
    encoded = base64.b64encode(b"x" * 100).decode()
    wrapped = "\n".join(encoded[i : i + 60] for i in range(0, len(encoded), 60)) + "\n"
    repo._gh.rest.repos.contents["a.txt"] = {
        "type": "file",
        "content": wrapped,
        "sha": "s",
    }
    assert await repo.get_file("a.txt") == b"x" * 100
    assert repo._gh.rest.repos.kwargs == {}
    await repo.get_file("a.txt", ref="dev")
    assert repo._gh.rest.repos.kwargs == {"ref": "dev"}


async def test_get_file_falls_back_to_blob_api_for_large_files(repo):
    repo._gh.rest.repos.contents["big.bin"] = {
        "type": "file",
        "content": "",
        "sha": "big",
    }
    repo._gh.rest.git.stored_blobs["big"] = base64.b64encode(b"\x00\xffbig").decode()
    assert await repo.get_file("big.bin") == b"\x00\xffbig"


async def test_get_file_directory_and_missing(repo):
    repo._gh.rest.repos.contents["data"] = [{"type": "file", "name": "a.csv"}]
    with pytest.raises(IsADirectoryError):
        await repo.get_file("data")
    with pytest.raises(FileNotFoundError):
        await repo.get_file("nope.csv")


async def test_open_pull(repo):
    ref = await repo.open_pull("b", "main", "T", "B")
    assert ref == PullRef(7, "https://github.com/o/r/pull/7")
    assert repo._gh.rest.pulls.calls == [
        ("create", {"head": "b", "base": "main", "title": "T", "body": "B"})
    ]


async def test_open_pull_heads_reads_all_pages(repo):
    repo._gh.rest.pulls.open = [f"b{i}" for i in range(101)]
    heads = await repo.open_pull_heads()
    assert heads == [f"b{i}" for i in range(101)]
    assert repo._gh.rest.pulls.calls == [("list", 1), ("list", 2)]


async def test_request_reviewers(repo):
    await repo.request_reviewers(7, [])
    assert repo._gh.rest.pulls.calls == []
    await repo.request_reviewers(7, ["alice"])
    assert repo._gh.rest.pulls.calls == [("reviewers", 7, ["alice"])]


async def test_delete_branch_swallows_github_error(repo, caplog):
    await repo.delete_branch("b")
    assert ("delete_ref", "heads/b") in repo._gh.rest.git.calls
    assert "could not delete branch b" in caplog.text


async def test_delete_branch_swallows_any_error(repo, caplog):
    async def refuse(*args, **kwargs):
        raise RuntimeError("Resource not accessible by integration")

    repo._gh.rest.git.async_delete_ref = refuse
    await repo.delete_branch("contrib/b")
    assert "could not delete branch contrib/b" in caplog.text


def test_constructor_picks_auth_strategy():
    assert isinstance(GitHubRepo("o/r", token="t")._gh.auth, TokenAuthStrategy)
    app = GitHubRepo(
        "o/r", app_id="1", private_key="-----BEGIN\\nKEY", installation_id=2
    )
    assert isinstance(app._gh.auth, AppInstallationAuthStrategy)
    assert app._gh.auth.private_key == "-----BEGIN\nKEY"
    # githubkit builds the timeout with httpx2 when it is installed.
    timeout = app._gh.config.timeout
    assert (timeout.connect, timeout.read, timeout.write, timeout.pool) == (30,) * 4


@pytest.mark.parametrize(
    "repo_name, kwargs",
    [
        ("o/r", {}),
        ("o/r", {"app_id": "1", "private_key": "k"}),
        ("o/r", {"app_id": "1", "installation_id": 2, "token": "t"}),
        ("noslash", {"token": "t"}),
        ("a/b/c", {"token": "t"}),
        ("/r", {"token": "t"}),
    ],
)
def test_constructor_rejects(repo_name, kwargs):
    with pytest.raises(ValueError):
        GitHubRepo(repo_name, **kwargs)


async def test_permission_maps_404_to_none_and_reads_the_role(repo):
    roles = {
        "ada": {"permission": "write", "role_name": "maintain"},
        "bob": {"permission": "read", "role_name": "custom-role"},
    }

    async def get_level(owner, name, username):
        if username not in roles:
            raise failed(404)
        return ok(roles[username])

    repo._gh.rest.repos.async_get_collaborator_permission_level = get_level
    assert await repo.permission("nobody") == "none"
    assert await repo.permission("ada") == "maintain"
    assert await repo.permission("bob") == "read"


def test_blob_sha_matches_git_hash_object():
    # printf 'one\n' | git hash-object --stdin
    assert blob_sha(b"one\n") == "5626abf0f72e58d7a153368ba57db4c673c0e171"


async def test_commit_tree_uploads_every_file_without_known(repo):
    png = b"\x89PNG\x00\xff"
    sha = await repo.commit_tree("p", {"a.csv": b"id\n1\n", "img.png": png}, "m")
    git = repo._gh.rest.git
    assert sha == "new-commit"
    assert git.tree["base_tree"] == "p"
    assert [e["path"] for e in git.tree["tree"]] == ["a.csv", "img.png"]
    # Text goes inside the tree request; only the binary file is a blob request.
    text, binary = git.tree["tree"]
    assert text["content"] == "id\n1\n" and "sha" not in text
    assert git.blobs == {binary["sha"]: (base64.b64encode(png).decode(), "base64")}
    assert git.commit["parents"] == ["p"]
    assert git.commit["tree"] == "new-tree"
    assert "author" not in git.commit
    assert not hasattr(git, "ref")


async def test_commit_tree_skips_known_unchanged_and_appends_deletions(repo):
    files = {"same.txt": b"one\n", "new.txt": b"two\n"}
    known = {"same.txt": blob_sha(b"one\n"), "new.txt": blob_sha(b"old\n")}
    await repo.commit_tree(
        "p", files, "m", known=known, deletions=["gone.txt"], author=("A", "a@x")
    )
    git = repo._gh.rest.git
    assert git.blobs == {}
    assert git.tree["tree"] == [
        {"path": "new.txt", "mode": "100644", "type": "blob", "content": "two\n"},
        {"path": "gone.txt", "mode": "100644", "type": "blob", "sha": None},
    ]
    assert git.commit["author"] == {"name": "A", "email": "a@x"}


async def test_commit_tree_with_nothing_to_write_returns_parent(repo):
    known = {"a.txt": blob_sha(b"x")}
    assert await repo.commit_tree("p", {"a.txt": b"x"}, "m", known=known) == "p"
    git = repo._gh.rest.git
    assert git.blobs == {}
    assert not hasattr(git, "tree")
    assert not hasattr(git, "commit")


def test_constructor_uses_injected_github_and_rejects_credentials_with_it():
    gh = GitHub(TokenAuthStrategy("t"))
    assert GitHubRepo("o/r", github=gh)._gh is gh
    with pytest.raises(ValueError):
        GitHubRepo("o/r", github=gh, token="t")
    with pytest.raises(ValueError):
        GitHubRepo("o/r", github=gh, app_id="1")


async def test_commit_on_branch_moves_the_ref_without_force(repo):
    calls = []

    async def update_ref(owner, name, *, ref, data):
        calls.append((ref, data))

    repo._gh.rest.git.async_update_ref = update_ref
    sha = await repo.commit_on_branch("contrib/x", "p", {"a.txt": b"x"}, "m")
    assert sha == "new-commit"
    assert repo._gh.rest.git.commit["parents"] == ["p"]
    assert calls == [("heads/contrib/x", {"sha": "new-commit", "force": False})]


async def test_commit_on_branch_with_nothing_to_write_moves_no_ref(repo):
    async def update_ref(owner, name, *, ref, data):
        raise AssertionError("no ref update expected")

    repo._gh.rest.git.async_update_ref = update_ref
    known = {"a.txt": blob_sha(b"x")}
    assert (
        await repo.commit_on_branch("b", "p", {"a.txt": b"x"}, "m", known=known) == "p"
    )


async def test_commit_on_branch_raises_branch_moved_on_422(repo):
    async def update_ref(owner, name, *, ref, data):
        raise failed(422)

    repo._gh.rest.git.async_update_ref = update_ref
    with pytest.raises(BranchMoved) as info:
        await repo.commit_on_branch("contrib/x", "p", {"a.txt": b"x"}, "m")
    assert info.value.branch == "contrib/x"
    assert isinstance(info.value.__cause__, RequestFailed)


async def test_update_pull_body(repo):
    await repo.update_pull_body(7, "new body")
    assert repo._gh.rest.pulls.calls == [("update", 7, {"body": "new body"})]


async def test_pull_files_reads_all_pages(repo):
    files = await repo.pull_files(7)
    assert len(files) == 101
    assert files[0] == PullFile("f1-0", "added", "s0")
    assert files[-1] == PullFile("f2-0", "added", "s0")
    assert repo._gh.rest.pulls.calls == [("files", 7, 1), ("files", 7, 2)]


async def test_request_reviewers_sends_a_data_body(repo):
    sent = []

    async def request(owner, name, number, **kwargs):
        sent.append(kwargs)

    repo._gh.rest.pulls.async_request_reviewers = request
    await repo.request_reviewers(7, ["alice", "bob"])
    assert sent == [{"data": {"reviewers": ["alice", "bob"]}}]


def ns(**kw):
    return SimpleNamespace(**kw)


def gh_pull(n, user=True, head_repo=True):
    return ns(
        number=n,
        html_url=f"https://github.com/o/r/pull/{n}",
        title=f"T{n}",
        body=None,
        state="open",
        draft=None,
        user=ns(login="bot", type="Bot") if user else None,
        head=ns(
            ref=f"contrib/{n}",
            sha=f"h{n}",
            repo=ns(full_name="o/r") if head_repo else None,
        ),
        base=ns(ref="main", repo=ns(full_name="o/r")),
        created_at="2026-01-01",
        updated_at="2026-01-02",
    )


class FakeReadPulls:
    def __init__(self, count):
        self.count = count
        self.calls = []

    async def async_list(self, owner, repo, **kwargs):
        self.calls.append(kwargs)
        start = (kwargs["page"] - 1) * kwargs["per_page"]
        end = min(start + kwargs["per_page"], self.count)
        return ok(
            [
                gh_pull(n, user=n != 1, head_repo=n != 1)
                for n in range(start + 1, end + 1)
            ]
        )

    async def async_get(self, owner, repo, number):
        return ok(gh_pull(number))

    async def async_list_commits(self, owner, repo, number, *, per_page, page):
        self.calls.append(("commits", page))
        author = ns(name="A", email="a@x", date="2026-01-03")
        return ok(
            [
                ns(sha="c1", commit=ns(message="m", author=author)),
                ns(sha="c2", commit=ns(message=None, author=None)),
            ]
        )


async def test_open_pulls_maps_fields_and_passes_base_only_when_given(repo):
    pulls = FakeReadPulls(3)
    repo._gh.rest.pulls = pulls
    got = await repo.open_pulls()
    assert "base" not in pulls.calls[0]
    assert pulls.calls[0]["sort"] == "created"
    assert pulls.calls[0]["direction"] == "desc"
    assert [p.number for p in got] == [1, 2, 3]
    first, second = got[0], got[1]
    assert (first.author, first.author_type, first.head_repo) == ("", "", "")
    assert (second.author, second.author_type, second.head_repo) == (
        "bot",
        "Bot",
        "o/r",
    )
    assert second.body == "" and second.draft is False
    assert second.head_ref == "contrib/2" and second.base_ref == "main"
    assert second.created_at == "2026-01-01"
    # The first one has no head repository: its fork was deleted.
    assert (first.fork, second.fork) == (True, False)
    await repo.open_pulls("dev")
    assert pulls.calls[-1]["base"] == "dev"


async def test_open_pulls_paginates_up_to_limit(repo):
    pulls = FakeReadPulls(250)
    repo._gh.rest.pulls = pulls
    assert len(await repo.open_pulls(limit=250)) == 250
    assert [c["page"] for c in pulls.calls] == [1, 2, 3]
    pulls.calls.clear()
    got = await repo.open_pulls(limit=5)
    assert len(got) == 5 and pulls.calls[0]["per_page"] == 5


async def test_get_pull(repo):
    repo._gh.rest.pulls = FakeReadPulls(0)
    assert (await repo.get_pull(4)).number == 4


async def test_pull_commits_handles_author_none(repo):
    repo._gh.rest.pulls = FakeReadPulls(0)
    got = await repo.pull_commits(1)
    assert got[0].author_name == "A" and got[0].author_date == "2026-01-03"
    assert got[1].message == "" and got[1].author_email == ""
    assert got[1].author_name == "" and got[1].author_date == ""


class FakeIssues:
    async def async_list_comments(self, owner, repo, number, *, per_page, page):
        user = ns(login="u", type="User")
        return ok(
            [
                ns(
                    id=1,
                    user=user,
                    body="hi",
                    html_url="h1",
                    created_at="c",
                    updated_at="u",
                ),
                ns(
                    id=2,
                    user=None,
                    body=object(),
                    html_url="h2",
                    created_at="c",
                    updated_at="u",
                ),
            ]
        )


async def test_pull_comments_maps_a_non_str_body_to_empty(repo):
    repo._gh.rest.issues = FakeIssues()
    got = await repo.pull_comments(1)
    assert got[0].body == "hi" and got[0].author == "u"
    assert got[1].body == "" and got[1].author == ""


async def test_list_dir_filters_files_and_maps_404(repo):
    repo._gh.rest.repos.contents["d"] = [
        ns(name="a.json", type="file"),
        ns(name="sub", type="dir"),
    ]
    repo._gh.rest.repos.contents["f"] = {"type": "file", "name": "f"}
    assert await repo.list_dir("d", ref="dev") == ["a.json"]
    assert repo._gh.rest.repos.kwargs == {"ref": "dev"}
    assert await repo.list_dir("f") == []
    assert await repo.list_dir("missing") == []


async def test_commit_tree_splits_large_text_into_chained_trees(repo, monkeypatch):
    """300 files make no blob request, and each tree request stays under the cap."""
    monkeypatch.setattr("enacit4r_contrib.github.MAX_TREE_BYTES", 250)
    files = {f"f{i}.csv": b"x" * 100 for i in range(300)}
    await repo.commit_tree("p", files, "m")
    git = repo._gh.rest.git
    assert git.blobs == {}
    assert len(git.trees) == 150
    assert [t["base_tree"] for t in git.trees[:3]] == ["p", "new-tree", "new-tree"]
    assert sorted(e["path"] for t in git.trees for e in t["tree"]) == sorted(files)


# The reads of the base branch, and what a contribution writes on it.


async def test_a_pull_from_another_repository_is_a_fork(repo):
    class Pulls(FakeReadPulls):
        async def async_get(self, owner, repo, number):
            pull = gh_pull(number)
            pull.head.repo.full_name = "stranger/r"
            return ok(pull)

    repo._gh.rest.pulls = Pulls(0)
    assert (await repo.get_pull(4)).fork is True


async def test_head_and_merge_base(repo):
    compared = []

    async def compare(owner, name, basehead, **kwargs):
        compared.append((basehead, kwargs))
        return ok({"merge_base_commit": {"sha": "old"}})

    repo._gh.rest.repos.async_compare_commits = compare
    assert await repo.head("main") == "base-sha"
    assert await repo.merge_base("b", "h") == "old"
    assert compared == [("b...h", {"per_page": 1})]


async def test_tree_gives_the_files_and_raises_when_github_cuts_the_list(repo):
    answer = {
        "truncated": False,
        "tree": [
            {"path": "data", "type": "tree", "sha": "t"},
            {"path": "data/a.csv", "type": "blob", "sha": "a"},
            {"path": "vendor", "type": "commit", "sha": "c"},
        ],
    }

    async def get_tree(owner, name, sha, *, recursive):
        assert (sha, recursive) == ("s1", "1")
        return ok(answer)

    repo._gh.rest.git.async_get_tree = get_tree
    assert await repo.tree("s1") == {"data/a.csv": "a"}
    answer["truncated"] = True
    with pytest.raises(RuntimeError, match="too many files"):
        await repo.tree("s1")


async def test_get_blob(repo):
    repo._gh.rest.git.stored_blobs["s"] = base64.b64encode(b"\x00\xff").decode()
    assert await repo.get_blob("s") == b"\x00\xff"


async def test_create_branch_commit_on_a_commit_with_deletions(repo):
    await repo.create_branch_commit(
        "withdraw/1", "main", {"a.csv": b"1"}, "m", deletions=["b.jpg"], start="old"
    )
    git = repo._gh.rest.git
    assert git.calls == []  # the head of the base is not read
    assert git.commit["parents"] == ["old"]
    assert git.tree["base_tree"] == "old"
    assert [(e["path"], e.get("sha", "text")) for e in git.tree["tree"]] == [
        ("a.csv", "text"),
        ("b.jpg", None),
    ]


@pytest.mark.parametrize(
    "found,error",
    [("other", BranchExists), (None, RequestFailed), ("new-commit", None)],
    ids=["it exists", "another 422", "our own request, sent twice"],
)
async def test_a_422_on_the_new_branch(repo, found, error):
    git = repo._gh.rest.git

    async def create_ref(owner, name, *, ref, sha):
        raise failed(422)

    async def get_ref(owner, name, ref):
        if found is None:
            raise failed(404)
        return ok({"object": {"sha": found}})

    git.async_create_ref, git.async_get_ref = create_ref, get_ref
    create = repo.create_branch_commit("b", "main", {"a": b"1"}, "m", start="p")
    if error is None:
        assert await create == "new-commit"
        return
    with pytest.raises(error) as e:
        await create
    if error is RequestFailed:
        assert e.value.response.status_code == 422


async def test_a_path_is_read_just_before_it_is_sent(repo, tmp_path, monkeypatch):
    """One file at a time, and a full tree request leaves at once: the memory
    does not grow with the upload."""
    monkeypatch.setattr("enacit4r_contrib.github.MAX_TREE_BYTES", 250)
    events = []

    class File(type(tmp_path)):
        def read_bytes(self):
            events.append(f"read {self.name}")
            return super().read_bytes()

    git = repo._gh.rest.git
    for name in ("async_create_blob", "async_create_tree"):
        method = getattr(git, name)

        def record(*args, name=name, method=method, **kwargs):
            events.append(name.removeprefix("async_create_"))
            return method(*args, **kwargs)

        setattr(git, name, record)
    for name, data in [("1.jpg", b"\xff"), ("2.jpg", b"\xfe")]:
        (tmp_path / name).write_bytes(data)
    for name in ("3.csv", "4.csv", "5.csv"):
        (tmp_path / name).write_bytes(b"x" * 100)
    names = ("1.jpg", "2.jpg", "3.csv", "4.csv", "5.csv")
    await repo.commit_tree("p", {n: File(tmp_path / n) for n in names}, "m")
    assert events == [
        *("read 1.jpg", "blob", "read 2.jpg", "blob"),
        *("read 3.csv", "read 4.csv", "read 5.csv", "tree", "tree"),
    ]


async def test_a_blob_is_not_sent_again(repo):
    files = {"new-name.jpg": Blob("s1"), "same.jpg": Blob("s2")}
    await repo.commit_tree("p", files, "m", known={"same.jpg": "s2"})
    git = repo._gh.rest.git
    assert git.blobs == {}
    assert git.tree["tree"] == [
        {"path": "new-name.jpg", "mode": "100644", "type": "blob", "sha": "s1"}
    ]


async def test_commit_on_branch_takes_a_blob_and_a_path(repo, tmp_path):
    async def update_ref(owner, name, *, ref, data):
        pass

    repo._gh.rest.git.async_update_ref = update_ref
    (tmp_path / "t.csv").write_bytes(b"id\n1\n")
    files = {"photos/2.jpg": Blob("s1"), "t.csv": tmp_path / "t.csv"}
    sha = await repo.commit_on_branch("contrib/x", "p", files, "m")
    git = repo._gh.rest.git
    assert sha == "new-commit" and git.blobs == {}
    assert git.tree["tree"] == [
        {"path": "photos/2.jpg", "mode": "100644", "type": "blob", "sha": "s1"},
        {"path": "t.csv", "mode": "100644", "type": "blob", "content": "id\n1\n"},
    ]


async def test_get_pull_of_an_unknown_number_raises_lookup_error(repo):
    class Pulls(FakeReadPulls):
        async def async_get(self, owner, repo, number):
            raise failed(404)

    repo._gh.rest.pulls = Pulls(0)
    with pytest.raises(LookupError):
        await repo.get_pull(4)


async def test_merge_commit_builds_on_the_base_with_two_parents_and_no_force(repo):
    git, moved = repo._gh.rest.git, []

    async def update_ref(owner, name, *, ref, data):
        moved.append((ref, data))

    git.async_update_ref = update_ref
    sha = await repo.merge_commit(
        "contrib/x", "head", "base", {"t.csv": b"id\n1\n"}, "m", deletions=["gone"]
    )
    assert sha == "new-commit"
    assert git.tree["base_tree"] == "base"
    assert [e["path"] for e in git.tree["tree"]] == ["t.csv", "gone"]
    assert git.commit == {
        "message": "m",
        "tree": "new-tree",
        "parents": ["head", "base"],
    }
    assert moved == [("heads/contrib/x", {"sha": "new-commit", "force": False})]


async def test_merge_commit_with_no_file_takes_the_tree_of_the_base(repo):
    git = repo._gh.rest.git

    async def update_ref(owner, name, *, ref, data):
        raise failed(422)

    git.async_update_ref = update_ref
    with pytest.raises(BranchMoved):
        await repo.merge_commit("contrib/x", "head", "base", {}, "m")
    assert ("get_commit", "base") in git.calls
    assert git.commit["tree"] == "base-tree"
    assert git.commit["parents"] == ["head", "base"]


async def test_comment(repo):
    sent = []

    async def create_comment(owner, name, number, *, data):
        sent.append((owner, name, number, data))

    repo._gh.rest.issues = SimpleNamespace(async_create_comment=create_comment)
    await repo.comment(4, "hello")
    assert sent == [("owner", "name", 4, {"body": "hello"})]
