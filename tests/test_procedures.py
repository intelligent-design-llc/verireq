"""Procedures survive check, save, ReqIF, the workbook, and a bulk import."""
import json
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from verireq.app import app
from verireq.closure import closure_state
from verireq.export import to_xlsx
from verireq.extract import from_xlsx
from verireq.models import Requirement
from verireq.procedures import suggested_evidence_id
from verireq.profiles import get_registry
from verireq.reqif import dumps, loads
from verireq.xray_connector import export_execution


def test_check_keeps_procedures_and_unknown_fields():
    client = TestClient(app)
    body = {
        "profile": "nasa",
        "requirements": [{
            "id": "SYS-010",
            "text": "The bus shall provide 28 V.",
            "procedure_id": "VP-04",
            "verification_level": "Subsystem",
            "environment": "Bench",
            "prerequisites": "Supply connected.",
            "pass_criteria": "Bus inside the bound.",
            "blocked_reason": "",
            "steps": [{
                "number": 1, "action": "Measure the bus.", "expected_result": "28 V within 0.5 V.",
                "actual_result": "27.9 V", "status": "Pass", "note": "Run 1",
            }],
            "evidence_entries": [{
                "evidence_id": "EV-VP-04-SYS-010-20261204",
                "description": "Bus log", "link": "records/bus.txt", "date": "2026-12-04",
            }],
            "evidence": "EPS-1",
            "lab_notebook": "NB-19",
        }],
    }
    response = client.post("/api/analyze", json=body)
    assert response.status_code == 200, response.text
    row = response.json()["requirements"][0]
    assert row["procedure_id"] == "VP-04"
    assert row["steps"][0]["actual_result"] == "27.9 V"
    assert row["steps"][0]["status"] == "Pass"
    assert row["evidence_entries"][0]["evidence_id"] == "EV-VP-04-SYS-010-20261204"
    assert row["evidence"] == "EPS-1"
    assert row["lab_notebook"] == "NB-19"
    assert row["verification_level"] == "Subsystem"


def test_blocked_is_its_own_closure_state():
    assert closure_state("Blocked", "stand-missing") == "Blocked"
    assert closure_state("Passed", "RPT-1") == "Closed"
    assert closure_state("Passed", "") == "Evidence missing"


def test_workbook_and_reqif_round_trip_the_procedure():
    req = Requirement(
        "SYS-010", "The bus shall provide 28 V.",
        procedure_id="VP-04", verification_level="Subsystem", environment="Bench",
        prerequisites="Supply connected.", pass_criteria="Inside the bound.",
        blocked_reason="Needs hardware",
        steps=[{
            "number": 1, "action": "Measure the bus.", "expected_result": "28 V.",
            "actual_result": "", "status": "Blocked", "note": "No supply.",
        }],
        evidence_entries=[{
            "evidence_id": "EV-VP-04-SYS-010-20261204", "description": "Log", "link": "", "date": "2026-12-04",
        }],
        evidence="EPS-1", verification_status="Blocked",
        attributes={"string": {"Lab notebook": "NB-19"}},
    )
    client = TestClient(app)
    analysed = client.post("/api/analyze", json={"requirements": [req.to_dict()], "profile": "nasa"}).json()
    blob = to_xlsx(analysed)
    book = load_workbook(__import__("io").BytesIO(blob))
    assert "Procedures" in book.sheetnames
    again = from_xlsx(blob)
    loaded = next(item for item in again if item.id == "SYS-010")
    assert loaded.procedure_id == "VP-04"
    assert loaded.steps[0]["action"] == "Measure the bus."
    assert loaded.steps[0]["status"] == "Blocked"
    assert loaded.blocked_reason == "Needs hardware"
    assert loaded.evidence_entries[0]["evidence_id"].startswith("EV-VP-04")

    reqif = loads(dumps([req]))
    back = reqif[0]
    assert back.procedure_id == "VP-04"
    assert back.steps[0]["expected_result"] == "28 V."
    assert back.evidence_entries[0]["date"] == "2026-12-04"
    assert back.blocked_reason == "Needs hardware"
    assert back.attributes["string"]["Lab notebook"] == "NB-19"
    assert back.evidence == "EPS-1"


def test_xray_exports_each_step():
    req = Requirement(
        "SYS-010", "The bus shall provide 28 V.", method_override="Test",
        steps=[
            {"number": 1, "action": "Connect the supply.", "expected_result": "Leads seated.", "actual_result": "", "status": "Not run", "note": ""},
            {"number": 2, "action": "Measure the bus.", "expected_result": "28 V.", "actual_result": "27.9 V", "status": "Pass", "note": ""},
        ],
    )
    document = export_execution([req], project_key="DEMO")
    steps = document["tests"][0]["testInfo"]["steps"]
    assert [step["action"] for step in steps] == ["Connect the supply.", "Measure the bus."]
    assert steps[1]["result"] == "28 V."
    assert steps[1]["data"] == "27.9 V"


def test_bulk_import_merges_onto_existing_rows():
    client = TestClient(app)
    response = client.post("/api/procedures/import", json={
        "requirements": [{"id": "SYS-010", "text": "The bus shall provide 28 V.", "evidence": ""}],
        "procedures": [{
            "procedure_id": "VP-04",
            "applies_to": ["SYS-010"],
            "verification_level": "System",
            "environment": "Bench",
            "prerequisites": "Named in the procedure.",
            "pass_criteria": "Steps pass.",
            "steps": [{"number": 1, "action": "Measure.", "expected_result": "28 V.", "status": "Not run"}],
            "evidence_entries": [{"evidence_id": "EV-VP-04-SYS-010-20261204", "description": "Log", "link": "", "date": "2026-12-04"}],
        }],
    })
    assert response.status_code == 200, response.text
    row = response.json()["requirements"][0]
    assert row["text"] == "The bus shall provide 28 V."
    assert row["procedure_id"] == "VP-04"
    assert row["steps"][0]["action"] == "Measure."
    assert row["evidence"] == "EV-VP-04-SYS-010-20261204"


def test_profiles_ship_a_template_per_method():
    nasa = get_registry().get("nasa").procedure_templates
    assert [step["action"] for step in nasa["Test"]["steps"]]
    for method in ("Test", "Analysis", "Inspection", "Demonstration"):
        assert nasa[method]["steps"]
    ecss = get_registry().get("ecss").procedure_templates
    assert "Review of design" in ecss
    assert "Demonstration" not in ecss


def test_saved_project_keeps_the_procedure(tmp_path, monkeypatch):
    monkeypatch.setenv("VERIREQ_DATA_DIR", str(tmp_path))
    from verireq.store import close
    close()
    client = TestClient(app)
    document = {
        "profile_id": "nasa",
        "rows": [{
            "id": "SYS-010", "text": "The bus shall provide 28 V.", "procedure_id": "VP-04",
            "steps": [{"number": 1, "action": "Measure.", "expected_result": "28 V.", "actual_result": "", "status": "Not run", "note": ""}],
        }],
        "analysis": None,
    }
    created = client.post("/api/projects", json={"name": "Proc", "document": document})
    assert created.status_code == 200, created.text
    opened = client.get(f"/api/projects/{created.json()['id']}")
    assert opened.json()["document"]["rows"][0]["steps"][0]["action"] == "Measure."
    close()


def test_suggested_evidence_id_shape():
    when = datetime(2026, 12, 4, tzinfo=timezone.utc)
    assert suggested_evidence_id("VP-04", "SYS-010", when) == "EV-VP-04-SYS-010-20261204"
