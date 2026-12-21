"""`prepare`: the base branch at one commit, the ids in use, and the final files."""

import pytest

from enacit4r_contrib.bundle import FileBundle
from enacit4r_contrib.ingest import IngestError
from enacit4r_contrib.prepare import (
    Changes,
    FolderBase,
    Taken,
    base_ids,
    merge_tables,
    read_base,
)
from enacit4r_contrib.repo import Blob, blob_sha
from enacit4r_contrib.tables import AddedRows, TableError, TableMerge
from enacit4r_contrib.testing import FakeRepo

TOML = b"""
[[tables]]
path = "a.csv"
fixed = { src = "web" }

[[tables]]
path = "data/b.csv"
id_column = "Nref"
"""
FILES = {
    ".contrib.toml": TOML,
    "a.csv": b"id,src\n1,x\n2,x\n",
    "data/b.csv": b"Nref\n7\n",
    "photo.jpg": b"\xff",
}


def rows(*ids):
    return AddedRows(["id"], list(ids), [[i] for i in ids], [])


async def base_of(files=None):
    repo = FakeRepo(files=files or dict(FILES))
    return await read_base(repo, await repo.head("main"))


async def test_the_base_is_one_commit():
    repo = FakeRepo(files=dict(FILES))
    base = await read_base(repo, await repo.head("main"))
    repo.files = {**FILES, "a.csv": b"id,src\n9,x\n"}  # a merge
    assert await base.read("a.csv") == FILES["a.csv"]
    assert base.paths == {p: blob_sha(data) for p, data in FILES.items()}
    assert [t.path for t in base.tables] == ["a.csv", "data/b.csv"]
    with pytest.raises(FileNotFoundError):
        await base.read("missing.csv")


@pytest.mark.parametrize(
    "toml,match",
    [
        (None, "has no .contrib.toml"),
        (b'[[tables]]\npath = "a.csv"\nid = "x"', "unknown key 'id'"),
        (b'[[tables]]\npath = "gone.csv"', "does not exist: gone.csv"),
    ],
)
async def test_a_bad_list_of_tables_is_an_error(tmp_path, toml, match):
    files = {"a.csv": b"id\n"} | ({".contrib.toml": toml} if toml else {})
    with pytest.raises(TableError, match=match):
        await base_of(files)
    for path, data in files.items():
        (tmp_path / path).write_bytes(data)
    with pytest.raises(TableError, match=match):
        FolderBase(tmp_path)


async def test_the_start_of_an_old_contribution_can_use_the_tables_of_the_head():
    repo = FakeRepo(files={"a.csv": b"id\n"})
    tables = [TableMerge("a.csv"), TableMerge("later.csv")]
    base = await read_base(repo, await repo.head("main"), fallback=tables)
    assert base.tables == tables


def test_taken_ids_are_the_ones_of_the_base_the_open_and_its_own():
    taken = Taken(
        base={"a.csv": frozenset({"1"}), "b.csv": frozenset()},
        open={4: {"a.csv": rows("2", "3")}, 5: {"b.csv": rows("8")}},
        own={"a.csv": rows("5")},
    )
    assert taken.ids("a.csv") == {"1", "2", "3", "5"}
    assert taken.ids("b.csv") == {"8"}
    # An empty set would give the number 1 again.
    with pytest.raises(KeyError):
        taken.ids("A.csv")


async def merge(bundle, open=None):
    base = await base_of()
    return await merge_tables(bundle, base, Taken(await base_ids(base), open or {}))


async def test_merge_tables_adds_the_rows_and_keeps_the_other_files(tmp_path):
    bundle = FileBundle(tmp_path)
    bundle.add("a.csv", b"id\n3\n")
    bundle.add("fig/new.jpg", b"\xff")
    assert await merge(bundle) == Changes(
        {
            "a.csv": b"id,src\n1,x\n2,x\n3,web\n",
            "fig/new.jpg": bundle.path("fig/new.jpg"),
        }
    )


async def issues_of(bundle, open=None):
    with pytest.raises(IngestError) as e:
        await merge(bundle, open)
    return [(i.file, i.row, i.message) for i in e.value.issues]


async def test_merge_tables_gives_the_line_of_each_duplicate_in_each_table():
    bundle = {"a.csv": b"id\n2\n4\n5\n", "data/b.csv": b"Nref\n7\n"}
    assert await issues_of(bundle, {3: {"a.csv": rows("5")}}) == [
        ("a.csv", 2, "Identifier 2 already exists in the data repository"),
        ("a.csv", 4, "Identifier 5 is in a contribution that waits for review"),
        ("data/b.csv", 2, "Identifier 7 already exists in the data repository"),
    ]
    assert await issues_of({"a.csv": b"id\n4\n4\n"}) == [
        ("a.csv", None, "Identifier 4 appears twice")
    ]


@pytest.mark.parametrize(
    "data,message",
    [
        (b"id,colour\n4,red\n", "Columns not in the table: colour"),
        (b"", "The table is empty"),
        (b"name\nx\n", "The table has no column 'id'"),
        (b"id\n\xff\n", "'utf-8' codec can't decode"),
    ],
)
async def test_merge_tables_refuses_a_table_that_does_not_fit(data, message):
    ((file, _, got),) = await issues_of({"a.csv": data})
    assert file == "a.csv" and got.startswith(message)


async def test_merge_tables_needs_a_table():
    ((_, _, message),) = await issues_of({"readme.md": b"hi"})
    assert message.endswith("a.csv, data/b.csv")


async def test_folder_base_reads_a_checkout_and_writes_the_changes(tmp_path):
    for path, data in FILES.items():
        (tmp_path / path).parent.mkdir(exist_ok=True)
        (tmp_path / path).write_bytes(data)
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_bytes(b"ref")
    base = FolderBase(tmp_path)
    assert base.sha == ""
    assert dict(base.paths) == {p: blob_sha(data) for p, data in FILES.items()}
    assert await base.read("a.csv") == FILES["a.csv"]
    with pytest.raises(FileNotFoundError):
        await base.read("missing.csv")

    taken = Taken(await base_ids(base), {})
    base.write(await merge_tables({"a.csv": b"id\n3\n"}, base, taken))
    assert await base.read("a.csv") == b"id,src\n1,x\n2,x\n3,web\n"

    local = tmp_path / "upload"
    local.write_bytes(b"local")
    files = {"new/x.bin": local, "new/copy.jpg": Blob(blob_sha(b"\xff"))}
    base.write(Changes(files, ["data/b.csv"]))
    assert (tmp_path / "new/x.bin").read_bytes() == b"local"
    assert (tmp_path / "new/copy.jpg").read_bytes() == b"\xff"
    assert "data/b.csv" not in base.paths
