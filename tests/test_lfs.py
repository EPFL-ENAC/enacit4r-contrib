"""LFS uploads against a fake LFS server (the batch API of the Git LFS spec)."""

import base64
import hashlib
import json
import subprocess
import sys
import textwrap
from datetime import date
from urllib.parse import parse_qsl

import httpx
import httpx2
import pytest
from fastapi import FastAPI

from enacit4r_contrib import Contributor, FileBundle, Person, Report
from enacit4r_contrib.curation import curation_router
from enacit4r_contrib.lfs import (
    LfsError,
    LfsStore,
    client_credentials,
    patterns,
    pointer,
    tracked,
)
from enacit4r_contrib.sinks import PullRequestSink
from enacit4r_contrib.testing import FakeRepo

TABLES = {".contrib.toml": b'[[tables]]\npath = "data.csv"\n', "data.csv": b"id\n"}

URL = "https://lfs.example/api/org/data"
PHOTO = b"\xff\xd8 a jpeg"
OID = hashlib.sha256(PHOTO).hexdigest()


class FakeLfs:
    """Keeps uploaded objects. Upload and verify go to the LFS host itself."""

    def __init__(self, have=(), error=None):
        self.objects = {o: b"" for o in have}
        self.error = error
        self.auth = []
        self.batches = []
        self.puts = []
        self.downloads = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.auth.append(
            (request.method, request.url.path, request.headers.get("authorization"))
        )
        if request.url.path.endswith("/objects/batch"):
            body = json.loads(request.content)
            if body["operation"] == "download":
                return self.download(body)
            assert body["operation"] == "upload"
            self.batches.append([o["oid"] for o in body["objects"]])
            out = []
            for o in body["objects"]:
                if self.error:
                    out.append({**o, "error": {"code": 422, "message": self.error}})
                elif o["oid"] in self.objects:
                    out.append(o)
                else:
                    href = f"{URL}/object/{o['oid']}"
                    out.append(
                        {
                            **o,
                            "actions": {
                                "upload": {"href": href},
                                "verify": {"href": f"{URL}/verify"},
                            },
                        }
                    )
            return httpx2.Response(200, json={"objects": out})
        if request.method == "PUT":
            oid = request.url.path.rsplit("/", 1)[-1]
            self.puts.append(request.headers)
            assert hashlib.sha256(request.content).hexdigest() == oid
            assert int(request.headers["content-length"]) == len(request.content)
            assert "transfer-encoding" not in request.headers
            self.objects[oid] = request.content
            return httpx2.Response(200)
        if request.url.path.endswith("/verify"):
            ok = json.loads(request.content)["oid"] in self.objects
            return httpx2.Response(200 if ok else 404)
        if request.method == "GET" and "/object/" in request.url.path:
            oid = request.url.path.rsplit("/", 1)[-1]
            return httpx2.Response(200, content=self.objects[oid])
        return httpx2.Response(404)

    def download(self, body):
        self.downloads.append([o["oid"] for o in body["objects"]])
        out = []
        for o in body["objects"]:
            if self.error or o["oid"] not in self.objects:
                out.append({**o, "error": {"code": 404, "message": "not found"}})
            else:
                href = f"{URL}/object/{o['oid']}"
                out.append({**o, "actions": {"download": {"href": href}}})
        return httpx2.Response(200, json={"objects": out})


def store(server, patterns=("submissions/**/*.jpg",)):
    async def credentials():
        return "git", "token"

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(server))
    return LfsStore(URL, credentials, patterns, client=client)


def test_pointer_matches_the_spec():
    assert pointer(b"hello\n") == (
        b"version https://git-lfs.github.com/spec/v1\n"
        b"oid sha256:5891b5b522d5df086d0ff0b110fbd9d21bb4fc7163af34d08286a2e846f6be03\n"
        b"size 6\n"
    )


@pytest.mark.parametrize(
    "path, patterns, expected",
    [
        ("submissions/x/a.jpg", ["submissions/**/*.jpg"], True),
        ("submissions/a.jpg", ["submissions/**/*.jpg"], True),
        ("submissions/x/a.csv", ["submissions/**/*.jpg"], False),
        ("other/x/a.jpg", ["submissions/**/*.jpg"], False),
        ("deep/folder/scan.tif", ["*.tif"], True),
        ("scan.TIF", ["*.tif"], False),
        ("data/07_fig_setup/p.jpg", ["data/07_fig_setup/**"], True),
    ],
)
def test_tracked(path, patterns, expected):
    assert tracked(path, patterns) is expected


