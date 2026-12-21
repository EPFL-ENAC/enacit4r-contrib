# Sinks

A sink stores a valid contribution so that a person can review it. The
library gives two sinks. `PullRequestSink` opens a pull request on the
data repository. `DraftSink` saves a draft in storage. This page tells
you what `PullRequestSink` writes.

## What PullRequestSink writes

For each contribution, `PullRequestSink` makes one branch, one commit,
and one pull request. The commit has the final files: your `prepare`
function makes them (read [Prepare the files](prepare.md)). By default,
the new rows go at the end of the tables of `.contrib.toml`, and each
other file goes at its own path.

| Item               | Value                                                       |
| ------------------ | ----------------------------------------------------------- |
| ID                 | `<date>-<name slug>-<6 hex characters>`                     |
| Branch             | `contrib/<id>`, made from the commit of the base branch that `prepare` saw |
| Files              | What `prepare` gives, at their real paths                   |
| Commit message     | `Data contribution from <name>`, with the trailers          |
| Pull request title | `Data contribution: <name> (<institution>)`                 |
| Pull request body  | The contributor, the files of the upload, the warnings and the notes of `prepare` |

An example ID is `2026-11-19-ada-lovelace-3f9a1c`. The sink returns a
`PullReceipt` with the ID, the URL, the `number` of the pull request and
its `head_sha`.

```python
from enacit4r_contrib.github import GitHubRepo
from enacit4r_contrib.prepare import merge_tables
from enacit4r_contrib.sinks import PullRequestSink

repo = GitHubRepo(
    "EPFL-ENAC/my-data",
    app_id=app_id,
    private_key=private_key,
    installation_id=installation_id,
)
sink = PullRequestSink(
    repo,
    base="main",
    prepare=merge_tables,
    protected=["tools/*", "Makefile"],
    branch_prefix="contrib/",
    reviewers=["curator-login"],
    title="Data contribution",
)
```

Each argument after `base` has the default value that this example
shows, except `protected` and `reviewers`. `GitHubRepo` is the only
name of a git host here: the sink asks the host only through the
`Repo` protocol. The pull request body changes each `@` at the start of
a word, so that the host does not notify other users. A text from the
contributor never starts a line of the body.

## The paths that the sink never writes

A file of a stranger goes at its real path, on a branch of the data
repository itself and not of a fork. The workflows of this pull request
can read the secrets of the repository. If a stranger can write a
workflow, or a script that a workflow runs, they can take these
secrets. Thus the sink refuses a path in two cases:

1. A part of the path starts with a dot. This covers `.github/`,
   `.gitattributes`, `.gitmodules`, `.lfsconfig`, `.gitlab-ci.yml` and
   `.contrib.toml`, in each folder. It is always on.
2. The path matches `protected`, the patterns of your project. They work
   like the ones of `allow`, but upper and lower case are the same.

The sink looks at what `prepare` gives, in `files` and in `deletions`.
Thus the rule also holds when `prepare` makes a path from the name of an
upload. The sink raises `Refused` with one issue for each path, and
writes nothing. The router answers 422.

The sink also refuses a file that already exists, so nobody can replace
a script. But a new file can be enough: `make` reads `makefile` before
`Makefile`, and `pytest` loads each `conftest.py`. Thus `protected`
must name each folder with code, and the files of this kind at the root.

Three rules for your project:

- Never give the permission "Workflows" to the GitHub App.
- Keep `allow` narrow. `*.csv` matches a CSV in each folder,
  `data/*.csv` only the ones in `data/` and below. With the default
  `prepare`, it is the list of the paths that a stranger can write.
- A job that runs on `pull_request` gets `permissions: contents: read`,
  and no secret that it does not need. Never use `pull_request_target`.

## Reviewers and failures

After it opens the pull request, the sink asks the `reviewers` to
review it. `reviewers` is a list of logins, or an async function that
gives them. If this request fails, the sink writes a log entry and the
contribution continues. Make sure that each reviewer has access to the
data repository.

If the commit or the pull request fails, the sink deletes the branch.
Then it raises the error again, and the router answers 502. Thus a
failure does not leave a branch without a pull request.

