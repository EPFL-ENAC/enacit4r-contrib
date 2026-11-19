"""Sinks: where a validated contribution goes."""

import logging
import re
import secrets
import unicodedata
from collections.abc import Callable, Sequence
from datetime import date

from enacit4r_contrib.issues import Report
from enacit4r_contrib.pipeline import Bundle, Contributor, Receipt
from enacit4r_contrib.repo import Repo
from enacit4r_contrib.trailers import build_commit_message

log = logging.getLogger(__name__)


def slug(value: str) -> str:
    """Lowercase ASCII, [a-z0-9-], at most 40 chars, never empty."""
    ascii_ = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", ascii_.lower())[:40].strip("-")
    return s or "contribution"


def _no_mentions(text: str) -> str:
    """Break "@login" with a zero-width space so the PR body pings nobody."""
    # Only an "@" that starts a word is a mention: e-mail addresses stay intact.
    return re.sub(r"(?<![\w.])@", "@\u200b", text)


def build_pr_body(
    bundle: Bundle, contributor: Contributor, report: Report, folder: str
) -> str:
    c = contributor
    lines = [
        "Data contribution submitted for review.",
        "",
        f"- **Contributor**: {c.name} ({c.email})",
        f"- **Institution**: {c.institution}",
    ]
    if c.orcid:
        lines.append(f"- **ORCID**: {c.orcid}")
    if c.note:
        lines += ["", *[f"> {line}" for line in c.note.splitlines()]]
    lines += [
        "",
        f"<details><summary>{len(bundle)} file(s) in <code>{folder}</code></summary>",
        "",
        *[f"- `{path}`" for path in sorted(bundle)],
        "",
        "</details>",
    ]
    warnings = [i for i in report.issues if i.severity == "warning"]
    if warnings:
        lines += ["", "Warnings:", ""]
        for w in warnings:
            where = ", ".join(
                f"{k} {v}"
                for k, v in (("file", w.file), ("row", w.row), ("column", w.column))
                if v is not None
            )
            lines.append(f"- {w.message}" + (f" ({where})" if where else ""))
    lines += ["", "Checked by enacit4r-contrib"]
    return _no_mentions("\n".join(lines))


class GitHubPRSink:
    """Commits the bundle to `folder/<id>/` on a new branch and opens a pull request."""

    def __init__(
        self,
        repo: Repo,
        *,
        base: str,
        folder: str = "submissions",
        branch_prefix: str = "contrib/",
        reviewers: Sequence[str] = (),
        title: str = "Data contribution",
        today: Callable[[], date] = date.today,
    ):
        self.repo = repo
        self.base = base
        self.folder = folder
        self.branch_prefix = branch_prefix
        self.reviewers = list(reviewers)
        self.title = title
        self.today = today

    async def submit(
        self, bundle: Bundle, contributor: Contributor, report: Report
    ) -> Receipt:
        c = contributor
        id_ = f"{self.today():%Y-%m-%d}-{slug(c.name)}-{secrets.token_hex(3)}"
        folder = f"{self.folder}/{id_}"
        branch = self.branch_prefix + id_
        files = {f"{folder}/{path}": data for path, data in bundle.items()}
        message = build_commit_message(f"{self.title} from {c.name}", c)
        try:
            await self.repo.create_branch_commit(
                branch, self.base, files, message, c.name, c.email
            )
            pr = await self.repo.open_pull(
                branch,
                self.base,
                f"{self.title}: {c.name} ({c.institution})",
                build_pr_body(bundle, c, report, folder),
            )
        except Exception:
            try:
                await self.repo.delete_branch(branch)
            except Exception:
                log.exception(
                    "could not delete branch %s after a failed submit", branch
                )
            raise
        if self.reviewers:
            try:
                await self.repo.request_reviewers(pr.number, self.reviewers)
            except Exception:
                log.exception("could not request reviewers on PR #%s", pr.number)
        return Receipt(id_, pr.url)

    async def open_count(self) -> int:
        heads = await self.repo.open_pull_heads()
        return sum(h.startswith(self.branch_prefix) for h in heads)
