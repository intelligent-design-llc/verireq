"""Richer ReqIF: typed attributes, preserved XHTML, and reviewer ballots."""
from pathlib import Path

import pytest

from verireq.insight import disagreement_keys
from verireq.models import Requirement
from verireq.reqif import dumps, loads

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "rich.reqif"


def _sample():
    return [Requirement(
        "SYS-010",
        "The bus shall provide 28 V.",
        verification_status="Passed",
        method_override="Test",
        reviews=[
            {"reviewer": "Reviewer 1", "review": "SRR", "priority": "High", "disposition": "Accept"},
            {"reviewer": "Reviewer 2", "review": "SRR", "priority": "Low", "disposition": "Reject"},
        ],
        xhtml="The bus shall provide <em>28 V</em>.",
        attributes={
            "real": {"Mass kg": 4.5},
            "date": {"Need Date": "2026-04-01"},
            "enumeration": {"Criticality": "High"},
            "boolean": {"Safety Critical": True},
        },
    )]


def test_fixture_reads_types_xhtml_and_ballots():
    req = loads(FIXTURE.read_bytes())[0]
    assert req.id == "SYS-010"
    assert req.text == "The bus shall provide 28 V."
    assert "em" in req.xhtml and "28 V" in req.xhtml
    assert "script" not in req.xhtml.lower()
    assert "alert" not in req.xhtml
    assert req.verification_status == "Passed"
    assert req.attributes["enumeration"]["Criticality"] == "High"
    assert req.attributes["integer"]["Review Count"] == 2
    assert req.attributes["real"]["Mass kg"] == 4.5
    assert req.attributes["boolean"]["Reviewer Disagreement"] is True
    assert req.attributes["date"]["Need Date"] == "2026-04-01"
    assert req.reviews[0]["priority"] == "High"
    assert req.reviews[1]["disposition"] == "Reject"
    assert disagreement_keys(req.reviews) == ["SRR"]


def test_round_trip_keeps_markup_ballots_and_typed_values():
    again = loads(dumps(_sample(), title="Rich"))
    req = again[0]
    assert req.text == "The bus shall provide 28 V."
    assert "em" in req.xhtml and "28 V" in req.xhtml
    assert req.verification_status == "Passed"
    assert req.method_override == "Test"
    assert [(r["reviewer"], r["priority"]) for r in req.reviews] == [("Reviewer 1", "High"), ("Reviewer 2", "Low")]
    assert disagreement_keys(req.reviews) == ["SRR"]
    assert req.attributes["boolean"]["Reviewer Disagreement"] is True
    assert req.attributes["integer"]["Review Count"] == 2
    assert req.attributes["real"]["Mass kg"] == 4.5
    assert req.attributes["date"]["Need Date"] == "2026-04-01"
    assert req.attributes["enumeration"]["Criticality"] == "High"
    assert req.attributes["boolean"]["Safety Critical"] is True
    xml = dumps(_sample()).decode("utf-8")
    for token in ("DATATYPE-DEFINITION-ENUMERATION", "DATATYPE-DEFINITION-INTEGER",
                  "DATATYPE-DEFINITION-REAL", "DATATYPE-DEFINITION-BOOLEAN", "DATATYPE-DEFINITION-DATE"):
        assert token in xml


def test_reqif_object_cap(monkeypatch):
    monkeypatch.setattr("verireq.reqif.MAX_REQUIREMENTS", 1)
    xml = dumps([
        Requirement("A-1", "The bus shall provide 5 V."),
        Requirement("A-2", "The bus shall provide 3 V."),
    ])
    with pytest.raises(ValueError):
        loads(xml)
