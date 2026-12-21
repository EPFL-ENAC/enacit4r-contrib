# Refresh the open contributions

Each contribution adds its rows at the end of the same table. Thus,
after you merge one contribution, GitHub shows a conflict on each other
open contribution of this table. A refresh repairs them. This page tells
you how the refresh works, and how to run it in your data repository.

## What a refresh does

A refresh adds a merge commit to the branch of a pull request. The
commit has the files of the base branch, with the changes of the
contribution. The library merges the tables by id, not by line. The
added rows go after the rows of the base branch.

| In the contribution | On the base branch | Result |
| ------------------- | ------------------ | ------ |
| New row             | No row with this id | The row goes at the end |
| New row             | The same id exists | Conflict |
| Changed or removed row (a withdrawal) | The row did not change | The change stays |
| Changed or removed row | The same change | Nothing to do |
| Changed or removed row | Another change  | Conflict |
| A file that is not a table | The same path, with another content | Conflict |
| Any change          | Other header rows, or another entry for this table in `.contrib.toml` | Conflict |

The rows of the base branch keep their bytes. The commit has the
trailer `Refreshed-from: <old head>`. A pull request that is up to date
gets no commit.

The refresh never forces the branch. If someone moves the branch during
the refresh, the refresh starts again from the new head, three times at
most.

## A conflict

On a conflict, the library writes nothing on the branch. It adds one
comment to the pull request, with the files and the ids. It does not
write the same comment two times in a row. The library cannot know the
correct value. Thus the owner or a curator edits the contribution, or a
curator closes it.

## From Python

`refresh_one` refreshes one pull request. `refresh_all` refreshes each
open one, the oldest first. The two functions use only the `Repo`
protocol, so they work with each git host.

```python
from enacit4r_contrib.refresh import refresh_all, refresh_one

done = await refresh_one(repo, 42, base="main")
print(done.outcome, done.head_sha, done.issues)
```

A `Refreshed` has `number`, `outcome`, `head_sha` and `issues`:

| `outcome`   | Meaning                                                   |
| ----------- | --------------------------------------------------------- |
| `current`   | Nothing to do                                             |
| `refreshed` | A new merge commit is on the branch. `head_sha` is this commit |
| `conflict`  | Nothing written. `issues` tells the files and the ids     |
| `moved`     | Someone moved the branch three times during the refresh   |

The two functions take the branches that start with `contrib/` (the
contributions) or `withdraw/` (the withdrawals). `refresh_one` raises
`NotAContribution` for a pull request that is closed, from a fork, into
another base branch, or with another branch name.

## Two speeds

| Speed | For | Who starts it | When |
| ----- | --- | ------------- | ---- |
| On demand | The contribution that the curator reads or merges | The review page, with `POST /contributions/{number}/refresh`. Else the curator starts the workflow "Refresh" by hand, with the number | At once |
| In the background | All the others | The workflow, at each push to the base branch | 10 minutes after the last merge |

The review page calls the route when a curator opens a contribution
(read [Read open contributions](curation.md#refresh-one-contribution)).
The new commit starts the CI. If a check is required, the merge waits
for it. Thus refresh first, read during the CI, then approve and merge.
A refresh keeps the approvals of the pull request. This is also true
when a ruleset removes the old approvals at each push.

During the delay, GitHub shows the other contributions in conflict.
This is normal, and nobody must repair it. The "Update branch" button
of GitHub does not help here. GitHub also runs no `pull_request`
workflow on a pull request in conflict. Thus an edit during the delay
gets its CI after the refresh.

## The workflow

The data repository adds this workflow. It runs the action `refresh/`
of the library, which needs no checkout.

```yaml
name: Refresh
on:
  push:
    branches: [main]
  workflow_dispatch:
    inputs:
      number:
        description: The pull request to refresh now. Empty for all
        type: number
concurrency:
  group: refresh-${{ github.ref_name }}-${{ inputs.number || 'all' }}
  cancel-in-progress: true
permissions: {}
jobs:
  refresh:
    runs-on: ubuntu-latest
    environment: refresh
    steps:
      - name: Wait for other merges
        if: github.event_name == 'push'
        run: sleep 600
      - uses: actions/create-github-app-token@v3
        id: app
        with:
          client-id: ${{ vars.CONTRIB_APP_CLIENT_ID }}
          private-key: ${{ secrets.CONTRIB_APP_PRIVATE_KEY }}
      - uses: EPFL-ENAC/enacit4r-contrib/refresh@0.10.0
        with:
          token: ${{ steps.app.outputs.token }}
          base: ${{ github.ref_name }}
          number: ${{ inputs.number }}
```

- A new merge cancels the run that waits. Thus ten merges in a row make
  one pass. A cancel in the middle of a pass is safe: the next pass does
  the rest.
- The number is in the `concurrency` group. Thus a run by hand for one
  contribution does not cancel the pass that waits.
- The delay is 10 minutes. A pass over 25 contributions sends 75
  requests that write, and GitHub allows about 500 in one hour. With 10
  minutes, there are 6 passes in one hour at most.
- The step `sleep` uses minutes of the runner. A public repository pays
  nothing. In a private one, a session of one hour costs less than 50
  cents.
- Put a `concurrency` group with `cancel-in-progress: true` on the CI
  of the pull requests. Then a new refresh stops the old CI run.

## The token

Use the token of the GitHub App, the same App as the backend. The App
needs "Contents" and "Pull requests" in write. It does not need
"Workflows", also when the base branch changed a workflow file. With
the default token of the workflow, the CI of the new commit waits for a
click on "Approve workflows to run".

Put the private key in an environment `refresh` of the data repository,
open to the base branches only. Without this, a workflow on any branch
can read the key. Read [GitHub App](github-app.md) to create the App.

## The command

The action runs this command. A GitLab CI job can run it too, with
another `--host`.

```sh
CONTRIB_TOKEN=... python -m enacit4r_contrib.refresh \
  --host enacit4r_contrib.github:GitHubRepo \
  --repo EPFL-ENAC/my-data --base main --number 42
```

Without `--number`, the command refreshes all the open contributions.
It prints one line for each pull request. The exit code is 0 when it
read each pull request, also with a conflict. The exit code is 1 when
the host or `.contrib.toml` failed.

## Next step

Add the workflow to your data repository. Then add the refresh route to
your review page: read [Read open contributions](curation.md).
