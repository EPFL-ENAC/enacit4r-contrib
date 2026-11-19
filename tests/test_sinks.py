import re
from datetime import date

import pytest

from enacit4r_contrib import Contributor, Issue, Report
from enacit4r_contrib.sinks import GitHubPRSink, slug
from enacit4r_contrib.testing import FakeRepo
from enacit4r_contrib.trailers import parse_trailers

ADA = Contributor(
    name="Ada Lovelace",
    email="ada@example.org",
    institution="EPFL",
    note="Hi @octocat,\nsee row 3.",
)
BUNDLE = {"specimens.csv": b"id\n1\n", "curves/c1.csv": b"\x00\x01"}
REPORT = Report(
    [
        Issue(
            "unusual value",
            file="specimens.csv",
            row=2,
            column="id",
            severity="warning",
        )
    ]
)


def make_sink(repo, **kw):
    return GitHubPRSink(repo, base="main", today=lambda: date(2026, 11, 19), **kw)


async def test_submit_commits_and_opens_a_pull():
    repo = FakeRepo()
    receipt = await make_sink(repo, reviewers=["curator"]).submit(BUNDLE, ADA, REPORT)

    assert re.fullmatch(r"2026-11-19-ada-lovelace-[0-9a-f]{6}", receipt.id)
    assert receipt.url == "https://github.test/pull/1"
    branch = f"contrib/{receipt.id}"
    assert repo.branches[branch] == {
        f"submissions/{receipt.id}/specimens.csv": b"id\n1\n",
        f"submissions/{receipt.id}/curves/c1.csv": b"\x00\x01",
    }
    (commit,) = repo.commits
    assert (commit["branch"], commit["base"]) == (branch, "main")
    assert (commit["author_name"], commit["author_email"]) == (ADA.name, ADA.email)
    assert parse_trailers(commit["message"])["Submitted-by"] == [
        "Ada Lovelace <ada@example.org>"
    ]
    (pull,) = repo.pulls
    assert pull["title"] == "Data contribution: Ada Lovelace (EPFL)"
    assert repo.reviewers == {1: ["curator"]}


async def test_pr_body_lists_files_warnings_and_cannot_ping():
    repo = FakeRepo()
    await make_sink(repo).submit(BUNDLE, ADA, REPORT)
    body = repo.pulls[0]["body"]
    assert "@octocat" not in body
    assert "ada@example.org" in body  # an address is not a mention
    assert "> Hi @​octocat," in body
    assert "<details>" in body and "`curves/c1.csv`" in body
    assert "- unusual value (file specimens.csv, row 2, column id)" in body
    assert body.endswith("Checked by enacit4r-contrib")
    assert repo.reviewers == {}


@pytest.mark.parametrize("method", ["create_branch_commit", "open_pull"])
async def test_failure_deletes_the_branch_and_reraises(method):
    repo = FakeRepo(fail_on=method)
    with pytest.raises(RuntimeError):
        await make_sink(repo).submit(BUNDLE, ADA, REPORT)
    assert repo.branches == {} and repo.pulls == []


async def test_reviewer_failure_is_logged_not_raised():
    repo = FakeRepo(fail_on="request_reviewers")
    receipt = await make_sink(repo, reviewers=["x"]).submit(BUNDLE, ADA, REPORT)
    assert receipt.url == "https://github.test/pull/1"


async def test_open_count_counts_only_own_prefix():
    repo = FakeRepo()
    repo.pulls += [
        dict(branch="contrib/a", open=True),
        dict(branch="contrib/b", open=False),
        dict(branch="feature/c", open=True),
    ]
    assert await make_sink(repo).open_count() == 1


def test_slug():
    assert slug("Ada Lovelace") == "ada-lovelace"
    assert slug("Éva Ñúñez-Østergård") == "eva-nunez-stergard"
    assert slug("李四") == "contribution"
    assert len(slug("a" * 100)) == 40
