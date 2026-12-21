"""Git LFS: a file that matches a tracked pattern goes to the LFS server, and the
commit holds its pointer file. `LfsStore.download` reads the file back.

Install the `lfs` extra. The `github` extra has it too. This module needs no
package of a git host.

Written from the Git LFS specification (batch API and pointer format):
https://github.com/git-lfs/git-lfs/tree/main/docs
"""

import asyncio
import fnmatch
import hashlib
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from pathlib import Path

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
BATCH = 20  # objects per batch request: fresh credentials and URLs for each group
CHUNK = 2**20

Credentials = Callable[[], Awaitable[tuple[str, str]]]
Source = bytes | Path
"""A file's content, or the local file that holds it."""


class LfsError(Exception):
    """The LFS server refused an object, or answered something we cannot use."""


def pointer(data: bytes) -> bytes:
    """The pointer file that git commits in place of `data`."""
    return _pointer(hashlib.sha256(data).hexdigest(), len(data))


_POINTER = re.compile(
    rb"version https://git-lfs\.github\.com/spec/v1\n"
    rb"(?:[a-z0-9.-]+ [^\n]*\n)*?"  # other keys, sorted, before oid and size
    rb"oid sha256:([0-9a-f]{64})\n"
    rb"size (0|[1-9][0-9]{0,18})\n?"
)


def _read_pointer(data: bytes) -> tuple[str, int]:
    """(SHA256, size) of a pointer file. Raise `LfsError` for another file."""
    match = _POINTER.fullmatch(data)
    if match is None:
        raise LfsError("This file is not an LFS pointer")
    return match[1].decode(), int(match[2])


def _pointer(oid: str, size: int) -> bytes:
    spec = "https://git-lfs.github.com/spec/v1"
    return f"version {spec}\noid sha256:{oid}\nsize {size}\n".encode()


def _digest(source: Source) -> tuple[str, int]:
    """(SHA256, size) of `source`; a file is read in chunks."""
    if isinstance(source, bytes):
        return hashlib.sha256(source).hexdigest(), len(source)
    with open(source, "rb") as f:
        oid = hashlib.file_digest(f, "sha256").hexdigest()
        return oid, f.tell()


def _read(source: Source) -> bytes:
    return source if isinstance(source, bytes) else source.read_bytes()


