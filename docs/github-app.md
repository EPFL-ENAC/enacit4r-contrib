# GitHub App

`PullRequestSink` needs credentials to push a branch and open a pull
request. On GitHub, `GitHubRepo` gives them. This page tells you why to use a GitHub App, and how to
create one. At the end, you have the three settings that `GitHubRepo`
needs.

## Why an App and not a personal token

`GitHubRepo` also accepts a `token`. Do not use a personal token in
production, for these reasons:

- A personal token acts for one person. If that person leaves, the
  contributions stop.
- A personal token can access each repository of that person. An App
  can access only the repositories where you install it.
- An App uses tokens that expire after one hour. The library makes
  them from the private key.
- The pull request shows the App as the author. Thus the reviewers see
  that the pull request comes from the contribution form.

## Create the App

Do these steps as an owner of the EPFL-ENAC organization, or ask an
owner.

1. Open the settings of the organization. Go to Developer settings,
   then GitHub Apps, then New GitHub App.
2. In GitHub App name, write a unique name of 34 characters or less,
   for example `my-dataset-contributions`. The name shows as the
   author of each pull request.
3. In Homepage URL, write the URL of your site.
4. Keep Callback URL empty.
5. Under Webhook, clear Active.
6. Under Repository permissions, set these values:
    - Contents: Read and write.
    - Pull requests: Read and write.
    - Metadata: Read-only.
