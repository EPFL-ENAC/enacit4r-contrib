"""An in-memory `Repo` for your own tests.

    repo = FakeRepo(
        files={
            ".contrib.toml": b'[[tables]]\\npath = "data.csv"\\n',
            "data.csv": b"id\\n1\\n",
        }
    )
    sink = PullRequestSink(repo, base="main")
    ...
    assert repo.pulls[0]["title"] == "Data contribution: Ada (EPFL)"

`files` is the default branch. Change it by hand to fake a merge: the head of
the default branch then moves. Each method records what it did in `branches`,
`commits`, `pulls`, `reviewers` or `deleted`. Each item of `commits` has the
`sha` of the commit, and a merge commit (a refresh) also has `merge`, the sha
of its second parent. `comments` maps a pull request number to its comments,
and `comment` adds one. `heads` maps a branch to its last commit sha.
`permissions` maps a login of the host to its role on the repository (absent:
"none"). To fake a pull request from a fork, set `repo.pulls[0]["fork"] = True`.
Set `fail_on` to a method name to make that method raise RuntimeError.
"""

import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from enacit4r_contrib.repo import (
    Blob,
    BranchExists,
    BranchMoved,
    CommentInfo,
    CommitInfo,
    PullFile,
    PullInfo,
    PullRef,
    Source,
    blob_sha,
)


