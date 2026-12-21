"""The core: check a bundle, then hand a valid one to a sink."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from enacit4r_contrib.caps import Caps, check_caps, cut_issues
from enacit4r_contrib.issues import Issue, Report

Bundle = Mapping[str, bytes]
"""The submitted files: relative POSIX path -> content. A dict, or a
`bundle.FileBundle` that reads each file from disk when asked."""

_ONE_LINE = r"^[^\r\n]+$"


class Contributor(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=200, pattern=_ONE_LINE)
    email: str = Field(
        min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    )
    institution: str = Field(min_length=1, max_length=200, pattern=_ONE_LINE)
    orcid: str | None = Field(default=None, pattern=r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")
    note: str | None = Field(default=None, max_length=2000)


@dataclass(frozen=True)
class Person:
    """Who sends the request. The project gives it."""

    id: str  # stable, random, public. A value with "@" or a space is refused
    name: str = ""
    email: str = ""  # an address that the project verified
    other_emails: Sequence[str] = ()  # verified too, only to find the owner
    contributor: bool = True
    curator: bool = False
    fields: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # The id goes in a public commit message, so it can't be an address.
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("Person.id must be a text that is not empty")
        if "@" in self.id or any(c.isspace() for c in self.id):
            raise ValueError("Person.id can't have an '@' or a space")


Validator = Callable[[Bundle], Awaitable[list[Issue]]]


@dataclass(frozen=True)
class Receipt:
    id: str
    url: str


class Sink(Protocol):
    """`Pipeline` gives `person` and `person_id` only when the project has an
    `identity`. A sink that is used without one can leave them out."""

    async def submit(
        self,
        bundle: Bundle,
        contributor: Contributor,
        report: Report,
        *,
        person: Person | None = None,
    ) -> Receipt: ...

    async def open_count(self, person_id: str | None = None) -> int:
        """Contributions submitted and not reviewed yet. With `person_id`, only
        the ones of this person."""
        ...


class Refused(Exception):
    """The sink can't take this bundle. The router answers 422."""

    def __init__(self, issues: Sequence[Issue]) -> None:
        self.issues: list[Issue] = list(issues)
        super().__init__("; ".join(i.message for i in self.issues))


class QueueFull(Exception):
    """Too many contributions wait for review. The router shows the message."""

    def __init__(
        self,
        message: str = "Too many contributions wait for review. Try again later.",
    ) -> None:
        super().__init__(message)


class Pipeline:
    """max_open: the most open contributions, all together.
    max_open_per_person: the most open contributions of one account. It does
    not count for a curator, or when there is no `person`.
    caps: None turns the caps off."""

    def __init__(
        self,
        validate: Validator,
        sink: Sink,
        *,
        max_open: int = 25,
        max_open_per_person: int = 5,
        caps: Caps | None = Caps(),
    ) -> None:
        self.validate = validate
        self.sink = sink
        self.max_open = max_open
        self.max_open_per_person = max_open_per_person
        self.caps = caps

    async def _issues(self, bundle: Bundle, intake: Sequence[Issue]) -> Report:
        if self.caps is None:
            return Report([*intake, *await self.validate(bundle)])
        found = await asyncio.to_thread(check_caps, bundle, self.caps)
        # A file over a cap must not reach the validator, which would open it.
        if Report(found).valid:
            found = [*found, *await self.validate(bundle)]
        return Report(cut_issues([*intake, *found], self.caps))

    async def check(self, bundle: Bundle) -> Report:
        return await self._issues(bundle, ())

    async def submit(
        self,
        bundle: Bundle,
        contributor: Contributor,
        intake: Sequence[Issue] = (),
        *,
        person: Person | None = None,
    ) -> tuple[Report, Receipt | None]:
        report = await self._issues(bundle, intake)
        if not report.valid:
            return report, None
        if await self.sink.open_count() >= self.max_open:
            raise QueueFull
        if person is None:
            return report, await self.sink.submit(bundle, contributor, report)
        if not person.curator:
            if await self.sink.open_count(person.id) >= self.max_open_per_person:
                raise QueueFull(
                    "Too many of your contributions wait for review. "
                    "Try again when one of them is merged or closed."
                )
        return report, await self.sink.submit(
            bundle, contributor, report, person=person
        )
