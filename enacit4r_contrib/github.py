"""`Repo` on GitHub, through a GitHub App installation or a token.

A contribution becomes blobs -> one tree -> one commit -> a new branch -> a
pull request (Git Data API). The contributor is the commit author; the App
(or the token's owner) is the committer.
"""

import asyncio
import base64

from githubkit import AppInstallationAuthStrategy, GitHub, TokenAuthStrategy
from githubkit.exception import RequestFailed

from enacit4r_contrib.repo import PullRef

# GitHub calls per commit that may run at the same time: enough to be fast,
# few enough not to trip the secondary rate limit.
MAX_PARALLEL_CALLS = 8

# githubkit's default is no timeout, which lets a stalled call hang forever.
REQUEST_TIMEOUT = 30.0


def describe_error(exc: BaseException) -> str:
    """A failure in words a person can act on.

    githubkit's `RequestFailed` only says "Request failed": GitHub's own
    reason ("Resource not accessible by integration", "A pull request already
    exists ...") is in the response body. Any other error keeps its own text.
    """
    if not isinstance(exc, RequestFailed):
        return str(exc)
    response = exc.response
    try:
        body = response.raw_response.json()
    except ValueError:
        body = None
    reasons = []
    if isinstance(body, dict):
        reasons.append(str(body.get("message") or ""))
        for error in body.get("errors") or []:
            if isinstance(error, dict):
                reasons.append(str(error.get("message") or error.get("code") or ""))
            else:
                reasons.append(str(error))
    reason = "; ".join(r for r in reasons if r) or response.reason_phrase
    return f"GitHub answered {response.status_code}: {reason[:300]}"


class GitHubRepo:
    """One GitHub repository, "owner/name"."""

    def __init__(
        self,
        repo: str,
        *,
        app_id: str | None = None,
        private_key: str | None = None,
        installation_id: int | None = None,
        token: str | None = None,
    ) -> None:
        self.owner, self.repo = repo.split("/", 1)
        if app_id and private_key and installation_id:
            auth = AppInstallationAuthStrategy(
                app_id=str(app_id),
                # A PEM read from an env var often carries literal "\n".
                private_key=private_key.replace("\\n", "\n"),
                installation_id=int(installation_id),
            )
        elif token:
            auth = TokenAuthStrategy(token)
        else:
            raise ValueError(
                "GitHubRepo needs app_id + private_key + installation_id, or token"
            )
        self._gh = GitHub(auth, timeout=REQUEST_TIMEOUT)

    async def get_file(self, path: str, ref: str | None = None) -> bytes:
        kwargs = {"ref": ref} if ref else {}
        response = await self._gh.rest.repos.async_get_content(
            self.owner, self.repo, path=path, **kwargs
        )
        file = response.parsed_data
        if isinstance(file, list) or getattr(file, "type", None) != "file":
            raise IsADirectoryError(path)
        if file.content and file.encoding == "base64":
            return base64.b64decode(file.content)
        # Over 1 MB the contents API answers no content: read the blob.
        blob = await self._gh.rest.git.async_get_blob(self.owner, self.repo, file.sha)
        return base64.b64decode(blob.parsed_data.content)

    async def create_branch_commit(
        self,
        branch: str,
        base: str,
        files: dict[str, bytes],
        message: str,
        author_name: str,
        author_email: str,
    ) -> str:
        git = self._gh.rest.git
        ref = await git.async_get_ref(self.owner, self.repo, ref=f"heads/{base}")
        parent_sha = ref.parsed_data.object_.sha
        parent = await git.async_get_commit(self.owner, self.repo, parent_sha)

        limit = asyncio.Semaphore(MAX_PARALLEL_CALLS)

        async def upload(path: str, data: bytes) -> dict:
            async with limit:
                # Always base64: binary files survive, text is unaffected.
                blob = await git.async_create_blob(
                    self.owner,
                    self.repo,
                    content=base64.b64encode(data).decode("ascii"),
                    encoding="base64",
                )
            return {
                "path": path,
                "mode": "100644",
                "type": "blob",
                "sha": blob.parsed_data.sha,
            }

        entries = await asyncio.gather(*(upload(p, d) for p, d in files.items()))
        tree = await git.async_create_tree(
            self.owner,
            self.repo,
            base_tree=parent.parsed_data.tree.sha,
            tree=list(entries),
        )
        commit = await git.async_create_commit(
            self.owner,
            self.repo,
            message=message,
            tree=tree.parsed_data.sha,
            parents=[parent_sha],
            author={"name": author_name, "email": author_email},
        )
        commit_sha = commit.parsed_data.sha
        await git.async_create_ref(
            self.owner, self.repo, ref=f"refs/heads/{branch}", sha=commit_sha
        )
        return commit_sha

    async def open_pull(self, branch: str, base: str, title: str, body: str) -> PullRef:
        response = await self._gh.rest.pulls.async_create(
            self.owner, self.repo, title=title, head=branch, base=base, body=body
        )
        pull = response.parsed_data
        return PullRef(number=pull.number, url=pull.html_url)

    async def request_reviewers(self, number: int, logins: list[str]) -> None:
        if not logins:
            return
        await self._gh.rest.pulls.async_request_reviewers(
            self.owner, self.repo, number, data={"reviewers": logins}
        )

    async def open_pull_heads(self) -> list[str]:
        heads: list[str] = []
        page = 1
        while True:
            response = await self._gh.rest.pulls.async_list(
                self.owner, self.repo, state="open", per_page=100, page=page
            )
            batch = response.parsed_data
            heads.extend(pull.head.ref for pull in batch)
            if len(batch) < 100:
                return heads
            page += 1

    async def delete_branch(self, branch: str) -> None:
        # Best effort: this runs while handling another failure, which must
        # not be masked by a branch that is already gone.
        try:
            await self._gh.rest.git.async_delete_ref(
                self.owner, self.repo, ref=f"heads/{branch}"
            )
        except RequestFailed:
            pass
