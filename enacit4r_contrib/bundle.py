"""Read a browser upload (loose files, .zip, .tar.gz) into a Bundle.

Threat model: the upload is untrusted, and its paths become paths in a git commit.
"""

import fnmatch
import io
import stat
import tarfile
import tempfile
import zipfile
import zlib
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import IO

from enacit4r_contrib.issues import Issue
from enacit4r_contrib.pipeline import Bundle
from enacit4r_contrib.repo import Source

JUNK_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}
ARCHIVE_ERRORS = (
    zipfile.BadZipFile,
    tarfile.TarError,
    zlib.error,
    OSError,
    EOFError,
    RuntimeError,  # encrypted or unsupported zip member
)


CHUNK = 2**20
MAX_FILE_BYTES = 2**30  # 1 GiB: one file, or one archive before extraction
MAX_TOTAL_BYTES = 2 * 2**30  # 2 GiB: all files, after extraction
MAX_FILES = 5000  # files of one upload, after extraction


class BundleError(Exception):
    """The whole upload is refused; str(e) is shown to the user."""


class FileBundle(Mapping[str, bytes]):
    """A bundle whose files stay on disk, in `dir`. `bundle[path]` reads one
    file. To keep memory low, read one file at a time: `dict(bundle)` or
    `sorted(bundle.items())` read them all."""

    def __init__(self, dir: str | Path, files: Mapping[str, Path] = ()):
        self.dir = Path(dir)
        self.files: dict[str, Path] = dict(files)

    def __getitem__(self, path: str) -> bytes:
        return self.files[path].read_bytes()

    def __contains__(self, path: object) -> bool:
        return path in self.files

    def __iter__(self) -> Iterator[str]:
        return iter(self.files)

    def __len__(self) -> int:
        return len(self.files)

    def path(self, path: str) -> Path:
        """The local file that holds `path`."""
        return self.files[path]

    def add(self, path: str, data: bytes) -> None:
        """Write `data` to a new file in `dir` and add it as `path`."""
        with tempfile.NamedTemporaryFile(dir=self.dir, delete=False) as f:
            f.write(data)
        self.files[path] = Path(f.name)


def source(bundle: Bundle, path: str) -> Source:
    """What to give to `Changes` for the file `path`: its local file for a
    `FileBundle`, so the bytes stay on the disk, or its bytes for a dict."""
    return bundle.path(path) if isinstance(bundle, FileBundle) else bundle[path]


def read_upload(
    items: list[tuple[str, bytes | IO[bytes]]],
    *,
    allow: list[str],
    skip: list[str] = (),
    max_files: int = MAX_FILES,
    max_file_bytes: int = MAX_FILE_BYTES,
    max_total_bytes: int = MAX_TOTAL_BYTES,
    ignore_case: bool = False,
    unexpected: str = "Unexpected file: not part of the template",
    dir: str | Path | None = None,
) -> tuple[Bundle, list[Issue]]:
    """Each item is (name, bytes or a binary file). An archive is read from its
    file, one entry at a time.

    dir=None: the bundle is a dict in memory. Else each file is written to a new
    file in `dir` and the bundle is a `FileBundle`: memory stays low whatever
    the upload size. The caller removes `dir`.

    ignore_case=True: `allow` and `skip` globs match in any case (`*.ply`
    matches `X.PLY`). The bundle keeps the original case of each path."""

    def matches(path: str, globs) -> bool:
        if ignore_case:
            path, globs = path.lower(), [g.lower() for g in globs]
        return any(fnmatch.fnmatchcase(path, glob) for glob in globs)

    files: list[tuple[str, bytes | Path]] = []
    total = 0
    for source, name, stream in _entries(items):
        path = safe_path(name)
        segments = path.split("/")
        if "__MACOSX" in segments or _is_junk(segments[-1]):
            continue
        if len(files) >= max_files:
            raise BundleError(f"Too many files (max {max_files})")
        # Read one byte past each cap so an oversized file is detected without
        # reading it all, whatever size the archive declares.
        limit = min(max_file_bytes, max_total_bytes - total) + 1
        try:
            if dir is None:
                data = stream.read(limit)
                size = len(data)
            else:
                # An opaque name: two paths that differ only in case stay two files.
                with tempfile.NamedTemporaryFile(dir=dir, delete=False) as out:
                    size = _copy(stream, out, limit)
                data = Path(out.name)
        except ARCHIVE_ERRORS:
            raise BundleError(f"Could not read archive {source}") from None
        if size > max_file_bytes:
            raise BundleError(f"File too large: {path} (max {max_file_bytes} bytes)")
        total += size
        if total > max_total_bytes:
            raise BundleError(f"Upload too large (max {max_total_bytes} bytes)")
        files.append((path, data))

    files = _strip_top_folder(files)
    bundle: dict[str, bytes | Path] = {}
    issues: list[Issue] = []
    seen: set[str] = set()
    for path, data in files:
        if path in seen:
            issues.append(Issue("Duplicate file", file=path))
        elif matches(path, skip):
            issues.append(
                Issue(
                    "Skipped: this upload does not take this file",
                    file=path,
                    severity="warning",
                )
            )
        elif not matches(path, allow):
            issues.append(Issue(unexpected, file=path))
        else:
            bundle[path] = data
        seen.add(path)
    if not bundle:
        issues.append(Issue("No files to submit"))
    if dir is not None:
        return FileBundle(dir, bundle), issues
    return bundle, issues