async def test_store_uploads_tracked_files_and_commits_pointers():
    server = FakeLfs()
    files = {"submissions/x/a.jpg": PHOTO, "submissions/x/data.csv": b"id\n1\n"}

    out = await store(server).store(files)

    assert out == {
        "submissions/x/a.jpg": pointer(PHOTO),
        "submissions/x/data.csv": b"id\n1\n",
    }
    assert server.objects[OID] == PHOTO
    basic = "Basic " + base64.b64encode(b"git:token").decode()
    assert [a for _, _, a in server.auth] == [
        basic,
        basic,
        basic,
    ]  # batch, upload, verify


async def test_an_object_the_server_has_is_not_uploaded_again():
    server = FakeLfs(have=[OID])
    await store(server).store({"submissions/x/a.jpg": PHOTO})
    assert [m for m, _, _ in server.auth] == ["POST"]


async def test_a_refused_object_raises():
    with pytest.raises(LfsError, match="422 too big"):
        await store(FakeLfs(error="too big")).store({"submissions/x/a.jpg": PHOTO})


async def test_a_refused_batch_raises():
    def forbidden(request):
        return httpx2.Response(403, json={"message": "Insufficient permissions"})

    with pytest.raises(LfsError, match="403: Insufficient permissions"):
        await store(forbidden).store({"submissions/x/a.jpg": PHOTO})


async def test_storage_on_another_host_gets_no_credentials():
    seen = {}

    def server(request):
        seen[request.method] = request.headers.get("authorization")
        if request.method == "POST":
            href = "https://bucket.example/obj?signature=x"
            return httpx2.Response(
                200,
                json={
                    "objects": [
                        {
                            "oid": OID,
                            "size": len(PHOTO),
                            "actions": {"upload": {"href": href}},
                        }
                    ]
                },
            )
        return httpx2.Response(200)

    await store(server).store({"submissions/x/a.jpg": PHOTO})
    assert seen["POST"] and seen["PUT"] is None


async def test_the_sink_commits_the_pointer():
    server = FakeLfs()
    repo = FakeRepo(files=dict(TABLES))
    sink = PullRequestSink(
        repo, base="main", today=lambda: date(2026, 12, 9), lfs=store(server, ["*.jpg"])
    )
    ada = Contributor(name="Ada", email="ada@example.org", institution="EPFL")

    await sink.submit({"photo.jpg": PHOTO, "data.csv": b"id\n1\n"}, ada, Report([]))

    files = repo.commits[0]["files"]
    assert files["photo.jpg"] == pointer(PHOTO)
    assert files["data.csv"] == b"id\n1\n"
    assert server.objects[OID] == PHOTO


def test_patterns_reads_the_lfs_lines_of_gitattributes():
    text = (
        "# Photos\n"
        "data/07_fig_setup/** filter=lfs diff=lfs merge=lfs -text\n"
        "*.csv text eol=lf\n"
        "\n"
        "submissions/**/*.jpg filter=lfs diff=lfs merge=lfs -text\n"
    )
    assert patterns(text) == ["data/07_fig_setup/**", "submissions/**/*.jpg"]


TOKEN_URL = "https://sso.example/realms/r/protocol/openid-connect/token"


async def test_client_credentials_gets_a_new_token_for_each_call():
    seen = []

    def sso(request):
        form = dict(parse_qsl(request.content.decode()))
        seen.append((form, request.headers.get("authorization")))
        return httpx2.Response(200, json={"access_token": f"jwt{len(seen)}"})

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(sso))
    get = client_credentials(TOKEN_URL, "lfs:org:write", "s3cret", client=client)

    assert await get() == ("git", "jwt1")
    assert await get() == ("git", "jwt2")
    # The client ID keeps its colons: it goes in the form body, not in Basic auth.
    form = {
        "grant_type": "client_credentials",
        "client_id": "lfs:org:write",
        "client_secret": "s3cret",
    }
    assert seen == [(form, None)] * 2


async def test_client_credentials_refused_raises():
    def sso(request):
        return httpx2.Response(401, json={"error": "unauthorized_client"})

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(sso))
    get = client_credentials(TOKEN_URL, "id", "bad", client=client)
    with pytest.raises(LfsError, match="401"):
        await get()


async def test_store_with_client_credentials_sends_the_token():
    def sso(request):
        return httpx2.Response(200, json={"access_token": "jwt"})

    server = FakeLfs()
    sso_client = httpx2.AsyncClient(transport=httpx2.MockTransport(sso))
    lfs = LfsStore(
        URL,
        client_credentials(TOKEN_URL, "id", "secret", client=sso_client),
        ["submissions/**/*.jpg"],
        client=httpx2.AsyncClient(transport=httpx2.MockTransport(server)),
    )
    await lfs.store({"submissions/x/a.jpg": PHOTO})
    basic = "Basic " + base64.b64encode(b"git:jwt").decode()
    assert {a for _, _, a in server.auth} == {basic}


