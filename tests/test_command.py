"""The options that the commands share."""

import pytest

from enacit4r_contrib.command import load_host, open_repo, parser

HOST = "enacit4r_contrib.github:GitHubRepo"
ARGS = ["--host", HOST, "--repo", "o/r", "--base", "main"]


def test_the_four_options():
    args = parser("refresh").parse_args([*ARGS, "--number", "42"])
    assert (args.host, args.repo, args.base, args.number) == (HOST, "o/r", "main", 42)


@pytest.mark.parametrize("number", [[], ["--number", ""]])
def test_no_number_means_all(number):
    # A workflow with an empty input gives an empty text.
    assert parser("refresh").parse_args([*ARGS, *number]).number is None


@pytest.mark.parametrize("number", [[], ["--number", ""], ["--number", "x"]])
def test_the_number_can_be_required(number, capsys):
    with pytest.raises(SystemExit) as e:
        parser("ids", number_required=True).parse_args([*ARGS, *number])
    assert e.value.code != 0 and "--number" in capsys.readouterr().err


def test_open_repo_builds_the_class_of_the_host(monkeypatch):
    monkeypatch.setenv("CONTRIB_TOKEN", "t")
    repo = open_repo(parser("refresh").parse_args(ARGS))
    assert type(repo).__name__ == "GitHubRepo"
    assert (repo.owner, repo.name) == ("o", "r")


def fails(function, *args):
    """One line, and the exit code 1 that Python gives to a message."""
    with pytest.raises(SystemExit) as e:
        function(*args)
    assert isinstance(e.value.code, str) and "\n" not in e.value.code
    return e.value.code


def test_open_repo_needs_a_token_and_a_good_name(monkeypatch):
    monkeypatch.delenv("CONTRIB_TOKEN", raising=False)
    assert fails(open_repo, parser("x").parse_args(ARGS)) == "CONTRIB_TOKEN is missing"
    monkeypatch.setenv("CONTRIB_TOKEN", "t")
    args = parser("x").parse_args(["--host", HOST, "--repo", "r", "--base", "main"])
    assert "owner/name" in fails(open_repo, args)


@pytest.mark.parametrize(
    "path,message",
    [
        ("GitHubRepo", "module:Class"),
        ("no.such.module:X", "no.such.module:X: No module"),
        ("enacit4r_contrib.github:Nope", "Nope"),
        ("enacit4r_contrib.github:log", "is not a class"),
    ],
)
def test_load_host_says_what_is_wrong(path, message):
    assert message in fails(load_host, path)