@dataclass
class FakeRepo:
    files: dict[str, bytes] = field(default_factory=dict)
    branches: dict[str, dict[str, bytes]] = field(default_factory=dict)
    commits: list[dict] = field(default_factory=list)
    pulls: list[dict] = field(default_factory=list)
    reviewers: dict[int, list[str]] = field(default_factory=dict)
    deleted: list[str] = field(default_factory=list)
    permissions: dict[str, str] = field(default_factory=dict)
    heads: dict[str, str] = field(default_factory=dict)
    comments: dict[int, list[CommentInfo]] = field(default_factory=dict)
    fail_on: str | None = None
    _snapshots: dict[str, dict[str, bytes]] = field(default_factory=dict, repr=False)
    _parents: dict[str, str] = field(default_factory=dict, repr=False)
    _merged: dict[str, str] = field(default_factory=dict, repr=False)

    def _maybe_fail(self, method: str) -> None:
        if self.fail_on == method:
            raise RuntimeError(f"{method} failed (fail_on)")

    def _tree(self, ref: str | None) -> dict[str, bytes]:
        """The files at a branch or a commit. A name that no method made is the
        default branch."""
        if ref in self.branches:
            return self.branches[ref]
        return self._snapshots.get(ref, self.files)

    def _record(self, branch: str, parent: str, merged: str | None = None) -> str:
        """Give a sha to the new content of `branch`, and write it in the last
        item of `commits`."""
        sha = secrets.token_hex(20)
        self.heads[branch] = sha
        self._snapshots[sha] = dict(self.branches[branch])
        self._parents[sha] = parent
        if merged:
            self._merged[sha] = merged
        self.commits[-1]["sha"] = sha
        return sha

    def _sha(self, ref: str) -> str:
        if ref in self._snapshots and ref not in self.branches:
            return ref
        if ref in self.heads:
            return self.heads[ref]
        # A branch that the test filled: its sha comes from its content.
        tree = self._tree(ref)
        listing = "\0".join(f"{p}\0{blob_sha(tree[p])}" for p in sorted(tree))
        sha = blob_sha(listing.encode())
        self._snapshots.setdefault(sha, dict(tree))
        return sha

    def _bytes(self, content: Source) -> bytes:
        if isinstance(content, Path):
            return content.read_bytes()
        if not isinstance(content, Blob):
            return content
        for tree in (self.files, *self.branches.values(), *self._snapshots.values()):
            for data in tree.values():
                if blob_sha(data) == content.sha:
                    return data
        raise FileNotFoundError(content.sha)

    async def head(self, branch: str) -> str:
        self._maybe_fail("head")
        return self._sha(branch)

    async def merge_base(self, base: str, head: str) -> str:
        self._maybe_fail("merge_base")
        ancestors = set(self._ancestors(self._sha(base)))
        found = next(
            (c for c in self._ancestors(self._sha(head)) if c in ancestors), None
        )
        if found:
            return found
        # A test that changes `files` by hand makes a base with no history. Then
        # the start of `head` is the second parent of its last merge commit, or
        # else the parent of its first commit.
        sha = self._sha(head)
        while sha not in self._merged and sha in self._parents:
            sha = self._parents[sha]
        return self._merged.get(sha, sha)

    def _ancestors(self, sha: str) -> list[str]:
        """Each commit that `sha` reaches by any parent, the nearest first."""
        out, todo = [], [sha]
        while todo:
            c = todo.pop(0)
            if c not in out:
                out.append(c)
                todo += [p for p in (self._parents.get(c), self._merged.get(c)) if p]
        return out

    async def tree(self, ref: str) -> dict[str, str]:
        self._maybe_fail("tree")
        return {p: blob_sha(data) for p, data in self._tree(ref).items()}

    async def get_blob(self, sha: str) -> bytes:
        self._maybe_fail("get_blob")
        return self._bytes(Blob(sha))

    async def get_file(self, path: str, ref: str | None = None) -> bytes:
        self._maybe_fail("get_file")
        tree = self._tree(ref)
        if path not in tree:
            raise FileNotFoundError(path)
        return tree[path]

    async def create_branch_commit(
        self,
        branch: str,
        base: str,
        files: Mapping[str, Source],
        message: str,
        *,
        deletions: Sequence[str] = (),
        start: str | None = None,
    ) -> str:
        self._maybe_fail("create_branch_commit")
        if branch in self.branches:
            raise BranchExists(branch)
        parent = self._sha(start or base)
        written = {p: self._bytes(content) for p, content in files.items()}
        tree = {**self._tree(start or base), **written}
        for p in deletions:
            del tree[p]
        self.branches[branch] = tree
        self.commits.append(
            {
                "branch": branch,
                "base": base,
                "message": message,
                "files": written,
                "deletions": list(deletions),
            }
        )
        return self._record(branch, parent)

    async def commit_on_branch(
        self,
        branch: str,
        head: str,
        files: Mapping[str, Source],
        message: str,
        *,
        deletions: Sequence[str] = (),
        author: tuple[str, str] | None = None,
        known: Mapping[str, str] | None = None,
    ) -> str:
        self._maybe_fail("commit_on_branch")
        if self.heads.get(branch) != head:
            raise BranchMoved(branch, head_sha=self.heads.get(branch, ""))
        known = known or {}
        tree = self.branches[branch]
        written = {
            p: self._bytes(content)
            for p, content in files.items()
            if not (isinstance(content, Blob) and known.get(p) == content.sha)
        }
        changed = {
            p: data
            for p, data in written.items()
            if known.get(p) != blob_sha(data) and tree.get(p) != data
        }
        gone = [p for p in deletions if p in tree]
        if not changed and not gone:
            return head
        tree.update(changed)
        for p in gone:
            del tree[p]
        self.commits.append(
            {
                "branch": branch,
                "head": head,
                "message": message,
                "files": changed,
                "deletions": gone,
                "author": author,
            }
        )
        return self._record(branch, head)

    async def merge_commit(
        self,
        branch: str,
        head: str,
        base_sha: str,
        files: Mapping[str, Source],
        message: str,
        *,
        deletions: Sequence[str] = (),
    ) -> str:
        self._maybe_fail("merge_commit")
        if self.heads.get(branch) != head:
            raise BranchMoved(branch, head_sha=self.heads.get(branch, ""))
        written = {p: self._bytes(content) for p, content in files.items()}
        tree = {**self._tree(base_sha), **written}
        for p in deletions:
            del tree[p]
        self.branches[branch] = tree
        self.commits.append(
            {
                "branch": branch,
                "head": head,
                "merge": base_sha,
                "message": message,
                "files": written,
                "deletions": list(deletions),
            }
        )
        return self._record(branch, head, merged=base_sha)

    async def comment(self, number: int, body: str) -> None:
        self._maybe_fail("comment")
        url = self._pull(number).get("url", "")
        id_ = 1 + sum(len(c) for c in self.comments.values())
        self.comments.setdefault(number, []).append(
            CommentInfo(id_, "app[bot]", "Bot", body, f"{url}#c{id_}", "", "")
        )

    def _pull(self, number: int) -> dict:
        if not 1 <= number <= len(self.pulls):
            raise LookupError(f"no pull request #{number}")
        return self.pulls[number - 1]

    async def update_pull_body(self, number: int, body: str) -> None:
        self._maybe_fail("update_pull_body")
        self._pull(number)["body"] = body

    async def pull_files(self, number: int) -> list[PullFile]:
        self._maybe_fail("pull_files")
        pull = self._pull(number)
        base = self.branches.get(pull["base"], self.files)
        return [
            PullFile(p, "modified" if p in base else "added", blob_sha(data))
            for p, data in self.branches[pull["branch"]].items()
            if base.get(p) != data
        ]

    async def open_pull(self, branch: str, base: str, title: str, body: str) -> PullRef:
        self._maybe_fail("open_pull")
        number = len(self.pulls) + 1
        url = f"https://github.test/pull/{number}"
        self.pulls.append(
            {
                "number": number,
                "branch": branch,
                "base": base,
                "title": title,
                "body": body,
                "url": url,
                "open": True,
            }
        )
        return PullRef(number, url)

    async def request_reviewers(self, number: int, logins: list[str]) -> None:
        self._maybe_fail("request_reviewers")
        self.reviewers[number] = list(logins)

    async def open_pull_heads(self) -> list[str]:
        self._maybe_fail("open_pull_heads")
        return [p["branch"] for p in self.pulls if p.get("open")]

    async def delete_branch(self, branch: str) -> None:
        self._maybe_fail("delete_branch")
        self.branches.pop(branch, None)
        self.heads.pop(branch, None)
        self.deleted.append(branch)

    async def permission(self, login: str) -> str:
        self._maybe_fail("permission")
        return self.permissions.get(login, "none")

    def _pull_info(self, p: dict) -> PullInfo:
        # A test can add a short pull by hand, with only its branch.
        return PullInfo(
            number=p.get("number", 0),
            url=p.get("url", ""),
            title=p.get("title", ""),
            body=p.get("body", ""),
            state="open" if p.get("open") else "closed",
            draft=False,
            author="",
            author_type="",
            head_ref=p["branch"],
            head_sha=self.heads.get(p["branch"], ""),
            head_repo="",
            base_ref=p.get("base", ""),
            created_at="",
            updated_at="",
            fork=p.get("fork", False),
        )

    async def open_pulls(
        self, base: str | None = None, *, limit: int = 100
    ) -> list[PullInfo]:
        self._maybe_fail("open_pulls")
        pulls = [
            p
            for p in reversed(self.pulls)
            if p.get("open") and (not base or p.get("base") == base)
        ]
        return [self._pull_info(p) for p in pulls[:limit]]

    async def get_pull(self, number: int) -> PullInfo:
        self._maybe_fail("get_pull")
        return self._pull_info(self._pull(number))

    async def pull_commits(self, number: int) -> list[CommitInfo]:
        self._maybe_fail("pull_commits")
        branch = self._pull(number)["branch"]
        out = []
        for c in self.commits:
            if c["branch"] != branch:
                continue
            name, email = c.get("author") or ("", "")
            sha = c.get("sha") or blob_sha(f"{branch}\0{len(out)}".encode())
            out.append(CommitInfo(sha, c["message"], name, email, ""))
        return out

    async def pull_comments(self, number: int) -> list[CommentInfo]:
        self._maybe_fail("pull_comments")
        return list(self.comments.get(number, []))

    async def list_dir(self, path: str, ref: str | None = None) -> list[str]:
        self._maybe_fail("list_dir")
        tree = self._tree(ref)
        prefix = path.strip("/") + "/" if path.strip("/") else ""
        return sorted(
            p[len(prefix) :]
            for p in tree
            if p.startswith(prefix) and "/" not in p[len(prefix) :]
        )
