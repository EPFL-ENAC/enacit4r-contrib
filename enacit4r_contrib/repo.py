"""What a submission needs from a git host. `github.GitHubRepo` implements it,
`testing.FakeRepo` fakes it in memory."""

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

# GitHub repository roles, from the lowest to the highest.
ROLES = ("none", "read", "triage", "write", "maintain", "admin")


def blob_sha(data: bytes) -> str:
    """The git blob id of `data`, the same as `git hash-object`."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


@dataclass(frozen=True)
class Blob:
    """A file that the repository already has. Nothing is sent again."""

    sha: str


Source = bytes | Path | Blob
"""The content of a file to write: its bytes, the local file that holds it, or
a blob of the repository."""


class BranchExists(Exception):
    """`create_branch_commit` found a branch with this name."""

    def __init__(self, branch: str) -> None:
        super().__init__(f"branch {branch} already exists")
        self.branch = branch


class BranchMoved(Exception):
    """The branch head is not the commit the edit started from.

    reason: "edited" when someone changed the contribution, "refreshed" when
    each new commit is a refresh. head_sha: the head of the branch now, when the
    library knows it."""

    def __init__(
        self, branch: str, *, reason: str = "edited", head_sha: str = ""
    ) -> None:
        super().__init__(f"branch {branch} moved")
        self.branch = branch
        self.reason = reason
        self.head_sha = head_sha


@dataclass(frozen=True)
class PullFile:
    path: str
    status: str
    sha: str | None


@dataclass(frozen=True)
class PullRef:
    number: int
    url: str


@dataclass(frozen=True)
class PullInfo:
    number: int
    url: str
    title: str
    body: str
    state: str
    draft: bool
    author: str
    author_type: str
    head_ref: str
    head_sha: str
    head_repo: str
    base_ref: str
    created_at: str
    updated_at: str
    fork: bool  # the branch is in another repository. The host class works it out


@dataclass(frozen=True)
class CommitInfo:
    sha: str
    message: str
    author_name: str
    author_email: str
    author_date: str


@dataclass(frozen=True)
class CommentInfo:
    id: int
    author: str
    author_type: str
    body: str
    url: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class Contribution:
    """An open contribution pull request and who submitted it."""

    pull: PullInfo
    trailers: dict[str, list[str]]
    submitter_name: str
    submitter_email: str
    submitter_id: str = ""  # `Person.id`, empty when the project has no `identity`


class Repo(Protocol):
    """What the library asks from a git host. Only the class of the host knows
    its API. A `ref` is a branch or a commit sha.

    One read is optional, because only a curation page uses it:
    `list_dir(path, ref=None) -> list[str]` (the file names at `path`)."""

    async def head(self, branch: str) -> str:
        """The sha of the last commit of `branch`."""

    async def merge_base(self, base: str, head: str) -> str:
        """The last commit that the two have in common."""

    async def tree(self, ref: str) -> Mapping[str, str]:
        """Each file path at `ref`, with its blob sha. Raise when the host
        does not give the full list."""

    async def get_file(self, path: str, ref: str | None = None) -> bytes:
        """The file's bytes at `ref` (default: the default branch). Raise
        FileNotFoundError."""

    async def get_blob(self, sha: str) -> bytes:
        """The bytes of the blob `sha`, as `tree` gives it."""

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
        """Create `branch` with one commit that writes `files` and removes
        `deletions`. The commit is on top of the commit `start`. None is the
        head of `base`. The authenticated identity (the App or the token owner)
        is the author: a contributor is not a verified user of the host, so they
        are named in the message trailers only. Read a `Path` just before it is
        sent, one at a time. Return the commit sha. Raise `BranchExists`, and
        then change nothing on that branch."""

    async def open_pull(self, branch: str, base: str, title: str, body: str) -> PullRef:
        """Open a pull request from `branch` into `base`."""

    async def request_reviewers(self, number: int, logins: list[str]) -> None:
        """Ask these users of the host to review the pull request."""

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
        """Add one commit on top of `head` to `branch` and return its sha.
        Skip each file whose blob sha equals `known[path]`. A `Blob` is not sent
        again, and a `Path` is read just before it is sent. Return `head` and
        move nothing when there is nothing to write. Move the branch without
        force: raise `BranchMoved` when its head is no longer `head`."""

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
        """Add a merge commit to `branch` and return its sha. Its tree is the
        tree of the commit `base_sha`, with `files` written and `deletions`
        removed. Its parents are `head`, then `base_sha`. Move the branch
        without force: raise `BranchMoved` when its head is no longer `head`."""

    async def comment(self, number: int, body: str) -> None:
        """Add a comment to the pull request."""

    async def update_pull_body(self, number: int, body: str) -> None:
        """Replace the body of the pull request."""

    async def pull_files(self, number: int) -> list[PullFile]:
        """The files the pull request changes (at most 3000)."""

    async def open_pull_heads(self) -> list[str]:
        """The head branch names of every open pull request."""

    async def open_pulls(
        self, base: str | None = None, *, limit: int = 100
    ) -> list[PullInfo]:
        """The open pull requests into `base` (default: into each branch),
        newest first, at most `limit`."""

    async def get_pull(self, number: int) -> PullInfo:
        """One pull request, open or closed. Raise LookupError when there is no
        pull request with this number."""

    async def pull_commits(self, number: int) -> list[CommitInfo]:
        """The commits of the pull request, the oldest first."""

    async def pull_comments(self, number: int) -> list[CommentInfo]:
        """The comments on the pull request that are not on a line of the diff."""

    async def delete_branch(self, branch: str) -> None:
        """Delete the branch (cleanup after a failed submission)."""


class Permissions(Protocol):
    async def permission(self, login: str) -> str:
        """The GitHub user's role on the repository: "admin", "maintain",
        "write", "triage", "read" or "none" (not a collaborator)."""
