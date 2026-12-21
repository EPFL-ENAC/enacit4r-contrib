"""Caps on the size of a CSV, of a photo, and of the list of issues.

`Pipeline` calls `check_caps` before the validator and `cut_issues` after it.
The two functions do nothing yet.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from enacit4r_contrib.issues import Issue

if TYPE_CHECKING:
    from enacit4r_contrib.pipeline import Bundle


@dataclass(frozen=True)
class Caps:
    csv_bytes: int = 16 * 2**20
    csv_cells: int = 1_000_000
    photo_pixels: int = 50_000_000
    issues_per_file: int = 1000
    issues: int = 10_000


def check_caps(bundle: "Bundle", caps: Caps) -> list[Issue]:
    """One error per file that is over a cap. The validator then does not run."""
    return []


def cut_issues(issues: Sequence[Issue], caps: Caps) -> list[Issue]:
    """`issues`, cut at the caps. One last issue then says that the list is cut."""
    return list(issues)
