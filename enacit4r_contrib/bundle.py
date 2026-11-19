"""Turn a browser upload (loose files or .zip / .tar.gz) into a Bundle, safely.

Threat model: uploads are untrusted and their paths become paths in a git commit,
so refuse traversal/absolute/odd paths, and cap bytes actually read (zip bombs).
"""

import fnmatch
import io
import tarfile
import zipfile
from collections.abc import Iterator

from enacit4r_contrib.issues import Issue
from enacit4r_contrib.pipeline import Bundle

JUNK_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}


class BundleError(Exception):
    """The whole upload is refused; str(e) is user-facing."""


def _members(name: str, data: bytes, cap: int) -> Iterator[tuple[str, bytes]]:
    """Yield (path, content) of an item, expanding archives. Reads at most cap+1."""
    lower = name.lower()
    try:
        if lower.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                for info in zf.infolist():
                    if not info.is_dir():
                        with zf.open(info) as f:
                            yield info.filename, f.read(cap + 1)
        elif lower.endswith((".tar.gz", ".tgz")):
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
                for m in tar:
                    if m.isreg():  # links, devices, dirs skipped
                        yield m.name, tar.extractfile(m).read(cap + 1)
        else:
            yield name, data
    except (zipfile.BadZipFile, tarfile.TarError, EOFError, OSError) as exc:
        raise BundleError(f"Could not read archive {name}: {exc}") from exc


def _normalise(path: str) -> str:
    if path.startswith("./"):
        path = path[2:]
    if path.startswith("/") or "\\" in path or "\0" in path:
        raise BundleError(f"Unsafe path in upload: {path!r}")
    if any(seg in ("", ".", "..") for seg in path.split("/")):
        raise BundleError(f"Unsafe path in upload: {path!r}")
    return path


def _is_junk(path: str) -> bool:
    segs = path.split("/")
    base = segs[-1]
    return "__MACOSX" in segs or base in JUNK_NAMES or base.startswith("._")


def read_upload(
    items: list[tuple[str, bytes]],
    *,
    allow: list[str],
    max_files: int = 500,
    max_file_bytes: int = 50 * 2**20,
    max_total_bytes: int = 200 * 2**20,
) -> tuple[Bundle, list[Issue]]:
    files: list[tuple[str, bytes]] = []
    total = 0
    for name, data in items:
        for raw, content in _members(name, data, max_file_bytes):
            path = _normalise(raw)
            if _is_junk(path):
                continue
            if len(content) > max_file_bytes:
                raise BundleError(
                    f"File too large: {path} (max {max_file_bytes} bytes)"
                )
            total += len(content)
            if total > max_total_bytes:
                raise BundleError(f"Upload too large (max {max_total_bytes} bytes)")
            files.append((path, content))
            if len(files) > max_files:
                raise BundleError(f"Too many files (max {max_files})")

    segs = [p.split("/") for p, _ in files]
    if segs and all(len(s) >= 2 and s[0] == segs[0][0] for s in segs):
        files = [(p.split("/", 1)[1], c) for p, c in files]

    bundle: Bundle = {}
    issues: list[Issue] = []
    seen: set[str] = set()
    for path, content in files:
        if path in seen:
            issues.append(Issue(message="Duplicate file", file=path))
            continue
        seen.add(path)
        if not any(fnmatch.fnmatchcase(path, g) for g in allow):
            issues.append(
                Issue(message="Unexpected file: not part of the template", file=path)
            )
        else:
            bundle[path] = content
    if not bundle:
        issues.append(Issue(message="No files to submit"))
    return bundle, issues
