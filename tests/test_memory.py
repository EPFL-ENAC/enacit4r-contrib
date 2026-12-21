"""Peak memory of an import: it must not grow with the size of the upload.

A child process posts a 200 MB zip of 20 photos (random bytes, so the zip does
not compress them) through the router, a validator that reads each file, and
the sink with the default `prepare`. It merges the table, uploads the photos to a
fake LFS server and commits the rest.
"""

import os
import subprocess
import sys
import textwrap
import zipfile

import pytest

PHOTOS = 20
PHOTO_BYTES = 10 * 2**20
MAX_GROWTH = 100 * 2**20  # The upload is 200 MB: holding it would pass this.

CHILD = textwrap.dedent(
    """
    import asyncio, hashlib, json, resource, sys
    import httpx, httpx2
    from fastapi import FastAPI
    from enacit4r_contrib import Pipeline, contribution_router
    from enacit4r_contrib.lfs import LfsStore
    from enacit4r_contrib.sinks import PullRequestSink
    from enacit4r_contrib.testing import FakeRepo

    def peak():
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return rss if sys.platform == "darwin" else rss * 1024  # Linux: KiB

    def lfs_server(request):
        if request.url.path.endswith("/objects/batch"):
            objects = json.loads(request.content)["objects"]
            for o in objects:
                o["actions"] = {"upload": {"href": f"https://lfs.t/o/{o['oid']}"}}
            return httpx2.Response(200, json={"objects": objects})
        return httpx2.Response(200)

    class Streaming(httpx2.AsyncBaseTransport):
        # Reads a PUT body chunk by chunk, as a real server would.
        async def handle_async_request(self, request):
            if request.method == "PUT":
                h = hashlib.sha256()
                async for chunk in request.stream:
                    h.update(chunk)
                assert h.hexdigest() == request.url.path.rsplit("/", 1)[-1]
                return httpx2.Response(200)
            await request.aread()
            return lfs_server(request)

    async def validate(bundle):
        for path in bundle:
            bundle[path]  # one file at a time
        return []

    async def credentials():
        return "git", "token"

    async def main(upload):
        repo = FakeRepo(files={".contrib.toml": b'[[tables]]\\npath = "data.csv"',
                               "data.csv": b"id\\n"})
        lfs = LfsStore("https://lfs.t/api", credentials, ["*.jpg"],
                       client=httpx2.AsyncClient(transport=Streaming()))
        app = FastAPI()
        sink = PullRequestSink(repo, base="main", lfs=lfs)
        app.include_router(contribution_router(Pipeline(validate, sink),
                                               allow=["*.jpg", "*.csv"],
                                               max_file_bytes=2**30,
                                               max_total_bytes=2**31))
        person = {"name": "Ada", "email": "ada@example.org", "institution": "EPFL"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app),
                                     base_url="http://t") as c:
            await c.post("/validate", files=[("files", ("x.csv", b"1"))])
            before = peak()
            with open(upload, "rb") as f:
                files = [("files", ("up.zip", f, "application/zip"))]
                r = await c.post("/contributions", data=person, files=files,
                                 timeout=None)
        assert r.status_code == 201, r.text
        assert len(repo.commits[0]["files"]) == %d
        assert repo.commits[0]["files"]["data.csv"] == b"id\\n1\\n"
        print(before, peak())

    asyncio.run(main(sys.argv[1]))
    """
    % (PHOTOS + 1)
)


@pytest.mark.slow
def test_peak_memory_stays_flat_for_a_200_mb_upload(tmp_path):
    upload = tmp_path / "up.zip"
    with zipfile.ZipFile(upload, "w") as zf:
        zf.writestr("up/data.csv", b"id\n1\n")
        for i in range(PHOTOS):
            with zf.open(f"up/photo{i}.jpg", "w") as member:
                for _ in range(PHOTO_BYTES // 2**20):
                    member.write(os.urandom(2**20))
    env = {**os.environ, "TMPDIR": str(tmp_path)}
    out = subprocess.run(
        [sys.executable, "-c", CHILD, str(upload)],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    ).stdout
    before, after = map(int, out.split())
    assert after - before < MAX_GROWTH, (before, after)
    # The request removed its folder: only the zip stays.
    assert [p.name for p in tmp_path.iterdir()] == ["up.zip"]
