# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`enacit4r-contrib` is a Python library for data contributions in EPFL ENAC IT4R projects. It takes
an upload from the browser, checks it with the rules of the project, and sends it for review. It is
not an app: other repos (resslab-hub, eesd-modern-masonry-walls-db, ...) install it as a git
dependency pinned by tag. A change in the public API can break them.

The repo also ships two composite GitHub actions, `ingest/` and `withdraw/`. The data repositories
use them after a merge.

## Commands

```bash
make test        # uv sync --all-extras, then pytest
make lint        # ruff check + ruff format --check
make docs        # serve the docs site (zensical)
make docs-build  # strict build, the docs workflow runs the same

uv run pytest tests/test_api.py -k rate   # some tests of one file
uv run pytest -m "not slow"               # skip the 200 MB upload test
uv run ruff format .                      # fix the format
```

- `ruff format` also checks the Python code blocks in the Markdown files.
- CI runs lint and tests on Python 3.12 and 3.13.
- Async tests need no decorator (`asyncio_mode = "auto"`).

## Architecture

A contribution goes through: intake, validation, sink, then a human decision.

- `api.py` (`contribution_router`): `POST /validate` and `POST /contributions`. It owns the rate
  limit, the temporary folder of each request, and the background jobs.
- `bundle.py` (`read_upload`): reads loose files, zip and tar.gz. The upload is untrusted and its
  paths end up in a git commit, so path safety and size caps live here.
- `pipeline.py`: the core types (`Bundle`, `Contributor`, `Validator`, `Sink`, `Receipt`) and
  `Pipeline`. The project gives the validator. `Pipeline.submit` validates again, then refuses with
  `QueueFull` if too many contributions wait.
- `issues.py`: `Issue` and `Report`, the one problem format for browser, backend and CI. Only
  `error` issues block a submission, `warning` issues do not.

There are two sinks, one per pattern:

- Pull request: `sinks.GitHubPRSink` makes one branch, one commit and one PR. It talks to the `Repo`
  protocol (`repo.py`). `github.GitHubRepo` is the real one, `testing.FakeRepo` is the one in
  memory. `tables.py` merges CSV rows into a main table inside the PR, and `lfs.py` uploads tracked
  files to Git LFS and commits their pointers.
- Draft in storage: `drafts.DraftSink` saves to a `DraftStore`. `Review` and `review_router` do the
  admin decisions, along `TRANSITIONS`.

After the PR is open, git itself holds the data about the contribution. The submitter is in the
trailers of the commit message (`trailers.py`), not in the commit author, because the contributor is
not a verified GitHub user. `contributions.open_contributions` reads these trailers back, and finds
the PRs by their branch prefix (`contrib/`). `GitHubPRSink.open_count` uses the same prefix.

After the merge, the `ingest` action runs the command of the project once per submission folder.
`ingest.py` has the Python helpers for that command (`Plan` checks every change before the first
write). `withdraw/withdraw.sh` sources `ingest/common.sh`, so a change there touches both actions.

## Things to know before a change

- The core works without the `github` extra. `githubkit` and `httpx2` are only imported in
  `github.py` and `lfs.py`. Don't import these two modules from the core (see the `TYPE_CHECKING`
  import in `sinks.py`).
- `FakeRepo` is public: the projects use it in their own tests. If you change the `Repo` protocol or
  `GitHubRepo`, update `FakeRepo` too.
- The memory of a request must not grow with the upload size (`tests/test_memory.py`). The router
  gives a `FileBundle`, which reads one file from disk at each access. Don't write `dict(bundle)` or
  `sorted(bundle.items())`.
- GitHub limits the requests that create content (about 80 per minute). `commit_tree` sends text
  files inside the tree request for this reason. Don't go back to one request per file.
- The rate limit, the jobs and the role cache (`identity.py`) live in the memory of the process. A
  restart loses them, and replicas don't share them.
- The project hooks `on_publish` and `on_withdraw` run before the state is saved, so a failure
  keeps the old state. `on_submit` and `on_change` run after, and their errors are only logged.
- The tests of the actions run the real bash scripts against a local bare git repo and a fake `gh`.

## Docs and releases

- The docs are in `docs/`, the nav is in `zensical.toml`. Add a new page to the nav by hand.
- For a release, change the version in `pyproject.toml`, `uv.lock`, `CHANGELOG.md`, and in the
  examples of `README.md`, `docs/getting-started.md`, `docs/ingest.md` and `docs/withdraw.md`.
- Tags have no `v` (`0.9.0`). The `v*` tag filter in `ci.yml` does not match them.

## Worktrees (wtx)

Each branch has its own git worktree, tmux session and agent. The session is
`enacit4r-contrib/<branch>`, in lower case and with dashes. Its panes are `agent` and `shell`. The
config is in `wtx.toml`.

- Work on this branch only. Never push `main`, and never create or push a tag (a tag is a release).
  When the work is ready, commit it and say so. A human runs `wtx land <branch>` from the main
  checkout.
- A pre-push hook enforces this on purpose. If it refuses a push, don't work around it.
- The port of the docs server is `DOCS_PORT`, in `.env.worktree`. Never hardcode a port.
- No server runs by default. To check the docs, run `make docs-build`. If a human started
  `make docs` in the `shell` pane, `wtx curl docs [path]` reaches it. Plain `curl` can't, because
  the sandbox blocks local ports.
- If you stop a server, stop only the one you started. `pkill -f zensical` also kills the servers
  of the other worktrees.
- `../resslab-hub` is there to read, to see how a project uses this library. Never write in it.
- `../arema` is there to read too, to see how a project does users and roles with Keycloak. Never
  write in it.
