"""The project-independent part of a contribution: validate, check the queue, submit."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Protocol

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from enacit4r_contrib.issues import Issue, Report

Bundle = dict[str, bytes]
"""A contribution: relative POSIX path -> file content."""

Validator = Callable[[Bundle], Awaitable[list[Issue]]]
"""Project-supplied check of a bundle. Returns every problem found."""


def _one_line(value: str) -> str:
    if "\n" in value or "\r" in value:
        raise ValueError("must be a single line")
    return value


OneLine = Annotated[str, AfterValidator(_one_line)]


class Contributor(BaseModel):
    """Who submits. Values are stripped; one-line fields reject newlines."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: OneLine = Field(min_length=1, max_length=200)
    email: OneLine = Field(
        min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    )
    institution: OneLine = Field(min_length=1, max_length=200)
    orcid: OneLine | None = Field(
        default=None, pattern=r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$"
    )
    note: str | None = Field(default=None, max_length=2000)


@dataclass(frozen=True)
class Receipt:
    id: str
    url: str


class Sink(Protocol):
    """Where a validated contribution goes (a pull request, a draft folder, ...)."""

    async def submit(
        self, bundle: Bundle, contributor: Contributor, report: Report
    ) -> Receipt: ...

    async def open_count(self) -> int:
        """Contributions submitted through this sink and not yet reviewed."""
        ...


class QueueFull(Exception):
    """The review queue holds `max_open` contributions already."""


class Pipeline:
    def __init__(self, validate: Validator, sink: Sink, *, max_open: int = 25):
        self.validate = validate
        self.sink = sink
        self.max_open = max_open

    async def check(self, bundle: Bundle) -> Report:
        return Report(list(await self.validate(bundle)))

    async def submit(
        self, bundle: Bundle, contributor: Contributor, intake: list[Issue] = ()
    ) -> tuple[Report, Receipt | None]:
        """Validate, then submit. An invalid bundle never reaches the sink.

        `intake` holds the issues found while reading the upload (skipped
        files): they join the report, so the sink can show them to a reviewer.
        """
        report = Report([*intake, *(await self.check(bundle)).issues])
        if not report.valid:
            return report, None
        if await self.sink.open_count() >= self.max_open:
            raise QueueFull(f"{self.max_open} contributions are waiting for review")
        return report, await self.sink.submit(bundle, contributor, report)