def _on_disk(tmp_path, data: bytes, name="photo"):
    path = tmp_path / name
    path.write_bytes(data)
    return path


async def test_a_file_on_disk_is_hashed_and_uploaded_in_chunks(tmp_path, monkeypatch):
    monkeypatch.setattr("enacit4r_contrib.lfs.CHUNK", 1000)
    data = bytes(range(256)) * 100  # 25.6 kB: 26 chunks
    server = FakeLfs()

    out = await store(server).store(
        {"submissions/x/a.jpg": _on_disk(tmp_path, data), "submissions/x/b.csv": b"1"}
    )

    assert out == {"submissions/x/a.jpg": pointer(data), "submissions/x/b.csv": b"1"}
    oid = hashlib.sha256(data).hexdigest()
    assert server.objects[oid] == data
    assert server.puts[0]["content-length"] == str(len(data))


async def test_an_untracked_file_on_disk_is_read_for_the_commit(tmp_path):
    out = await store(FakeLfs()).store({"x/data.csv": _on_disk(tmp_path, b"id\n")})
    assert out == {"x/data.csv": b"id\n"}


async def test_a_file_on_disk_the_server_has_is_not_uploaded_again(tmp_path):
    server = FakeLfs(have=[OID])
    out = await store(server).store({"submissions/x/a.jpg": _on_disk(tmp_path, PHOTO)})
    assert out == {"submissions/x/a.jpg": pointer(PHOTO)}
    assert [m for m, _, _ in server.auth] == ["POST"]


async def test_a_streamed_upload_to_another_host_gets_no_credentials(tmp_path):
    seen = []

    def server(request):
        seen.append((request.url.host, request.headers.get("authorization")))
        if request.method == "POST":
            href = "https://bucket.example/obj?signature=x"
            obj = {
                "oid": OID,
                "size": len(PHOTO),
                "actions": {"upload": {"href": href}},
            }
            return httpx2.Response(200, json={"objects": [obj]})
        assert request.content == PHOTO
        assert request.headers["content-length"] == str(len(PHOTO))
        return httpx2.Response(200)

    await store(server).store({"submissions/x/a.jpg": _on_disk(tmp_path, PHOTO)})
    basic = "Basic " + base64.b64encode(b"git:token").decode()
    assert seen == [("lfs.example", basic), ("bucket.example", None)]


async def test_objects_go_in_groups_with_fresh_credentials(tmp_path):
    calls = []

    async def credentials():
        calls.append(1)
        return "git", f"token{len(calls)}"

    server = FakeLfs()
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(server))
    lfs = LfsStore(URL, credentials, ["*.jpg"], client=client)
    files = {f"p{i}.jpg": _on_disk(tmp_path, b"%d" % i, f"p{i}") for i in range(25)}

    await lfs.store(files)

    assert [len(b) for b in server.batches] == [20, 5]
    assert len(calls) == 2 and len(server.objects) == 25


async def test_the_sink_streams_a_file_bundle(tmp_path):
    server = FakeLfs()
    repo = FakeRepo(files=dict(TABLES))
    sink = PullRequestSink(repo, base="main", lfs=store(server, ["*.jpg"]))
    bundle = FileBundle(tmp_path)
    bundle.add("photo.jpg", PHOTO)
    bundle.add("data.csv", b"id\n1\n")
    ada = Contributor(name="Ada", email="ada@example.org", institution="EPFL")

    await sink.submit(bundle, ada, Report([]))

    files = repo.commits[0]["files"]
    assert files["photo.jpg"] == pointer(PHOTO)
    assert files["data.csv"] == b"id\n1\n"
    assert server.objects[OID] == PHOTO


# Read an object back.


async def read_all(chunks):
    return b"".join([c async for c in chunks])


async def test_download_gives_the_object_of_a_pointer_with_the_credentials():
    server = FakeLfs(have=())
    server.objects[OID] = PHOTO
    assert await read_all(store(server).download(pointer(PHOTO))) == PHOTO
    assert server.downloads == [[OID]]
    auth = "Basic " + base64.b64encode(b"git:token").decode()
    assert server.auth[-1] == ("GET", f"/api/org/data/object/{OID}", auth)


