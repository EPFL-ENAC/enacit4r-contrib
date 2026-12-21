import pytest

from enacit4r_contrib.tables import (
    AddedRows,
    DuplicateIds,
    TableError,
    TableMerge,
    added_rows,
    duplicate_id_issues,
    escape_formula,
    merge_rows,
    read_table,
    read_tables,
    table_ids,
)

TABLE = b"id,name,unit\n1,a,kg\n2,b,m\n"


def test_read_table_bom_crlf_and_blank_rows():
    t = read_table(b"\xef\xbb\xbfid,name\r\n1,a\r\n , \r\n\r\n2,b\r\n")
    assert t.header == ["id", "name"]
    assert t.rows == [["1", "a"], ["2", "b"]]
    assert t.newline == "\r\n"
    assert read_table(b"id\n1\n").newline == "\n"


def test_read_table_empty():
    with pytest.raises(TableError, match="empty"):
        read_table(b"")


def test_table_ids():
    assert table_ids(b"id,x\n 1 ,a\n,b\n2,c\n") == {"1", "2"}
    with pytest.raises(TableError, match="code"):
        table_ids(TABLE, "code")


def test_merge_aligns_by_name_and_fills():
    out = merge_rows(TABLE, b"unit,id\n,3\nkg,4\n", fill="NA")
    assert out == b"id,name,unit\n1,a,kg\n2,b,m\n3,NA,NA\n4,NA,kg\n"


def test_fixed_overrides():
    out = merge_rows(TABLE, b"id,unit\n3,m\n", fixed={"unit": "kg"})
    assert out.endswith(b"3,,kg\n")


def test_unknown_column():
    with pytest.raises(TableError, match="colour"):
        merge_rows(TABLE, b"id,colour\n3,red\n")


def test_missing_and_empty_id():
    with pytest.raises(TableError, match="id"):
        merge_rows(TABLE, b"name\nx\n")
    with pytest.raises(TableError, match="empty"):
        merge_rows(TABLE, b"id,name\n ,x\n")


def test_duplicates_in_table_and_batch():
    with pytest.raises(DuplicateIds) as e:
        merge_rows(TABLE, b"id\n2\n3\n3\n1\n")
    assert e.value.ids == ["2", "3", "1"]


def test_replace_is_an_edit():
    out = merge_rows(TABLE, b"id,name\n2,new\n", replace=["2"])
    assert out == b"id,name,unit\n1,a,kg\n2,new,\n"


def test_crlf_table_keeps_crlf():
    out = merge_rows(b"id,name\r\n1,a\r\n", b"id,name\n2,b\n")
    assert out == b"id,name\r\n1,a\r\n2,b\r\n"


def test_escape_formula():
    assert escape_formula("=SUM(A1)") == "'=SUM(A1)"
    assert escape_formula("-5") == "-5"
    assert escape_formula("-x") == "'-x"
    assert escape_formula("abc") == "abc"
    out = merge_rows(TABLE, b"id,name\n3,=SUM(A1)\n")
    assert out.endswith(b"3,'=SUM(A1),\n")
    assert merge_rows(TABLE, b"id,name\n3,=1\n", escape=False).endswith(b"3,=1,\n")


def test_duplicate_id_issues_rows():
    issues = duplicate_id_issues(
        b"id,name\n1,a\n\n2,b\n9,c\n", {"1", "2"}, file="data/t.csv"
    )
    assert [(i.row, i.value, i.column, i.file) for i in issues] == [
        (2, "1", "id", "data/t.csv"),
        (4, "2", "id", "data/t.csv"),
    ]
    assert issues[0].message == "Identifier 1 already exists in the data repository"
    assert issues[0].severity == "error"


# Several header rows: the names of the columns are in the last one.

BOM = b"\xef\xbb\xbf"
HEADER = (
    b"Setup,Setup,Result,Result\r\n"
    b'"a ""quoted"" note",,,\r\n'
    b"[-],[kN],[kN],[kN]\r\n"
    b"N_id,Load,Vbil+ [kN],Vbil+ [kN]\r\n"
)
FOUR = BOM + HEADER + b'1,"10",1.50,2\r\n\r\n2,"a, b",,\r\n'


def test_four_header_rows_keep_the_bom_and_the_bytes_of_the_old_rows():
    rows = HEADER.replace(b"\r\n", b"\n") + b"3,30,7,8\n"
    out = merge_rows(FOUR, rows, id_column="N_id", header_rows=4)
    # The two "Vbil+ [kN]" columns go by position, the old bytes do not change.
    assert out == FOUR + b"3,30,7,8\r\n"
    assert table_ids(out, "N_id", header_rows=4) == {"1", "2", "3"}


