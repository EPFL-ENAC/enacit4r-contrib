"""Git LFS uploads: a file that matches a tracked pattern goes to the LFS server,
and the commit holds its pointer file. Install the `github` extra.

Written from the Git LFS specification (batch API and pointer format):
https://github.com/git-lfs/git-lfs/tree/main/docs
"""

import asyncio
import fnmatch
import hashlib
from collections.abc import Awaitable, Callable, Sequence

import httpx2

__all__ = [
    "LfsError",
    "LfsStore",
    "client_credentials",
    "patterns",
    "pointer",
    "tracked",
]

MEDIA_TYPE = "application/vnd.git-lfs+json"
MAX_UPLOADS = 4

Credentials = Callable[[], Awaitable[tuple[str, str]]]


class LfsError(Exception):
    """The LFS server refused an object, or answered something we cannot use."""


def pointer(data: bytes) -> bytes:
    """The pointer file that git commits in place of `data`."""
    oid = hashlib.sha256(data).hexdigest()
    spec = "https://git-lfs.github.com/spec/v1"
    return f"version {spec}\noid sha256:{oid}\nsize {len(data)}\n".encode()


def tracked(path: str, patterns: Sequence[str]) -> bool:
    """True if `path` matches a `.gitattributes` pattern such as `*.tif` or
    `submissions/**/*.jpg`. A pattern without a slash matches the file name in
    any folder."""
    name = path.rsplit("/", 1)[-1]
    for p in patterns:
        if "/" not in p.strip("/"):
            if fnmatch.fnmatchcase(name, p):
                return True
            continue
        p = p.lstrip("/")
        # "a/**/b" also matches "a/b".
        candidates = {p, p.replace("/**/", "/")}
        if any(fnmatch.fnmatchcase(path, c) for c in candidates):
            return True
    return False


def patterns(gitattributes: str) -> list[str]:
    """The patterns of the `filter=lfs` lines of a `.gitattributes` text."""
    out = []
    for line in gitattributes.splitlines():
        words = line.split()
        if words and not words[0].startswith("#") and "filter=lfs" in words[1:]:
            out.append(words[0])
    return out


def client_credentials(
    token_url: str,
    client_id: str,
    client_secret: str,
    *,
    user: str = "git",
    client: httpx2.AsyncClient | None = None,
    timeout: float = 30,
) -> Credentials:
    """`credentials` for `LfsStore` from an OAuth 2 client credentials grant
    (a Keycloak service account, for example). Each call gets a new access
    token and answers (`user`, token)."""

    async def get() -> tuple[str, str]:
        c = client or httpx2.AsyncClient(timeout=timeout)
        try:
            # In the form body, not as Basic auth: a client ID such as
            # "lfs:EPFL-ENAC:write" holds colons, and Basic auth splits at the first.
            r = await c.post(
                token_url,
                data={
                    "grant_type": "client_credentials",
                    "client_id": client_id,
                    "client_secret": client_secret,
                },
            )
        finally:
            if client is None:
                await c.aclose()
        if r.status_code != 200:
            raise LfsError(f"token endpoint answered {r.status_code}")
        token = r.json().get("access_token")
        if not token:
            raise LfsError("token endpoint answered no access_token")
        return user, token

    return get