async def _chunks(path: Path) -> AsyncIterator[bytes]:
    with open(path, "rb") as f:
        while chunk := await asyncio.to_thread(f.read, CHUNK):
            yield chunk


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

    async def store(self, files: Mapping[str, Source]) -> dict[str, bytes]:
        """`files` with each tracked file uploaded and replaced by its pointer.

        A value is the content, or a `Path` to the local file: such a file is
        hashed and uploaded in chunks, never held in memory. The other files
        are read."""
        out: dict[str, bytes] = {}
        objects: dict[str, tuple[Source, int]] = {}
        for path, source in files.items():
            if not tracked(path, self.patterns):
                out[path] = _read(source)
                continue
            oid, size = await asyncio.to_thread(_digest, source)
            objects[oid] = (source, size)
            out[path] = _pointer(oid, size)
        await self._upload(objects)
        return out

    async def download(self, pointer: bytes) -> AsyncIterator[bytes]:
        """The content of the object that `pointer` names, in chunks. Raise
        `LfsError` when `pointer` is not a pointer, when the server refuses, or
        at the end when the content is not the one of the pointer."""
        oid, size = _read_pointer(pointer)
        client = self._client or httpx2.AsyncClient(timeout=self.timeout)
        try:
            user, password = await self.credentials()
            auth = httpx2.BasicAuth(user, password)
            answer = await client.post(
                f"{self.url}/objects/batch",
                auth=auth,
                headers={"Accept": MEDIA_TYPE, "Content-Type": MEDIA_TYPE},
                json={
                    "operation": "download",
                    "transfers": ["basic"],
                    "objects": [{"oid": oid, "size": size}],
                    "hash_algo": "sha256",
                },
            )
            if answer.status_code != 200:
                raise LfsError(
                    f"LFS batch answered {answer.status_code}: {_message(answer)}"
                )
            obj = next(
                (o for o in answer.json().get("objects", []) if o.get("oid") == oid),
                None,
            )
            if obj is None:
                raise LfsError(f"LFS batch did not answer for {oid}")
            if "error" in obj:
                e = obj["error"]
                raise LfsError(f"LFS refused {oid}: {e.get('code')} {e.get('message')}")
            action = (obj.get("actions") or {}).get("download")
            if action is None:
                raise LfsError(f"LFS gave no download for {oid}")
            action = self._auth(action, auth)
            request = client.build_request(
                "GET", action["href"], headers=action.get("header", {})
            )
            r = await client.send(request, auth=action.get("auth"), stream=True)
            try:
                if r.status_code != 200:
                    await r.aread()
                    raise LfsError(f"LFS download answered {r.status_code}")
                digest, n = hashlib.sha256(), 0
                async for chunk in r.aiter_bytes(CHUNK):
                    digest.update(chunk)
                    n += len(chunk)
                    yield chunk
                if n != size or digest.hexdigest() != oid:
                    raise LfsError(f"LFS gave another content for {oid}")
            finally:
                await r.aclose()
        finally:
            if self._client is None:
                await client.aclose()

    async def upload(self, blobs: Sequence[bytes]) -> None:
        await self._upload({hashlib.sha256(b).hexdigest(): (b, len(b)) for b in blobs})

    async def _upload(self, objects: dict[str, tuple[Source, int]]) -> None:
        oids = list(objects)
        client = self._client or httpx2.AsyncClient(timeout=self.timeout)
        try:
            for i in range(0, len(oids), BATCH):
                group = {o: objects[o] for o in oids[i : i + BATCH]}
                await self._batch(client, group)
        finally:
            if self._client is None:
                await client.aclose()

    async def _batch(
        self, client: httpx2.AsyncClient, objects: dict[str, tuple[Source, int]]
    ) -> None:
        user, password = await self.credentials()
        auth = httpx2.BasicAuth(user, password)
        answer = await client.post(
            f"{self.url}/objects/batch",
            auth=auth,
            headers={"Accept": MEDIA_TYPE, "Content-Type": MEDIA_TYPE},
            json={
                "operation": "upload",
                "transfers": ["basic"],
                "objects": [{"oid": o, "size": n} for o, (_, n) in objects.items()],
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
            if oid not in objects:
                raise LfsError(f"LFS batch answered an unknown object {oid!r}")
            if "error" in obj:
                e = obj["error"]
                raise LfsError(f"LFS refused {oid}: {e.get('code')} {e.get('message')}")
            actions = obj.get("actions") or {}
            if "upload" not in actions:
                return  # The server has it already.
            source, size = objects[oid]
            async with limit:
                await self._put(
                    client, self._auth(actions["upload"], auth), source, size
                )
                if "verify" in actions:
                    verify = self._auth(actions["verify"], auth)
                    await self._verify(client, verify, oid, size)

        await asyncio.gather(*(one(o) for o in answer.json().get("objects", [])))

    def _auth(self, action: dict, auth: httpx2.BasicAuth) -> dict:
        """`action` with our credentials if it carries none and points to the LFS
        host, as git-lfs does. Another host (a storage URL) never gets them."""
        header = {k.lower() for k in action.get("header", {})}
        same_host = httpx2.URL(action["href"]).host == httpx2.URL(self.url).host
        if "authorization" in header or not same_host:
            return action
        return {**action, "auth": auth}

    @staticmethod
    async def _put(
        client: httpx2.AsyncClient, action: dict, source: Source, size: int
    ) -> None:
        # An explicit Content-Length: a streamed body would go chunked otherwise,
        # and storage servers (S3 presigned URLs) refuse chunked uploads.
        headers = {
            "Content-Type": "application/octet-stream",
            "Content-Length": str(size),
            **action.get("header", {}),
        }
        content = source if isinstance(source, bytes) else _chunks(source)
        r = await client.put(
            action["href"], content=content, headers=headers, auth=action.get("auth")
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
