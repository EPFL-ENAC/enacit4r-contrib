"""GitHubRepo against a fake githubkit surface: no network."""

import asyncio
import base64
from types import SimpleNamespace as NS

import pytest
from githubkit import AppInstallationAuthStrategy, TokenAuthStrategy

from enacit4r_contrib.github import GitHubRepo, describe_error
from enacit4r_contrib.repo import PullRef

PNG = b"\x89PNG\x00\xff"


def ok(**data):
    return NS(parsed_data=NS(**data))


class FakeGit:
    def __init__(self):
        self.blobs: dict[str, str] = {}  # sha -> base64 content
        self.tree_call: dict = {}
        self.commit_call: dict = {}
        self.refs: list[str] = []
        self.in_flight = self.max_in_flight = 0

    async def async_get_ref(self, owner, repo, ref):
        assert ref == "heads/main"
        return ok(object_=NS(sha="base-commit"))

    async def async_get_commit(self, owner, repo, commit_sha):
        assert commit_sha == "base-commit"
        return ok(tree=NS(sha="base-tree"))

    async def async_create_blob(self, owner, repo, content, encoding):
        assert encoding == "base64"
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        await asyncio.sleep(0)
        self.in_flight -= 1
        sha = f"blob{len(self.blobs)}"
        self.blobs[sha] = content
        return ok(sha=sha)

    async def async_get_blob(self, owner, repo, file_sha):
        return ok(content=self.blobs[file_sha], encoding="base64")

    async def async_create_tree(self, owner, repo, base_tree, tree):
        self.tree_call = {"base_tree": base_tree, "tree": tree}
        return ok(sha="new-tree")

    async def async_create_commit(self, owner, repo, message, tree, parents, author):
        self.commit_call = {"tree": tree, "parents": parents, "author": author}
        return ok(sha="new-commit")

    async def async_create_ref(self, owner, repo, ref, sha):
        self.refs.append(ref)
        return ok(ref=ref)


def repo_with(**rest) -> GitHubRepo:
    r = GitHubRepo.__new__(GitHubRepo)
    r.owner, r.repo = "epfl-enac", "data"
    r._gh = NS(rest=NS(**rest))
    return r


async def test_commit_sends_binary_as_base64_on_the_base_tree():
    git = FakeGit()
    files = {"img/a.png": PNG, "a.csv": "x,y\n1,é\n".encode()}

    sha = await repo_with(git=git).create_branch_commit(
        "contrib/1", "main", files, "msg", "Ada", "ada@example.org"
    )

    assert sha == "new-commit"
    sent = {
        e["path"]: base64.b64decode(git.blobs[e["sha"]]) for e in git.tree_call["tree"]
    }
    assert sent == files
    assert git.tree_call["base_tree"] == "base-tree"
    assert git.commit_call == {
        "tree": "new-tree",
        "parents": ["base-commit"],
        "author": {"name": "Ada", "email": "ada@example.org"},
    }
    assert git.refs == ["refs/heads/contrib/1"]


async def test_blob_uploads_overlap_but_stay_capped():
    git = FakeGit()
    files = {f"f{n}.bin": bytes([n]) for n in range(20)}

    await repo_with(git=git).create_branch_commit(
        "b", "main", files, "m", "Ada", "ada@example.org"
    )

    assert 1 < git.max_in_flight <= 8


async def test_get_file_decodes_contents_and_falls_back_to_blob():
    git = FakeGit()
    git.blobs["big"] = base64.b64encode(PNG).decode()
    seen = {}

    async def get_content(owner, repo, path, **kw):
        seen[path] = kw
        if path == "big.png":  # > 1 MB: GitHub sends no content
            return ok(type="file", content="", encoding="none", sha="big")
        b64 = base64.b64encode(PNG).decode()
        # GitHub wraps the base64 at 60 chars with newlines.
        return ok(type="file", content=b64[:4] + "\n" + b64[4:], encoding="base64")

    r = repo_with(git=git, repos=NS(async_get_content=get_content))

    assert await r.get_file("small.png", ref="dev") == PNG
    assert await r.get_file("big.png") == PNG
    assert seen == {"small.png": {"ref": "dev"}, "big.png": {}}


async def test_open_pull_returns_number_and_url():
    async def create(owner, repo, title, head, base, body):
        assert (head, base) == ("contrib/1", "main")
        return ok(number=7, html_url="https://github.com/epfl-enac/data/pull/7")

    r = repo_with(pulls=NS(async_create=create))

    assert await r.open_pull("contrib/1", "main", "t", "b") == PullRef(
        7, "https://github.com/epfl-enac/data/pull/7"
    )


async def test_open_pull_heads_reads_every_page():
    pages = {1: [f"h{n}" for n in range(100)], 2: ["last"]}

    async def list_pulls(owner, repo, state, per_page, page):
        assert state == "open"
        return NS(parsed_data=[NS(head=NS(ref=h)) for h in pages[page]])

    heads = await repo_with(pulls=NS(async_list=list_pulls)).open_pull_heads()

    assert len(heads) == 101 and heads[-1] == "last"


async def test_request_reviewers_skips_an_empty_list():
    calls = []

    async def request(owner, repo, number, data):
        calls.append((number, data))

    r = repo_with(pulls=NS(async_request_reviewers=request))
    await r.request_reviewers(7, ["ada"])
    await r.request_reviewers(8, [])

    assert calls == [(7, {"reviewers": ["ada"]})]


def test_constructor_picks_the_auth_strategy():
    token = GitHubRepo("o/r", token="t")
    app = GitHubRepo("o/r", app_id="1", private_key="k", installation_id=2)

    assert (token.owner, token.repo) == ("o", "r")
    assert isinstance(token._gh.auth, TokenAuthStrategy)
    assert isinstance(app._gh.auth, AppInstallationAuthStrategy)
    with pytest.raises(ValueError):
        GitHubRepo("o/r")
    with pytest.raises(ValueError):
        GitHubRepo("o/r", app_id="1", private_key="k")


def test_any_other_error_keeps_its_text():
    assert describe_error(RuntimeError("boom")) == "boom"
