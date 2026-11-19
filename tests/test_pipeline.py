import pytest
from pydantic import ValidationError

from enacit4r_contrib import Contributor, Issue, Pipeline, QueueFull, Receipt, Report

ADA = Contributor(name=" Ada Lovelace ", email="ada@example.org", institution="EPFL")


class RecordingSink:
    def __init__(self, open_count: int = 0):
        self.calls = []
        self._open = open_count

    async def submit(self, bundle, contributor, report):
        self.calls.append((bundle, contributor, report))
        return Receipt("id-1", "https://example.test/1")

    async def open_count(self):
        return self._open


def validator(*issues):
    async def validate(bundle):
        return list(issues)

    return validate


async def test_invalid_report_never_reaches_the_sink():
    sink = RecordingSink()
    report, receipt = await Pipeline(validator(Issue("bad")), sink).submit({}, ADA)
    assert not report.valid and receipt is None and sink.calls == []


async def test_full_queue_raises():
    sink = RecordingSink(open_count=3)
    with pytest.raises(QueueFull):
        await Pipeline(validator(), sink, max_open=3).submit({}, ADA)
    assert sink.calls == []


async def test_valid_bundle_is_submitted_with_its_report():
    sink = RecordingSink(open_count=2)
    warn = Issue("odd", severity="warning")
    report, receipt = await Pipeline(validator(warn), sink, max_open=3).submit(
        {"a.csv": b"x"}, ADA
    )
    assert receipt == Receipt("id-1", "https://example.test/1")
    assert sink.calls == [({"a.csv": b"x"}, ADA, Report([warn]))]


async def test_check_only_validates():
    sink = RecordingSink()
    report = await Pipeline(validator(Issue("bad")), sink).check({})
    assert not report.valid and sink.calls == []


def test_contributor_strips_whitespace():
    assert ADA.name == "Ada Lovelace"


@pytest.mark.parametrize(
    "field,value",
    [
        ("orcid", "0000-0002-1825-009"),
        ("orcid", "0000-0002-1825-0097x"),
        ("name", "Ada\nLovelace"),
        ("institution", "EPFL\rENAC"),
        ("email", "not-an-email"),
        ("name", ""),
        ("note", "x" * 2001),
    ],
)
def test_contributor_rejects(field, value):
    data = dict(name="Ada", email="ada@example.org", institution="EPFL")
    with pytest.raises(ValidationError):
        Contributor(**{**data, field: value})


def test_contributor_accepts_orcid_with_x_and_multiline_note():
    c = Contributor(
        name="Ada",
        email="ada@example.org",
        institution="EPFL",
        orcid="0000-0002-1694-233X",
        note="line one\nline two",
    )
    assert c.orcid.endswith("X") and "\n" in c.note
