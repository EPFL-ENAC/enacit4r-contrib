import io
import tarfile
import zipfile

import pytest

from enacit4r_contrib.bundle import BundleError, read_upload
from enacit4r_contrib.issues import Issue

ALLOW = ["*.csv", "*.md"]


def make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def make_tgz(entries: dict[str, bytes], symlink: str | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        if symlink:
            info = tarfile.TarInfo(symlink)
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tar.addfile(info)
    return buf.getvalue()


def test_loose_files_and_dot_slash():
    bundle, issues = read_upload(
        [("./a.csv", b"1"), ("docs/b.md", b"2")], allow=["*.csv", "docs/*.md"]
    )
    assert bundle == {"a.csv": b"1", "docs/b.md": b"2"}
    assert issues == []


def test_zip_expanded_and_dirs_skipped():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("data/", b"")
        zf.writestr("data/x.csv", b"x")
        zf.writestr("y.csv", b"y")
    bundle, issues = read_upload([("up.zip", buf.getvalue())], allow=ALLOW)
    assert bundle == {"data/x.csv": b"x", "y.csv": b"y"}
    assert issues == []


def test_tgz_symlink_skipped():
    data = make_tgz({"a.csv": b"a", "b.csv": b"b"}, symlink="link.csv")
    bundle, issues = read_upload([("up.tgz", data)], allow=ALLOW)
    assert bundle == {"a.csv": b"a", "b.csv": b"b"}
    assert issues == []


def test_tar_gz_suffix():
    bundle, _ = read_upload([("up.tar.gz", make_tgz({"a.csv": b"a"}))], allow=ALLOW)
    assert bundle == {"a.csv": b"a"}


@pytest.mark.parametrize(
    "path", ["../evil.csv", "a/../../evil.csv", "/etc/passwd", "a\\b.csv", "a\0.csv"]
)
def test_hostile_path_loose(path):
    with pytest.raises(BundleError):
        read_upload([(path, b"x")], allow=ALLOW)


def test_zip_with_traversal_refused():
    data = make_zip({"ok.csv": b"ok", "../evil.csv": b"evil"})
    with pytest.raises(BundleError, match="Unsafe path"):
        read_upload([("up.zip", data)], allow=ALLOW)


def test_zip_with_absolute_path_refused():
    data = make_zip({"/abs.csv": b"x"})
    with pytest.raises(BundleError):
        read_upload([("up.zip", data)], allow=ALLOW)


def test_tgz_with_traversal_refused():
    with pytest.raises(BundleError):
        read_upload([("up.tgz", make_tgz({"../evil.csv": b"x"}))], allow=ALLOW)


def test_junk_ignored():
    items = [
        ("a.csv", b"a"),
        ("__MACOSX/a.csv", b"j"),
        ("sub/.DS_Store", b"j"),
        ("Thumbs.db", b"j"),
        ("desktop.ini", b"j"),
        ("._a.csv", b"j"),
    ]
    bundle, issues = read_upload(items, allow=ALLOW)
    assert bundle == {"a.csv": b"a"}
    assert issues == []


def test_zip_bomb_refused():
    cap = 1000
    data = make_zip({"bomb.csv": b"0" * 10_000_000})
    assert len(data) < cap * 20  # compressed size is small
    with pytest.raises(BundleError, match="too large"):
        read_upload([("up.zip", data)], allow=ALLOW, max_file_bytes=cap)


def test_zip_bomb_lying_header_refused():
    """A member that declares a small file_size but inflates far beyond the cap."""
    data = bytearray(make_zip({"bomb.csv": b"0" * 1_000_000}))
    # patch the declared uncompressed size (local header + central directory)
    real = (1_000_000).to_bytes(4, "little")
    data = bytes(data).replace(real, (10).to_bytes(4, "little"))
    with pytest.raises(BundleError):
        read_upload([("up.zip", data)], allow=ALLOW, max_file_bytes=1000)


def test_file_too_large():
    with pytest.raises(BundleError, match="too large"):
        read_upload([("a.csv", b"x" * 11)], allow=ALLOW, max_file_bytes=10)


def test_total_too_large():
    items = [(f"{i}.csv", b"x" * 6) for i in range(2)]
    with pytest.raises(BundleError, match="Upload too large"):
        read_upload(items, allow=ALLOW, max_total_bytes=10)


def test_too_many_files():
    items = [(f"{i}.csv", b"x") for i in range(4)]
    with pytest.raises(BundleError, match="Too many files"):
        read_upload(items, allow=ALLOW, max_files=3)


def test_corrupt_archive_refused():
    with pytest.raises(BundleError, match="Could not read"):
        read_upload([("up.zip", b"not a zip")], allow=ALLOW)


def test_top_folder_stripped():
    data = make_zip({"masonry_walls/a.csv": b"a", "masonry_walls/sub/b.md": b"b"})
    bundle, issues = read_upload([("up.zip", data)], allow=["a.csv", "sub/*.md"])
    assert bundle == {"a.csv": b"a", "sub/b.md": b"b"}
    assert issues == []


def test_top_folder_kept_when_mixed():
    bundle, _ = read_upload([("x/a.csv", b"a"), ("b.csv", b"b")], allow=ALLOW)
    assert set(bundle) == {"x/a.csv", "b.csv"}


def test_unexpected_file():
    bundle, issues = read_upload([("a.csv", b"a"), ("run.exe", b"x")], allow=ALLOW)
    assert bundle == {"a.csv": b"a"}
    assert issues == [
        Issue(message="Unexpected file: not part of the template", file="run.exe")
    ]


def test_duplicate_keeps_first():
    data = make_zip({"a.csv": b"zip"})
    bundle, issues = read_upload([("a.csv", b"loose"), ("u.zip", data)], allow=ALLOW)
    assert bundle == {"a.csv": b"loose"}
    assert issues == [Issue(message="Duplicate file", file="a.csv")]


def test_empty_bundle():
    bundle, issues = read_upload([(".DS_Store", b"j")], allow=ALLOW)
    assert bundle == {}
    assert issues == [Issue(message="No files to submit")]
