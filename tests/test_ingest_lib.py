import csv
import io

import pytest

from enacit4r_contrib.ingest import (
    IngestError,
    Plan,
    csv_lines,
    format_issue,
    next_number,
)
from enacit4r_contrib.issues import Issue
from enacit4r_contrib.prepare import Changes, RepoBase
from enacit4r_contrib.repo import blob_sha
from enacit4r_contrib.testing import FakeRepo


def parse(data: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))


def test_next_number():
    assert next_number(["", "NaN", "12", "7.0", "text"]) == 13
    assert next_number([]) == 1


def test_format_issue():
    issue = Issue("bad", file="file.csv", row=5, column="Column")
    assert format_issue(issue) == "error: file.csv:5 [Column]: bad"


@pytest.mark.parametrize(
    "old",
    [b"\xef\xbb\xbfid,name\n1,a\n", b"id,name\r\n1,a"],
    ids=["bom-lf", "crlf-no-final-newline"],
)
def test_csv_lines_appends_after_last_line(old):
    new = [["2", 'b, "quoted"'], ["3", "c"]]
    added = csv_lines(old, new)
    assert parse(old + added) == parse(old) + new
    eol = b"\r\n" if b"\r\n" in old else b"\n"
    assert added.endswith(eol)
    assert (b"\n" in added.replace(b"\r\n", b"")) == (eol == b"\n")


def test_csv_lines_quotes_comma_and_quote():
    assert csv_lines(b"id,name\n", [["1", 'a, "b"']]) == b'1,"a, ""b"""\n'


def base_of(**files):
    """A base branch with these files, and no checkout."""
    files = {"table.csv": b"id,name\n1,a\n", "old.txt": b"old", **files}
    paths = {p: blob_sha(data) for p, data in files.items()}
    return RepoBase(FakeRepo(files=files), "sha", paths)


async def problems(plan, base):
    with pytest.raises(IngestError) as e:
        await plan.changes(base)
    return [(i.file, i.message) for i in e.value.issues]


async def test_a_plan_gives_the_changes_and_writes_nothing(tmp_path):
    photo = tmp_path / "photo"
    photo.write_bytes(b"\xff")
    base = base_of()
    plan = Plan()
    plan.append("table.csv", [["2", "b"]])
    plan.append("table.csv", [["3", "c"]])
    plan.create("photos/0002.jpg", photo)
    plan.create("curves/0002.txt", b"curve")
    plan.delete("old.txt")
    plan.note("W2 has no reference yet")
    assert await plan.changes(base) == Changes(
        {
            "table.csv": b"id,name\n1,a\n2,b\n3,c\n",
            "photos/0002.jpg": photo,  # the path, not the bytes
            "curves/0002.txt": b"curve",
        },
        ["old.txt"],
        ["W2 has no reference yet"],
    )
    assert base.repo.files["table.csv"] == b"id,name\n1,a\n"
    assert base.repo.commits == []


async def test_a_plan_names_every_problem():
    plan = Plan()
    plan.create("new.txt", b"1")
    plan.create("new.txt", b"2")
    plan.create("old.txt", b"3")
    plan.append("missing.csv", [["1"]])
    plan.rewrite_rows("table.csv", lambda r: r)
    plan.rewrite_rows("missing2.csv", lambda r: None)
    plan.delete("gone.csv")
    plan.delete("table.csv")
    assert sorted(await problems(plan, base_of())) == [
        ("gone.csv", "does not exist"),
        ("missing.csv", "does not exist"),
        ("missing2.csv", "does not exist"),
        ("new.txt", "is created twice"),
        ("old.txt", "already exists"),
        ("table.csv", "is changed and deleted"),
        ("table.csv", "no row matches the change"),
    ]


async def test_a_file_is_not_deleted_twice():
    plan = Plan()
    plan.delete("old.txt")
    plan.delete("old.txt")
    assert await problems(plan, base_of()) == [("old.txt", "is deleted twice")]


def retire(number):
    """Replace the row with id `number` by a row that holds only the id."""
    return lambda row: [row[0], ""] if row[0] == number else row


async def rewrite(data, change, **kwargs):
    plan = Plan()
    plan.rewrite_rows("t.csv", change, **kwargs)
    return (await plan.changes(base_of(**{"t.csv": data}))).files["t.csv"]


async def test_rewrite_rows_crlf_bom_quoted_and_untouched_bytes():
    old = b'\xef\xbb\xbfid,name\r\n1,"a, ""x"""\r\n2,b\r\n3,"multi\r\nline"\r\n'
    new = await rewrite(old, retire("2"))
    assert new == old.replace(b"2,b\r\n", b"2,\r\n")
    assert parse(new)[3] == ["3", "multi\r\nline"]


async def test_rewrite_rows_replace_quoted_and_delete():
    new = await rewrite(
        b"id,name\n1,a\n2,b\n3,c",
        lambda r: None if r[0] == "1" else [r[0], 'q, "z"'] if r[0] == "3" else r,
    )
    assert new == b'id,name\n2,b\n3,"q, ""z"""'


async def test_rewrite_rows_header_rows_are_never_passed():
    seen = []
    new = await rewrite(
        b"id\nunit\n1\n", lambda r: seen.append(r) or None, header_rows=2
    )
    assert seen == [["1"]]
    assert new == b"id\nunit\n"


async def test_rewrite_rows_sees_appended_rows():
    plan = Plan()
    plan.rewrite_rows("table.csv", retire("2"))
    plan.append("table.csv", [["2", "b"]])
    changes = await plan.changes(base_of())
    assert changes.files["table.csv"] == b"id,name\n1,a\n2,\n"


async def test_rewrite_no_match_allowed():
    assert await rewrite(b"id\n1\n", lambda r: r, expect_match=False) == b"id\n1\n"
