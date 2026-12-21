# Prepare the files

The sink writes the final files of a contribution in the pull request:
the new rows at the end of the tables, and each other file at its real
path. Nothing is stored outside of git, and no action runs after the
merge. Your project gives one function, `prepare`, that makes these
files. This page tells you how to write it.

## When the default is enough

The default `prepare` is `merge_tables`. It reads the list of the tables
in `.contrib.toml` (read [Merge rows into a table](tables.md)):

- If a file of the upload is at the path of a table, its rows go at the
  end of the table of the base branch.
- Each other file goes in the repository at its own path.
- The upload must hold one table at least.

If the contributor gives the ids and the files keep their names, you do
not need your own `prepare`.

## Write your own prepare

```python
from enacit4r_contrib.pipeline import Bundle
from enacit4r_contrib.prepare import Base, Changes, Taken


async def prepare(bundle: Bundle, base: Base, taken: Taken) -> Changes: ...


sink = PullRequestSink(repo, base="main", prepare=prepare)
```

The sink calls `prepare` after the validator, and before it writes
anything.

| Argument | What it is |
| -------- | ---------- |
| `bundle` | The upload. The files stay on the disk. `source(bundle, path)` gives a value for `Changes` and not the bytes |
| `base`   | The base branch at one commit: `base.sha`, `base.paths` (each path with its blob sha), `base.tables` (the list of the tables) and `await base.read(path)`. There is no checkout |
| `taken`  | The ids in use: `taken.base` (the base tables), `taken.open` (each open contribution, by pull request number) and `taken.own` (on an [edit](sinks.md#edit-an-open-contribution), the rows that this contribution already has, else empty). `taken.ids(path)` gives all of them |

`prepare` gives back a `Changes`:

- `files`: a path in the repository, and its content. A content is
  `bytes` for a table, or the `Path` of a local file for a photo. The
  repository class reads one file at a time, so the photos are never in
  memory together.
- `deletions`: the paths to remove. It must be empty for a
  contribution.
- `notes`: lines for the body of the pull request, for example "The
  Reference X has no citation yet".

If the data is not correct, raise `IngestError` with one `Issue` for
each problem. The sink then raises `Refused`, and the router answers
422 with the issues. Any other error gives 502.

`prepare` runs in the event loop. If it needs a lot of CPU, use
`asyncio.to_thread`. It can write temporary files in the folder of the
bundle, for example the web versions of a photo.

## What the sink checks after prepare

The sink refuses the contribution with `Refused`, and writes nothing,
when:

- An id of a new row is in the base table or in an open contribution,
  is empty, or appears twice.
- The header rows of a table are not the ones of the base branch, for
  example a column that is not in the table.
- A file that is not a table already exists on the base branch.
- A file has the path of a folder, or a folder has the path of a file.
- A path is protected. Read
  [The paths that the sink never writes](sinks.md#the-paths-that-the-sink-never-writes).

If `prepare` changes or removes a row of the base table, or gives a
deletion, this is a bug of the project. The sink raises an error, and
the router answers 502.

## Ids that are a counter

For some data, the contributor does not give the id: the project gives
the next number. Use `next_number` on all the ids in use:

```python
from enacit4r_contrib.bundle import source
from enacit4r_contrib.ingest import Plan, next_number

TABLE = "data/ModernMasonryDatabase_EIA_Database.csv"


async def prepare(bundle, base, taken):
    number = next_number(taken.ids(TABLE))
    rows = read_rows(bundle)  # the rows of the upload, without their N_id
    plan = Plan()
    plan.append(TABLE, [[str(number + i), *row] for i, row in enumerate(rows)])
    plan.create(
        f"data/07_fig_setup/fig_setup_{number:04}.jpg", source(bundle, "W1.jpg")
    )
    return await plan.changes(base)
```

- The number is above each number of the base table and of each open
  contribution. A closed contribution can leave a hole.
- `taken.ids(path)` raises `KeyError` when `path` is not a table of
  `.contrib.toml`. Thus a wrong path does not give the number 1 again.
- The sink holds one lock from the read of `taken` to the new pull
  request. Two uploads in the same process never get the same number.
- The lock covers one process. Run one replica of the backend. Two
  replicas can give the same number to two pull requests.
- The sink also counts the pull requests that it opened in the last 60
  seconds, because the list of the git host can be late.

## Plan, without a checkout

`Plan` collects the changes on the files of the data repository. It
reads the files from `base` and writes nothing. `changes(base)` checks
all of them first. It raises `IngestError` with each problem, or it
gives the `Changes`.

```python
plan = Plan()
plan.create("data/07_fig_setup/fig_setup_0251.jpg", source(bundle, "W1.jpg"))
plan.append("data/ModernMasonryDatabase_EIA_Database.csv", rows)
plan.note("W1 has no reference yet")
return await plan.changes(base)
```

| Method | What it does | The check |
| ------ | ------------ | --------- |
| `append(path, rows)` | Adds the rows at the end of a CSV. The old rows keep their bytes, the BOM and the line endings | The file exists |
| `rewrite_rows(path, change, header_rows=1, expect_match=True)` | Calls `change` on each data row. It gives the row, a new row, or None to remove it | The file exists. With `expect_match`, one row at least changes |
| `create(path, content)` | Adds a new file. Give `source(bundle, path)` for a file of the upload | The file does not exist, and it is not created twice |
| `delete(path)` | Removes a file | The file exists, and no other method changes it |
| `note(line)` | Adds a line to the body of the pull request | |

The rows of `append` go first, so a rewrite sees them.
`format_issue(issue)` gives one line for an issue, for your logs.
`csv_lines(old, rows)` gives the bytes that `append` adds after `old`.

## A withdrawal

A withdrawal opens a pull request too. `PullRequestSink.propose` takes
a function that gives the `Changes`:

```python
async def make(base: Base, taken: Taken) -> Changes:
    plan = Plan()
    plan.rewrite_rows(TABLE, lambda row: [row[0]] if row[0] == "251" else row)
    plan.delete("data/07_fig_setup/fig_setup_0251.jpg")
    return await plan.changes(base)


await sink.propose("withdraw/251", make, title="Withdraw N_id 251", body=reason)
```

- Keep a row with only the id, so that the number stays taken.
- `propose` can change rows of the base and delete files. `submit`
  cannot. The protected paths are the same for the two.
- Use a branch that starts with `withdraw/`. A branch with the prefix
  of the contributions (`contrib/`) raises `ValueError`.
- A withdrawal is not in the review queue and does not count in
  `max_open`.
- If the branch exists, `propose` raises `Refused`: the same withdrawal
  is open, or nobody deleted its branch after the merge.
- The body goes in the pull request as a quote (`> `), so a text from a
  form never starts a line.

Run it from a command of your project, with the token of the GitHub
App.

## Test a prepare

`FolderBase(folder)` is a `Base` on a checkout, for your tests or to try
on a laptop. The folder needs a `.contrib.toml` too. `base_ids(base)`
gives the ids of each table, the first argument of `Taken`.
`FolderBase.write(changes)` writes the files and removes the deletions.

```python
from enacit4r_contrib.prepare import FolderBase, Taken, base_ids


async def test_the_numbers_follow_the_table(tmp_path):
    copy_the_data_repository(tmp_path)
    base = FolderBase(tmp_path)
    taken = Taken(await base_ids(base), open={})
    changes = await prepare({"database.csv": UPLOAD}, base, taken)
    base.write(changes)
    assert "fig_setup_0252.jpg" in changes.files
```

To test with the real sink and the real router, use `FakeRepo`. Read
[Testing](testing.md).

## The options of the commands

The commands of the library (in later releases) read their options
with `enacit4r_contrib.command`. A command of your project can use it
too:

| Function | What it gives |
| -------- | ------------- |
| `parser(prog, *, number_required=False)` | An `ArgumentParser` with `--host`, `--repo`, `--base` and `--number`. An empty `--number` is None, unless `number_required` |
| `load_host("module:Class")` | The class of the git host, for example `enacit4r_contrib.github:GitHubRepo` |
| `open_repo(args)` | The repository: `Class(args.repo, token=...)`, with the token of the environment variable `CONTRIB_TOKEN` |

A bad `--host`, a bad `--repo` or a missing `CONTRIB_TOKEN` stops the
command with one line and the exit code 1.

## Next step

Read [Merge rows into a table](tables.md) to write the
`.contrib.toml` of your data repository.