7. Keep No access for each other permission. Never give the permission
   Workflows: a contribution could then change a workflow that reads
   the secrets of the data repository. Read
   [The paths that the sink never writes](sinks.md#the-paths-that-the-sink-never-writes).
8. Under "Where can this GitHub App be installed?", select "Only on
   this account".
9. Click Create GitHub App.

## Get the three settings

1. On the page of the App, copy the App ID. This is the first setting.
2. Under Private keys, click Generate a private key. The browser
   downloads a `.pem` file. The content of this file is the second
   setting.
3. Click Install App, then Install for the organization.
4. Select Only select repositories, and select the data repository.
   Click Install.
5. Look at the URL of the page that opens. It ends with
   `/installations/<number>`. The number is the installation ID, the
   third setting.

> CAUTION: Do not commit the `.pem` file to a repository. Anyone with
> the key can write to the data repository. Put the key in the secret
> store of your deployment.

Give the three settings to `GitHubRepo`:

```python
import os

from enacit4r_contrib.github import GitHubRepo

repo = GitHubRepo(
    "EPFL-ENAC/my-dataset",
    app_id=os.environ["GITHUB_APP_ID"],
    private_key=os.environ["GITHUB_APP_PRIVATE_KEY"],
    installation_id=int(os.environ["GITHUB_APP_INSTALLATION_ID"]),
)
```

An environment variable often holds the key on one line, with `\n`
in place of each line break. `GitHubRepo` changes each `\n` back to a
line break. If you give only one or two of the three settings,
`GitHubRepo` raises `ValueError`.

## Use your own client

Your application can already have a githubkit client. Give it to
`GitHubRepo` with the `github` argument. Then `GitHubRepo` uses this
client for each call. The client keeps its connection pool, its
timeout and its cache settings. Do not give `token` or the App
settings with `github`. If you give both, `GitHubRepo` raises
`ValueError`.

```python
from githubkit import GitHub

gh = GitHub(auth, timeout=60)
repo = GitHubRepo("EPFL-ENAC/my-dataset", github=gh)
```

## Make a commit without a branch

`commit_tree` makes one commit on top of a commit that you name. It
does not move a branch. It returns the sha of the new commit. A content
is `bytes`, the `Path` of a local file, or a `Blob` (a sha that the
repository already has, so nothing is sent again). It reads a local file
just before it sends it, and sends each tree request as soon as it is
full. Thus the memory holds one file and one request.

```python
sha = await repo.commit_tree(
    parent_sha,
    {"data/a.csv": b"id\n1\n"},
    "Add a.csv",
    deletions=["data/old.csv"],
    author=("Ada Lovelace", "ada@example.org"),
    known={"data/a.csv": "<blob sha at parent>"},
)
```

- `known` maps a path to its blob sha at the parent. If a file has the
  same blob sha, `commit_tree` does not send it. The function
  `enacit4r_contrib.github.blob_sha` gives the blob sha of some bytes.
  It gives the same value as `git hash-object`.
- `deletions` lists the paths to remove.
- `author` sets the author of the commit. Without `author`, the App is
  the author.
- If there is nothing to change, `commit_tree` makes no commit and
  returns `parent`.

## Who is the author

A contributor does not have a verified GitHub account. Thus the App is
the author of the commit and of the pull request. The library writes
the contributor in the trailers of the commit message:

```text
Data contribution from Ada Lovelace

Submitted-by: Ada Lovelace <ada@example.org>
Submitter-id: 4f1c2d9e-...
Institution: EPFL
ORCID: 0000-0002-1825-0097
```

The `Submitter-id` is there only when the project has an `identity`.

The git history keeps this record after the merge. The function
`enacit4r_contrib.trailers.parse_trailers` reads these lines back.

## Workflows on the pull request

If a workflow opens a pull request with the default `GITHUB_TOKEN`,
GitHub does not start other workflows on it. A pull request that an
App opens starts the workflows of the data repository. Thus your CI
can check each contribution before the review.

## Read the base branch

The sink reads the base branch with no checkout:

- `head(branch)` gives the sha of the last commit of a branch.
- `tree(ref)` gives each file path at a branch or a commit, with its
  blob sha, in one request. GitHub cuts this list over 100,000 files or
  7 MB. Then `tree` raises `RuntimeError`.
- `get_blob(sha)` gives the bytes of a blob.
- `merge_base(base, head)` gives the last commit that the two have in
  common.
- `create_branch_commit(branch, base, files, message, deletions=(),
  start=None)` makes the branch with one commit on top of `start`, or of
  the head of `base`. If the branch exists, it raises `BranchExists`.
- Each `PullInfo` has `fork`: the branch of the pull request is in
  another repository.

## Edit an open contribution

A contributor can change a contribution while its pull request is
open. `GitHubRepo.commit_on_branch` adds one commit to the branch of
the pull request.

```python
from enacit4r_contrib.repo import BranchMoved

files = await repo.pull_files(number)
try:
    sha = await repo.commit_on_branch(
        branch,
        head,
        {"data/data.csv": data},
        message,
        known={f.path: f.sha for f in files if f.sha},
    )
except BranchMoved:
    ...  # Read the branch again, then ask the contributor to try again.
await repo.update_pull_body(number, body)
```

- `head` is the commit sha that the edit starts from.
- `commit_on_branch` moves the branch to the new commit. It does not
  force the move. If another commit is on the branch since `head`,
  GitHub refuses the move and the method raises `BranchMoved`.
- `known` and `deletions` work as in `commit_tree`. If there is
  nothing to change, the method returns `head` and moves nothing.
- `pull_files` gives the path, the status and the blob sha of each
  file that the pull request changes. GitHub lists at most 3000 files.
- `update_pull_body` replaces the body of the pull request.

## Refresh a contribution

A [refresh](refresh.md) repairs a contribution that is in conflict
after a merge. It uses two more methods:

- `merge_commit(branch, head, base_sha, files, message, deletions=())`
  makes a commit with the tree of `base_sha` and the `files`. Its
  parents are `head`, then `base_sha`. It moves the branch without
  force, and raises `BranchMoved` if the branch is not at `head`. This
  is three requests that write: a tree, a commit and the move.
- `comment(number, body)` adds a comment to the pull request.

The App needs no more permission for the refresh: "Contents" and "Pull
requests" in write are enough. A merge commit that brings a changed
workflow file from the base branch does not need the permission
"Workflows". A refresh keeps the approvals of the pull request, and the
new commit starts the CI with no click.

## Next step

Read [Sinks](sinks.md) to see what the sink writes in the repository.