`open_count()` counts the open pull requests with a branch that starts
with `branch_prefix`, into each base branch. It leaves out the pull
requests from a fork. `open_count(person_id)` counts only the ones with
this `Submitter-id`. The pipeline compares these numbers with
`max_open` and `max_open_per_person`.

Run one replica of the backend. The lock that keeps two uploads from
the same id, and the list of the last pull requests, live in the memory
of the process.

## Who submits

With an `identity` (read [HTTP API](http-api.md#who-submits)), the
pipeline gives the `Person` to the sink. The sink writes its id in a
trailer, next to `Submitted-by`:

```text
Submitted-by: Ada Lovelace <ada@epfl.ch>
Submitter-id: 4f1c2d9e-...
```

Without `identity`, there is no id and no trailer.

## Add trailers to the commit message

`enacit4r_contrib.trailers.build_commit_message` writes the standard
trailers. With `person`, it writes the `Submitter-id` too. To add your
own trailers, give them in `extra`. The function writes them after the
standard trailers.

```python
from enacit4r_contrib.trailers import build_commit_message

message = build_commit_message(
    "Data contribution", contributor, person=person, extra=[("Dataset", "walls")]
)
```

`format_trailers(title, pairs)` writes a title, a blank line and one
`Key: value` line for each pair. It makes each value one line. It
removes each pair that has an empty value. `address(name, email)` gives
`Name <email>`, and `split_address` gives the name and the email back.

## Send photos to Git LFS

A Git LFS file is a large file that a separate server stores. The
commit holds only a small pointer file. Give the sink an `LfsStore`,
and it uploads each file that matches a pattern before the commit:

```python
from enacit4r_contrib.lfs import LfsStore, client_credentials, patterns

lfs = LfsStore(
    "https://enac-it-git-lfs.epfl.ch/api/EPFL-ENAC/my-data",
    client_credentials(TOKEN_URL, CLIENT_ID, CLIENT_SECRET),
    patterns(gitattributes_text),
)
sink = PullRequestSink(repo, base="main", lfs=lfs)
```

- Copy the URL from the `[lfs] url` of the data repository's
  `.lfsconfig`. For GitHub LFS, use
  `https://github.com/<owner>/<repo>.git/info/lfs`. Nobody has tested
  GitHub LFS with a GitHub App token yet.
- `patterns(text)` gives the patterns of the `filter=lfs` lines of a
  `.gitattributes` text. If a pattern is missing, the file goes into git
  as a normal blob.
- The store calls its credentials for each batch request (at most 20
  objects), so a token that expires after a few minutes is correct.
- `store(files)` takes the content of each file, or a `Path` to a local
  file. It reads a local file in chunks to hash it and to upload it, so
  the file never sits in memory. The sink gives it only the files that
  match a pattern, as `prepare` gives them.
- A table cannot match a pattern: the sink raises `TableError`.
- `client_credentials(token_url, client_id, client_secret)` gets a new
  token with the OAuth 2 client credentials grant (for example a Keycloak
  service account) and answers the user `git` with the token as the
  password. Any other async function that answers `(user, password)`
  works too.

## Write a different sink

A `Sink` is a class with two async methods. You do not need to
inherit from a base class.

- `submit(bundle, contributor, report, *, person=None)` stores the
  contribution and returns a `Receipt(id, url)`. It can raise `Refused`
  with issues: the router then answers 422.
- `open_count(person_id=None)` returns the number of contributions that
  wait for a review. With `person_id`, only the ones of this person.

The pipeline gives `person` and `person_id` only when the project has an
`identity`. Thus a sink of a project without `identity` can leave them
out.

For the draft-in-storage pattern, use `DraftSink`. It saves each
contribution as a draft in a folder, in S3, or in a database. A draft
has no owner, so `DraftSink.open_count(person_id)` gives 0. Read
[Drafts in storage](drafts.md).

## Next step

Read [Prepare the files](prepare.md) to write the `prepare` of your
project, and [Testing](testing.md) to test your sink and your routes
without GitHub.
