"""Who submitted a contribution, written as git trailers in the commit message.

Provenance describes the change, not the data, so it lives where git keeps that
kind of thing: key/value lines in the last paragraph of the commit message, like
``Signed-off-by``. It survives a squash merge where a sidecar file may not.
"""

import re

from enacit4r_contrib.pipeline import Contributor

SUBMITTED_BY = "Submitted-by"
INSTITUTION = "Institution"
ORCID = "ORCID"

# Git's rule: a key of letters, digits and hyphens, then ":", then the value.
_TRAILER_LINE = re.compile(r"^([A-Za-z0-9-]+):[ \t]*(.*)$")


def _one_line(value: str) -> str:
    """A trailer value holds one line, so fold any whitespace into spaces."""
    return " ".join(str(value or "").split())


def _clean_name(value: str) -> str:
    """A name that cannot break out of ``Name <address>``."""
    return _one_line(value).replace("<", "").replace(">", "").strip()


def build_commit_message(title: str, c: Contributor) -> str:
    """Title, blank line, trailers. ORCID only when set."""
    lines = [f"{SUBMITTED_BY}: {_clean_name(c.name)} <{_one_line(c.email)}>"]
    lines.append(f"{INSTITUTION}: {_one_line(c.institution)}")
    if c.orcid:
        lines.append(f"{ORCID}: {_one_line(c.orcid)}")
    return f"{_one_line(title)}\n\n" + "\n".join(lines)


def parse_trailers(message: str) -> dict[str, list[str]]:
    """The trailers of a commit message, keyed by name, values in order.

    Only the last paragraph is read, and only when every line of it is a
    trailer: that is how git tells trailers from prose containing a colon.
    """
    paragraphs = [p for p in (message or "").split("\n\n") if p.strip()]
    if not paragraphs:
        return {}
    parsed: dict[str, list[str]] = {}
    for line in paragraphs[-1].splitlines():
        if not line.strip():
            continue
        match = _TRAILER_LINE.match(line.strip())
        if match is None:
            return {}
        parsed.setdefault(match.group(1), []).append(match.group(2).strip())
    return parsed