async def test_download_refuses_a_file_that_is_not_a_pointer():
    for data in (
        PHOTO,
        pointer(PHOTO) + b"x",
        pointer(PHOTO).replace(b"sha256", b"md5"),
    ):
        with pytest.raises(LfsError, match="not an LFS pointer"):
            await read_all(store(FakeLfs()).download(data))


async def test_download_of_a_missing_object_raises():
    with pytest.raises(LfsError, match="refused"):
        await read_all(store(FakeLfs()).download(pointer(PHOTO)))


async def test_download_of_another_content_raises_at_the_end():
    server = FakeLfs()
    server.objects[OID] = b"something else"
    with pytest.raises(LfsError, match="another content"):
        await read_all(store(server).download(pointer(PHOTO)))


async def test_a_download_on_another_host_gets_no_credentials():
    seen = {}

    def server(request):
        if request.url.path.endswith("/objects/batch"):
            href = f"https://storage.example/{OID}"
            obj = {
                "oid": OID,
                "size": len(PHOTO),
                "actions": {"download": {"href": href}},
            }
            return httpx2.Response(200, json={"objects": [obj]})
        seen["auth"] = request.headers.get("authorization")
        return httpx2.Response(200, content=PHOTO)

    assert await read_all(store(server).download(pointer(PHOTO))) == PHOTO
    assert seen == {"auth": None}


# The routes and the edit, with photos in LFS.

ADA = Contributor(name="Ada", email="ada@example.org", institution="EPFL")
OWNER = Person("a-1", "Ada", "ada@example.org")


async def lfs_contribution():
    server = FakeLfs()
    repo = FakeRepo(files=dict(TABLES))
    lfs = store(server, ["*.jpg"])
    sink = PullRequestSink(repo, base="main", lfs=lfs)
    bundle = {"photo.jpg": PHOTO, "data.csv": b"id\n1\n"}
    receipt = await sink.submit(bundle, ADA, Report([]), person=OWNER)
    return server, repo, lfs, sink, receipt


def curation_client(repo, lfs):
    async def identity():
        return OWNER

    app = FastAPI()
    router = curation_router(repo, base="main", identity=identity, lfs=lfs)
    app.include_router(router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://t")


async def test_the_file_route_gives_the_photo_and_not_its_pointer():
    server, repo, lfs, _, _ = await lfs_contribution()
    r = await curation_client(repo, lfs).get("/contributions/1/files/photo.jpg")
    assert r.status_code == 200 and r.content == PHOTO
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["x-content-type-options"] == "nosniff"
    r = await curation_client(repo, None).get("/contributions/1/files/photo.jpg")
    assert r.content == pointer(PHOTO)  # without a store, git holds the pointer
    server.objects.clear()
    r = await curation_client(repo, lfs).get("/contributions/1/files/photo.jpg")
    assert r.status_code == 502


async def test_a_kept_photo_is_not_sent_again_to_lfs():
    server, repo, lfs, sink, first = await lfs_contribution()
    uploads = len(server.puts)
    seen = []

    async def check(bundle):
        seen.append(bundle["photo.jpg"])
        return Report([])

    new = b"\xff\xd8 another photo"
    _, receipt = await sink.update(
        1,
        first.head_sha,
        {"data.csv": b"id\n1\n2\n", "new.jpg": new},
        OWNER,
        check=check,
        keep={"photo.jpg": "photo.jpg"},
    )
    assert seen == [pointer(PHOTO)]  # the validator gets what git holds
    assert len(server.puts) == uploads + 1  # only the new photo
    assert server.objects[hashlib.sha256(new).hexdigest()] == new
    files = repo.branches[repo.pulls[0]["branch"]]
    assert files["photo.jpg"] == pointer(PHOTO) and files["new.jpg"] == pointer(new)
    assert set(repo.commits[-1]["files"]) == {"data.csv", "new.jpg"}
    assert receipt.head_sha == repo.heads[repo.pulls[0]["branch"]]


def test_lfs_needs_no_package_of_github():
    """`lfs.py` with the extra `lfs` alone: githubkit can't be imported."""
    code = textwrap.dedent(
        """
        import sys

        class NoGitHub:
            def find_spec(self, name, path=None, target=None):
                if name.split(".")[0] == "githubkit":
                    raise ImportError("githubkit is not installed")

        sys.meta_path.insert(0, NoGitHub())
        from enacit4r_contrib.lfs import LfsStore
        from enacit4r_contrib.curation import curation_router
        from enacit4r_contrib.sinks import PullRequestSink
        try:
            import enacit4r_contrib.github
        except ImportError:
            print("ok")
        """
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "ok"
