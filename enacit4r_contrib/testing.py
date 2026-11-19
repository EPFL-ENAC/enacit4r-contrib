"""In-memory test doubles for projects that use enacit4r_contrib.

    repo = FakeRepo(files={"data/specimens.csv": b"id\\n1\\n"})
    sink = GitHubPRSink(repo, base="main")
    ...
    assert repo.pulls[0]["title"].startswith("Data contribution")

Set ``repo.fail_on = "open_pull"`` (any Repo method name) to make that method
raise ``RuntimeError`` and test the failure path.
"""

from dataclasses import dataclass, field

from enacit4r_contrib.repo import PullRef


@dataclass
class FakeRepo:
    """Implements `Repo` in memory. Every attribute is public so tests can assert on it.

    - files: default branch content, read by get_file when ref is None
    - branches: branch name -> its files (base content plus the commit)
    - commits: one dict per commit (branch, base, message, author_name,
      author_email, files)
    - pulls: one dict per pull request (number, branch, base, title, body, url, open)
    - reviewers: pull request number -> requested logins
    - fail_on: name of a method that raises RuntimeError instead of working
    """

    files: dict[str, bytes] = field(default_factory=dict)
    branches: dict[str, dict[str, bytes]] = field(default_factory=dict)
    commits: list[dict] = field(default_factory=list)
    pulls: list[dict] = field(default_factory=list)
    reviewers: dict[int, list[str]] = field(default_factory=dict)
    fail_on: str | None = None

    def _maybe_fail(self, method: str) -> None:
        if self.fail_on == method:
            raise RuntimeError(f"FakeRepo.{method} failed (fail_on)")

    async def get_file(self, path: str, ref: str | None = None) -> bytes:
        self._maybe_fail("get_file")
        content = self.files if ref is None else self.branches.get(ref, {})
        try:
            return content[path]
        except KeyError:
            raise FileNotFoundError(path) from None

    async def create_branch_commit(
        self,
        branch: str,
        base: str,
        files: dict[str, bytes],
        message: str,
        author_name: str,
        author_email: str,
    ) -> str:
        self._maybe_fail("create_branch_commit")
        if branch in self.branches:
            raise RuntimeError(f"branch {branch} exists")
        self.branches[branch] = {**self.branches.get(base, self.files), **files}
        self.commits.append(
            dict(
                branch=branch,
                base=base,
                message=message,
                author_name=author_name,
                author_email=author_email,
                files=dict(files),
            )
        )
        return f"{len(self.commits):040x}"

    async def open_pull(self, branch: str, base: str, title: str, body: str) -> PullRef:
        self._maybe_fail("open_pull")
        number = len(self.pulls) + 1
        url = f"https://github.test/pull/{number}"
        self.pulls.append(
            dict(
                number=number,
                branch=branch,
                base=base,
                title=title,
                body=body,
                url=url,
                open=True,
            )
        )
        return PullRef(number, url)

    async def request_reviewers(self, number: int, logins: list[str]) -> None:
        self._maybe_fail("request_reviewers")
        self.reviewers.setdefault(number, []).extend(logins)

    async def open_pull_heads(self) -> list[str]:
        self._maybe_fail("open_pull_heads")
        return [p["branch"] for p in self.pulls if p["open"]]

    async def delete_branch(self, branch: str) -> None:
        self._maybe_fail("delete_branch")
        self.branches.pop(branch, None)