def _copy(src: IO[bytes], dst: IO[bytes], limit: int) -> int:
    """Copy at most `limit` bytes in chunks; return the count."""
    n = 0
    while n < limit and (chunk := src.read(min(CHUNK, limit - n))):
        dst.write(chunk)
        n += len(chunk)
    return n


def _entries(
    items: list[tuple[str, bytes | IO[bytes]]],
) -> Iterator[tuple[str, str, IO[bytes]]]:
    """Yield (item name, file path, stream) for each file, archives expanded."""
    for name, data in items:
        if isinstance(data, bytes):
            data = io.BytesIO(data)
        lower = name.lower()
        if lower.endswith(".zip"):
            reader = _zip_entries
        elif lower.endswith((".tar.gz", ".tgz")):
            reader = _tar_entries
        else:
            yield name, name, data
            continue
        try:
            for path, stream in reader(data):
                yield name, path, stream
        except ARCHIVE_ERRORS:
            raise BundleError(f"Could not read archive {name}") from None


def _zip_entries(data: IO[bytes]) -> Iterator[tuple[str, IO[bytes]]]:
    with zipfile.ZipFile(data) as zf:
        for info in zf.infolist():
            # A symbolic link is skipped, as in a tar.
            if not info.is_dir() and not stat.S_ISLNK(info.external_attr >> 16):
                with zf.open(info) as member:
                    yield info.filename, member


def _tar_entries(data: IO[bytes]) -> Iterator[tuple[str, IO[bytes]]]:
    with tarfile.open(fileobj=data, mode="r:gz") as tf:
        for info in tf:
            member = tf.extractfile(info) if info.isreg() else None
            if member is not None:
                yield info.name, member


def safe_path(name: str) -> str:
    path = name.removeprefix("./")
    if (
        path.startswith("/")
        or "\\" in path
        or "\x00" in path
        or any(seg in ("", ".", "..") for seg in path.split("/"))
    ):
        raise BundleError(f"Unsafe path: {name!r}")
    return path


def _is_junk(basename: str) -> bool:
    return basename in JUNK_NAMES or basename.startswith("._")


def _strip_top_folder(files: list[tuple[str, object]]) -> list[tuple[str, object]]:
    parts = [path.split("/", 1) for path, _ in files]
    tops = {p[0] for p in parts}
    if not files or len(tops) != 1 or any(len(p) < 2 for p in parts):
        return files
    return [(p[1], data) for p, (_, data) in zip(parts, files, strict=True)]
