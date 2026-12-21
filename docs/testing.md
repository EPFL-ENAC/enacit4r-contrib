# Testing

Your tests must not open real pull requests on GitHub. The library
gives `FakeRepo`, a repository in memory. Give it to `PullRequestSink`
in place of `GitHubRepo`. Then your tests run the real router, your real
validator, and the real sink, without network access.

## What FakeRepo records

`FakeRepo` has the same methods as `GitHubRepo`. Each method records
what it did in a public attribute:

| Attribute   | Content                                                   |
| ----------- | --------------------------------------------------------- |
| `files`     | The default branch, as `path: bytes`. You can fill it.    |
| `branches`  | Each branch that a commit made                            |
| `commits`   | Each commit, with `sha`, `branch`, `base` or `head`, `message`, `files`, `deletions`. A merge commit also has `merge`, its second parent |
| `pulls`     | Each pull request, with `title`, `body`, `url`, `open`, and `fork` if you set it |
| `reviewers` | The reviewers for each pull request number                |
| `deleted`   | The branches that the sink deleted                        |
| `heads`     | The last commit sha of each branch                        |

`FakeRepo` also fakes the methods that edit an open contribution.
`commit_on_branch` changes `branches`, adds to `commits` and moves
`heads`. It raises `BranchMoved` when `head` is not `heads[branch]`.
`update_pull_body` changes the body in `pulls`. `pull_files` gives
the files of the branch that are not the same as in the base branch.

`FakeRepo` also fakes the methods of the [refresh](refresh.md).
`merge_commit` takes the files of the base commit, adds to `commits`
and moves `heads`. It raises `BranchMoved` as `commit_on_branch` does.
`comment` adds a comment to `comments`. After a refresh, `merge_base`
gives the base commit of the merge, as GitHub does.

`FakeRepo` also fakes the reads of the base branch: `head`, `tree`,
`get_blob` and `merge_base`. Each commit keeps its files, so a `Base` at
one commit does not change. To fake a merge, give `files` a new value:
the head of the default branch then moves.

```python
pull = repo.pulls[0]
repo.files = dict(repo.branches[pull["branch"]])  # the merge of a contribution
pull["open"] = False
```

The base branch must have a `.contrib.toml`. Put it in `files`, with the
tables. To fake a pull request from a fork, set `repo.pulls[0]["fork"] =
True`.

To test a failure, set `fail_on` to the name of a method, for example
`fail_on="open_pull"`. That method then raises `RuntimeError`.

## A pytest example

This test sends a request to the router through
`httpx.ASGITransport`. The transport calls the FastAPI app directly,
without a server. Install `pytest`, `pytest-asyncio`, and `httpx` in
your dev dependencies, and set `asyncio_mode = "auto"` for pytest.

```python
import httpx
from fastapi import FastAPI

from enacit4r_contrib import Pipeline, contribution_router
from enacit4r_contrib.sinks import PullRequestSink
from enacit4r_contrib.testing import FakeRepo

from myproject.contribution import ALLOW, validate

PERSON = {"name": "Ada", "email": "ada@example.org", "institution": "EPFL"}
DATA = {
    ".contrib.toml": b'[[tables]]\npath = "data.csv"\nid_column = "a"\n',
    "data.csv": b"a,b\n",
}


def make_client(repo: FakeRepo) -> httpx.AsyncClient:
    pipeline = Pipeline(validate, PullRequestSink(repo, base="main"))
    app = FastAPI()
    app.include_router(contribution_router(pipeline, allow=ALLOW))
    transport = httpx.ASGITransport(app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


async def test_a_valid_contribution_opens_a_pull_request():
    repo = FakeRepo(files=dict(DATA))
    client = make_client(repo)
    files = [("files", ("data.csv", b"a,b\n1,2\n", "text/csv"))]

    r = await client.post("/contributions", files=files, data=PERSON)

    assert r.status_code == 201
    assert repo.pulls[0]["title"] == "Data contribution: Ada (EPFL)"
    assert repo.commits[0]["files"]["data.csv"] == b"a,b\n1,2\n"


async def test_a_failed_pull_request_deletes_the_branch():
    repo = FakeRepo(files=dict(DATA), fail_on="open_pull")
    client = make_client(repo)
    files = [("files", ("data.csv", b"a,b\n1,2\n", "text/csv"))]

    r = await client.post("/contributions", files=files, data=PERSON)

    assert r.status_code == 502
    assert repo.deleted and not repo.branches
```

Replace `myproject.contribution` with the module of your validator.
The tests of the library in
[tests/test_api.py](https://github.com/EPFL-ENAC/enacit4r-contrib/blob/main/tests/test_api.py)
show more cases.

To test your `prepare` alone, on a copy of the data repository, read
[Prepare the files](prepare.md#test-a-prepare).

## Test the validator alone

A validator is an async function. Thus you can test it without the
router. Give it a `Bundle` and compare the issues.

```python
async def test_a_missing_database_is_an_error():
    issues = await validate({"README.txt": b"hello"})
    assert [i.severity for i in issues] == ["error"]
```

## Next step

Add a test for each rule of your validator. Then read
[Contribution pipelines in five projects](research/contribution-pipelines.md)
for the design background.
