# Merge rows into a table

Some data repositories keep one main CSV table for each data type. The
sink adds the new rows of a contribution to the main table in the pull
request. Reviewers then see a row diff of the real table.

## List the tables in `.contrib.toml`

Put one file, `.contrib.toml`, at the root of the data repository. It is
the only list of the tables: the backend and the commands of the library
read it from the repository, so no code and no workflow has its own
list.

```toml
[[tables]]
path = "data/ModernMasonryDatabase_EIA_Database.csv"
id_column = "N_id"
header_rows = 4

[[tables]]
path = "data/01_references/ModernMasonryDatabase_EIA_References.csv"
id_column = "Nref"
fill = "NA"
fixed = { source = "web" }
```

| Key           | Default | Meaning                                                   |
| ------------- | ------- | --------------------------------------------------------- |
| `path`        |         | The path of the table in the repository. Required         |
| `id_column`   | `"id"`  | The column with the id of each row                        |
| `fill`        | `""`    | The value of a missing or blank cell in a new row         |
| `fixed`       | `{}`    | Columns with the same value in each new row               |
| `header_rows` | 1       | The number of header rows. The names are in the last one  |

The keys are the fields of `TableMerge`.

- The sink reads the file at the commit that it works on. Thus one
  commit can add a header row and change `header_rows`, and the backend
  needs no restart.
- The name starts with a dot, so a contribution can never change it.
- A project with several base branches has the file on each one.
- Merge `.contrib.toml` in the data repository before the new backend
  starts.

The library fails loud. These give a `TableError` that names the
problem: no file, TOML that is not valid, an unknown key, a value of
the wrong type, the same path twice, and a table that is not on the
base branch. The router then answers 502 and logs the error.
`read_tables(data)` reads the content of the file, if you want to check
it in the CI of the data repository.

A table cannot be in Git LFS, because the sink must read it.

## How the merge works

The sink calls `merge_rows` on the table of the base branch and on the
file of the upload:

- The old rows keep their bytes: the BOM, the quotes and the line
  endings stay. The merge only adds lines, so the diff of the pull
  request shows only the new rows.
- When the two files have the same header rows, the cells go by
  position. A column name can then appear twice.
- When the header rows are not the same, the cells go by name. A name
  that is not in the table, or that appears twice, is refused.
- A missing or blank cell gets the `fill` value.
- A column in `fixed` gets the fixed value for each new row.
- A cell that starts like a formula, such as `=SUM(A1)`, gets a leading
  `'`.

The merge stops with a `TableError` when the id column is missing or
empty. It stops with `DuplicateIds` when an id is already in the table
or appears twice in the new rows. The default `prepare` turns these
errors into issues with the line of each row, so the router answers 422.
Read [Prepare the files](prepare.md).

`read_table`, `merge_rows`, `table_ids` and `duplicate_id_issues` take
`header_rows` too, 1 by default.

## Find duplicate ids before submit

Call `table_ids` on the current table to get the known ids. Then call
`duplicate_id_issues` in your validator. Each duplicate becomes an error
`Issue` with its line number, so the contributor sees the problem before
the submit step.

The sink checks the ids again before it writes. An id that is in the
table, or in a contribution that waits for review, is refused.

## Read the rows that a version adds

`added_rows(head, base, table)` compares two versions of a table by id.
It gives an `AddedRows`:

- `header`: the names of the columns.
- `ids` and `rows`: the rows of `head` that `base` does not have. A
  second row with an id of `base` is an added row too.
- `changed`: the ids of the rows of `base` that `head` changes or
  removes.

`rows` is a list of cells and not a dict, because a column name can
appear twice.

## Next step

Read [Prepare the files](prepare.md) when the contributor does not give
the ids, or when your files change their names.
