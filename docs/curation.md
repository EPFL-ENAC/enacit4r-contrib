# Read open contributions

A curator reviews the open contributions before a merge. This page tells
you how to read them for a review page, with functions or with ready
routes. Each contribution is an open pull request that `PullRequestSink`
made.

## Get the list

Call `open_contributions` with a `GitHubRepo`. The function reads the
open pull requests, newest first. It keeps each pull request with a head
branch that starts with `branch_prefix`. Then it reads the commits of
each pull request and parses the trailers.

```python
from enacit4r_contrib import open_contributions
from enacit4r_contrib.github import GitHubRepo

repo = GitHubRepo("owner/name", token=token)
for c in await open_contributions(repo, base="dev"):
    print(c.pull.number, c.pull.title, c.submitter_name, c.submitter_email)
```

Each item is a `Contribution`. It has these fields.

| Field             | Value                                                   |
| ----------------- | ------------------------------------------------------- |
| `pull`            | A `PullInfo` with the number, URL, title, body and dates |
| `trailers`        | The trailers of the first commit with `Submitted-by`    |
| `submitter_name`  | The name in the first `Submitted-by` value              |
| `submitter_email` | The email in the first `Submitted-by` value             |
| `submitter_id`    | The first `Submitter-id` value of the same commit, or `""` |

If no commit has a `Submitted-by` trailer, `trailers` is empty. Then the
name and the email are empty strings. A later commit cannot change the
submitter: only the first commit with a `Submitted-by` counts.

The function leaves out a pull request from a fork (`PullInfo.fork`). In
a fork, each person can write the trailers that they want.

Set `branch_prefix=""` to get all open pull requests. Set `limit` to read
more or fewer pull requests. The default is 100.

## Read one contribution

`read_contribution` reads one contribution from its pull request. It
needs no checkout.

```python
from enacit4r_contrib import is_owner, read_contribution

detail = await read_contribution(repo, 42, base="main")
for path, rows in detail.tables.items():
    print(path, rows.ids, rows.changed)
for f in detail.files:
    print(f.path, f.status)
mine = is_owner(detail.contribution, person)
```

The function compares the head of the branch with the commit that the
contribution started from (the merge base). After a refresh, this
commit is the new head of the base branch, so the result stays
correct. A `ContributionDetail` has these fields:

| Field          | Value                                                     |
| -------------- | --------------------------------------------------------- |
| `contribution` | The `Contribution`, with the pull request and the submitter |
| `tables`       | For each table that the branch changes, an `AddedRows`: `header`, `ids`, `rows`, and `changed` |
| `files`        | The other files that the branch adds (`added`) or changes (`modified`), as `PullFile` items |

`AddedRows.rows` are the rows of the branch with an id that the start
commit does not have. A contribution adds rows, but a person with write
access can change other rows on the branch. `AddedRows.changed` lists
the ids of these base rows. Show them as a warning.

The tables come from the `.contrib.toml` of the start commit. A
contribution that is older than this file uses the file of the head of
the base branch.

`read_contribution` raises `NotAContribution` if the pull request is
closed, comes from a fork, goes into another base branch, or has a
branch that does not start with `branch_prefix`.
`get_contribution(repo, number, base=...)` does the same checks, and
gives only the `Contribution`.

`is_owner(contribution, person)` tells you if the `Person` owns the
contribution:

- If the contribution has a `Submitter-id`, only a person with this id
  owns it. An id that does not match never falls back to the address.
- A contribution that is older than 0.10.0 has no id. Then the owner is
  a person with the address of `Submitted-by` in `email` or
  `other_emails`, in any case.

## The routes of a review page

`curation_router` gives the routes that a review page needs. It takes
the same `identity` as `contribution_router` (read
[HTTP API](http-api.md#who-submits)).

```python
from enacit4r_contrib.curation import curation_router

app.include_router(curation_router(repo, base="main", identity=identity, lfs=lfs))
```

| Route                                      | Who              | What it gives                                  |
| ------------------------------------------ | ---------------- | ---------------------------------------------- |
| `GET /contributions`                       | A curator        | The open contributions, newest first           |
| `GET /contributions/{number}`              | The owner, a curator | One contribution: its rows, files, `head_sha` and `mine` |
| `GET /contributions/{number}/files/{path}` | The owner, a curator | One file that the contribution adds         |
| `POST /contributions/{number}/refresh`     | A curator        | Refresh the contribution, and give the result  |

A visitor gets 401, and a person without the right gets 403. A number
that is not an open contribution gives 404, for example a closed pull
request or a withdrawal. If the git host fails, the answer is 502.

The list stays in memory for `list_seconds` (60 by default).
`?fresh=true` reads it again. Each item has `number`, `url`, `title`,
`head_sha`, `created_at`, `updated_at` and `submitter` (`name`, `email`,
`id`).

`GET /contributions/{number}` gives the same fields, and these ones:

| Field    | Value                                                            |
| -------- | ---------------------------------------------------------------- |
| `mine`   | True when the person owns the contribution                       |
| `tables` | For each table, `header`, `ids`, `rows` and `changed`            |
| `files`  | Each other file, with `path`, `status` and `sha`                 |
| `issues` | One warning for each id of `changed`                             |

Send `head_sha` back with the edit (read
[HTTP API](http-api.md#edit-a-contribution)). The detail of one head
stays in memory for 10 minutes. A new commit has a new head, so the
next read is fresh.

The file route gives only a path of `files`. Any other path gives 404.
If git holds an LFS pointer and the router has an `lfs` store, the
route reads the object from the LFS server and streams it. Without
`lfs`, the route gives the pointer.

The file comes from a stranger, and the browser opens it on the domain
of your app. Thus the route always sends
`X-Content-Type-Options: nosniff` and `Content-Security-Policy: sandbox`.
Only JPEG, PNG and WebP files open in the page. Each other file is a
download (`Content-Disposition: attachment`).

> Note: The two caches are in the memory of the process. Each replica
> has its own caches.

## Refresh one contribution

After a merge, the other contributions on the same table are in
conflict. `POST /contributions/{number}/refresh` repairs one of them at
once, with a merge commit. Read [Refresh](refresh.md) for the rules.
Call the route when a curator opens a contribution, and add a button
for a merge that comes in between.

Only a curator can call it. The owner does not need it, because an edit
works with a conflict too. The route waits for the refresh, which takes
some seconds. It answers 200 for each result, also for a conflict,
because the page must show the issues:

```json
{ "number": 42, "outcome": "refreshed", "head_sha": "9f2c...", "issues": [] }
```

| `outcome`   | What the page does                                     |
| ----------- | ------------------------------------------------------ |
| `current`   | Nothing. The contribution is up to date               |
| `refreshed` | Read the contribution again: it has a new `head_sha`  |
| `conflict`  | Show `issues`: the files and the ids in conflict      |
| `moved`     | Someone edits the branch now. Try again later         |

A withdrawal is not a contribution, so the route gives 404 for it. Use
the workflow for a withdrawal. After `refreshed`, the route clears the
list in memory, because the list has the old `head_sha`.

## Read more about one pull request

`GitHubRepo` gives more read methods.

- `get_pull(number)` gives one `PullInfo`.
- `pull_commits(number)` gives the commits as `CommitInfo` items.
- `pull_comments(number)` gives the comments as `CommentInfo` items.
- `list_dir(path, ref=None)` gives the file names in a folder.

`FakeRepo` has the same methods. Use it to test your curation page
without GitHub. Put comments in `FakeRepo.comments`.

## Next step

To test your page with `FakeRepo`, read [Testing](testing.md).