def test_a_table_with_no_final_newline_gets_one():
    assert merge_rows(b"id\n1", b"id\n2\n") == b"id\n1\n2\n"
    assert merge_rows(b"id\n1", b"id\n") == b"id\n1"


def test_other_header_rows_refuse_a_name_that_appears_twice():
    other = b"x\nx\nx\nVbil+ [kN],N_id\n7,3\n"
    with pytest.raises(TableError, match=r"appear twice: Vbil\+ \[kN\]"):
        merge_rows(FOUR, other, id_column="N_id", header_rows=4)
    # A name that appears once goes by name.
    other = b"x\nx\nx\nLoad,N_id\n30,3\n"
    out = merge_rows(FOUR, other, id_column="N_id", header_rows=4)
    assert out == FOUR + b"3,30,,\r\n"


def test_replace_keeps_the_bytes_of_the_other_rows():
    rows = HEADER + b"1,11,1,1\r\n"
    out = merge_rows(FOUR, rows, id_column="N_id", header_rows=4, replace=["1"])
    assert out == FOUR.replace(b'1,"10",1.50,2\r\n', b"") + b"1,11,1,1\r\n"


def test_too_few_header_rows_and_an_id_column_that_appears_twice():
    with pytest.raises(TableError, match="4 header rows"):
        read_table(b"id\n1\n", header_rows=4)
    with pytest.raises(TableError, match="'id' twice"):
        table_ids(b"id,id\n1,2\n")


def test_duplicate_id_issues_with_header_rows_give_the_line_of_the_file():
    rows = HEADER + b"9,,,\r\n2,,,\r\n"
    issues = duplicate_id_issues(
        rows, {"2"}, file="t.csv", id_column="N_id", header_rows=4
    )
    assert [(i.row, i.value) for i in issues] == [(6, "2")]


# What a contribution adds to a table.

T = TableMerge("t.csv")


def test_added_rows_by_id():
    head = b"id,name,unit\n2,b,m\n3,c,s\n1,a,kg\n"
    assert added_rows(head, TABLE, T) == AddedRows(
        ["id", "name", "unit"], ["3"], [["3", "c", "s"]], []
    )


def test_added_rows_names_the_base_rows_that_changed_or_left():
    head = b"id,name,unit\n1,new,kg\n3,c,s\n"
    got = added_rows(head, TABLE, T)
    assert got.ids == ["3"] and got.changed == ["1", "2"]


def test_a_second_row_with_an_id_of_the_base_is_an_added_row():
    got = added_rows(TABLE + b"1,again,kg\n", TABLE, T)
    assert got.ids == ["1"] and got.rows == [["1", "again", "kg"]]
    assert got.changed == []


def test_added_rows_with_header_rows():
    t = TableMerge("t.csv", id_column="N_id", header_rows=4)
    got = added_rows(FOUR + b"3,30,7,8\r\n", FOUR, t)
    assert got.ids == ["3"] and got.rows == [["3", "30", "7", "8"]]
    assert got.header == ["N_id", "Load", "Vbil+ [kN]", "Vbil+ [kN]"]


# `.contrib.toml`


def test_read_tables():
    text = b"""
[[tables]]
path = "data/a.csv"
id_column = "N_id"
header_rows = 4

[[tables]]
path = "data/b.csv"
fill = "NA"
fixed = { source = "web" }
"""
    assert read_tables(text) == [
        TableMerge("data/a.csv", "N_id", header_rows=4),
        TableMerge("data/b.csv", fill="NA", fixed={"source": "web"}),
    ]


@pytest.mark.parametrize(
    "text,match",
    [
        ("", r"no \[\[tables\]\]"),
        ("tables = []", r"no \[\[tables\]\]"),
        ("tables = [1]", r"use \[\[tables\]\]"),
        ("[[tables]\n", "not valid TOML"),
        ("[[tables]]\npath = 'a.csv'\nheader_row = 4", "unknown key 'header_row'"),
        ("[[table]]\npath = 'a.csv'", "unknown key 'table'"),
        ("[[tables]]\nid_column = 'id'", "'path' is missing"),
        ("[[tables]]\npath = 1", "'path' must be a text"),
        ("[[tables]]\npath = 'a.csv'\nheader_rows = '4'", "must be a number"),
        ("[[tables]]\npath = 'a.csv'\nheader_rows = true", "must be a number"),
        ("[[tables]]\npath = 'a.csv'\nheader_rows = 0", "1 or more"),
        ("[[tables]]\npath = 'a.csv'\nfixed = { x = 1 }", "table of texts"),
        ("[[tables]]\npath = 'a.csv'\n[[tables]]\npath = 'a.csv'", "'a.csv' twice"),
    ],
)
def test_read_tables_fails_loud(text, match):
    with pytest.raises(TableError, match=match):
        read_tables(text.encode())
