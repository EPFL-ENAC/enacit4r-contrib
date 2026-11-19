from enacit4r_contrib import Contributor
from enacit4r_contrib.trailers import build_commit_message, parse_trailers


def test_trailers_round_trip():
    c = Contributor(
        name="Ada Lovelace",
        email="ada@example.org",
        institution="EPFL",
        orcid="0000-0002-1825-0097",
    )
    msg = build_commit_message("Data contribution\nfrom Ada", c)
    assert msg.splitlines()[0] == "Data contribution from Ada"
    assert parse_trailers(msg) == {
        "Submitted-by": ["Ada Lovelace <ada@example.org>"],
        "Institution": ["EPFL"],
        "ORCID": ["0000-0002-1825-0097"],
    }


def test_orcid_left_out_when_unset_and_name_cannot_break_address():
    c = Contributor(name="Ada <evil>", email="ada@example.org", institution="EPFL")
    trailers = parse_trailers(build_commit_message("t", c))
    assert "ORCID" not in trailers
    assert trailers["Submitted-by"] == ["Ada evil <ada@example.org>"]


def test_prose_last_paragraph_is_not_trailers():
    assert parse_trailers("title\n\nThis is prose: not a trailer\nreally") == {}
    assert parse_trailers("") == {}