class LfsStore:
    """Uploads tracked files to one LFS endpoint.

    `url` is the LFS endpoint, for example the `[lfs] url` of `.lfsconfig`, or
    `https://github.com/<owner>/<repo>.git/info/lfs` on GitHub. `credentials`
    answers the Basic user and password, and is called for each upload, so a
    short-lived token stays fresh. `patterns` are the LFS lines of
    `.gitattributes`.
    """

    def __init__(
        self,
        url: str,
        credentials: Credentials,
        patterns: Sequence[str],
        *,
        client: httpx2.AsyncClient | None = None,
        timeout: float = 60,
    ):
        self.url = url.rstrip("/")
        self.credentials = credentials
        self.patterns = list(patterns)
        self._client = client
        self.timeout = timeout

    async def store(self, files: dict[str, bytes]) -> dict[str, bytes]:
        """`files` with each tracked file uploaded and replaced by its pointer."""
        objects = {
            hashlib.sha256(data).hexdigest(): data
            for path, data in files.items()
            if tracked(path, self.patterns)
        }
        if objects:
            await self.upload(list(objects.values()))
        return {
            path: pointer(data) if tracked(path, self.patterns) else data
            for path, data in files.items()
        }

    async def upload(self, blobs: Sequence[bytes]) -> None:
        by_oid = {hashlib.sha256(b).hexdigest(): b for b in blobs}
        user, password = await self.credentials()
        auth = httpx2.BasicAuth(user, password)
        client = self._client or httpx2.AsyncClient(timeout=self.timeout)
        try:
            answer = await client.post(
                f"{self.url}/objects/batch",
                auth=auth,
                headers={"Accept": MEDIA_TYPE, "Content-Type": MEDIA_TYPE},
                json={
                    "operation": "upload",
                    "transfers": ["basic"],
                    "objects": [{"oid": o, "size": len(b)} for o, b in by_oid.items()],
                    "hash_algo": "sha256",
                },
            )
            if answer.status_code != 200:
                raise LfsError(
                    f"LFS batch answered {answer.status_code}: {_message(answer)}"
                )
            limit = asyncio.Semaphore(MAX_UPLOADS)

            async def one(obj: dict) -> None:
                oid = obj.get("oid")
                if oid not in by_oid:
                    raise LfsError(f"LFS batch answered an unknown object {oid!r}")
                if "error" in obj:
                    e = obj["error"]
                    raise LfsError(
                        f"LFS refused {oid}: {e.get('code')} {e.get('message')}"
                    )
                actions = obj.get("actions") or {}
                if "upload" not in actions:
                    return  # The server has it already.
                async with limit:
                    await self._put(
                        client, self._auth(actions["upload"], auth), by_oid[oid]
                    )
                    if "verify" in actions:
                        verify = self._auth(actions["verify"], auth)
                        await self._verify(client, verify, oid, len(by_oid[oid]))

            await asyncio.gather(*(one(o) for o in answer.json().get("objects", [])))
        finally:
            if self._client is None:
                await client.aclose()

    def _auth(self, action: dict, auth: httpx2.BasicAuth) -> dict:
        """`action` with our credentials if it carries none and points to the LFS
        host, as git-lfs does. Another host (a storage URL) never gets them."""
        header = {k.lower() for k in action.get("header", {})}
        same_host = httpx2.URL(action["href"]).host == httpx2.URL(self.url).host
        if "authorization" in header or not same_host:
            return action
        return {**action, "auth": auth}

    @staticmethod
    async def _put(client: httpx2.AsyncClient, action: dict, data: bytes) -> None:
        headers = {
            "Content-Type": "application/octet-stream",
            **action.get("header", {}),
        }
        r = await client.put(
            action["href"], content=data, headers=headers, auth=action.get("auth")
        )
        if r.status_code not in (200, 201):
            raise LfsError(f"LFS upload answered {r.status_code}: {_message(r)}")

    @staticmethod
    async def _verify(
        client: httpx2.AsyncClient, action: dict, oid: str, size: int
    ) -> None:
        headers = {
            "Accept": MEDIA_TYPE,
            "Content-Type": MEDIA_TYPE,
            **action.get("header", {}),
        }
        r = await client.post(
            action["href"],
            json={"oid": oid, "size": size},
            headers=headers,
            auth=action.get("auth"),
        )
        if r.status_code != 200:
            raise LfsError(f"LFS verify answered {r.status_code}: {_message(r)}")


def _message(r: httpx2.Response) -> str:
    try:
        return str(r.json().get("message", r.reason_phrase))
    except ValueError:
        return r.reason_phrase
