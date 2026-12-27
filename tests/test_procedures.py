"""Procedures survive check, save, ReqIF, the workbook, and a bulk import."""
import io
import json
from datetime import datetime, timezone
from pathlib import Path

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
from verireq.xray_connector import export_execution, export_junit, import_results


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
    book = load_workbook(io.BytesIO(blob))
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
    assert row["evidence"] == ""
    assert row["evidence_entries"][0]["evidence_id"] == "EV-VP-04-SYS-010-20261204"
    assert response.json()["unmatched"] == []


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
    assert suggested_evidence_id("VP04", "SYS-010", when) == "EV-VP04-SYS-010-20261204"
    assert suggested_evidence_id("VP-EPS", "DS-EPS-010", when) == "EV-VP-EPS-DS-EPS-010-20261204"


def test_junit_exports_blocked_as_skipped():
    req = Requirement(
        "DS-COM-060", "The antenna shall deploy.",
        verification_status="Blocked", blocked_reason="Needs the deployment stand.",
    )
    xml = export_junit([req], method_for=lambda r: "Demonstration")
    assert "<skipped" in xml
    assert "Blocked: Needs the deployment stand." in xml
    assert "<failure" not in xml
    updates = import_results(xml, "blocked.xml")
    assert updates[0]["verification_status"] == "Blocked"
    assert updates[0]["blocked_reason"] == "Needs the deployment stand."


def test_workbook_reimport_keeps_only_requirements():
    client = TestClient(app)
    demo = json.loads((Path(__file__).resolve().parent.parent / "verireq" / "data" / "demosat.json").read_text())
    analysed = client.post("/api/analyze", json={"profile": "nasa", "requirements": demo["requirements"]}).json()
    blob = to_xlsx(analysed)
    book = load_workbook(io.BytesIO(blob))
    assert book.sheetnames[0] == "Summary"
    again = from_xlsx(blob)
    assert len(again) == len(demo["requirements"])
    assert {item.id for item in again} == {row["id"] for row in demo["requirements"]}
    loaded = next(item for item in again if item.id == "DS-EPS-010")
    assert loaded.procedure_id == "VP-EPS"
    assert loaded.steps[0]["status"] == "Pass"
    blocked = next(item for item in again if item.id == "DS-COM-060")
    assert blocked.blocked_reason == "Needs the deployment stand."
    assert all(item.source.startswith("Requirements row") for item in again)


def test_procedure_import_does_not_fill_short_evidence():
    client = TestClient(app)
    response = client.post("/api/procedures/import", json={
        "requirements": [{
            "id": "SYS-010", "text": "The bus shall provide 28 V.",
            "evidence": "", "verification_status": "Not started",
        }],
        "procedures": [{
            "procedure_id": "VP-04",
            "applies_to": ["SYS-010"],
            "steps": [{"number": 1, "action": "Measure.", "expected_result": "28 V.", "status": "Not run"}],
            "evidence_entries": [{
                "evidence_id": "EV-VP-04-SYS-010-20261204",
                "description": "Suggested log id", "link": "", "date": "2026-12-04",
            }],
        }],
    })
    assert response.status_code == 200, response.text
    row = response.json()["requirements"][0]
    assert row["evidence"] == ""
    assert row["closure"] == "Open"
    assert row["evidence_entries"][0]["evidence_id"] == "EV-VP-04-SYS-010-20261204"


def test_unknown_requirement_ids_are_reported():
    client = TestClient(app)
    response = client.post("/api/procedures/import", json={
        "requirements": [{"id": "SYS-010", "text": "The bus shall provide 28 V."}],
        "procedures": [{
            "procedure_id": "VP-04",
            "applies_to": ["SYS-010", "SYS-999"],
            "requirement_id": "SYS-888",
            "steps": [{"number": 1, "action": "Measure.", "expected_result": "28 V.", "status": "Not run"}],
        }],
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["requirements"][0]["procedure_id"] == "VP-04"
    assert body["requirements"][0]["evidence"] == ""
    assert body["unmatched"] == ["SYS-999", "SYS-888"]
    assert any("SYS-999" in warning for warning in body["warnings"])
    page = client.get("/").text
    assert "proc-notice" in page
    assert "did not match" in page


def test_procedure_import_refreshes_saved_closure(tmp_path, monkeypatch):
    monkeypatch.setenv("VERIREQ_DATA_DIR", str(tmp_path))
    from verireq.store import close
    close()
    client = TestClient(app)
    analysed = client.post("/api/analyze", json={
        "profile": "nasa",
        "requirements": [{"id": "SYS-010", "text": "The bus shall provide 28 V.", "verification_status": "Not started", "evidence": ""}],
    }).json()
    assert analysed["summary"]["closure"]["by_state"]["Open"] == 1
    created = client.post("/api/projects", json={
        "name": "Closure",
        "document": {"profile_id": "nasa", "rows": analysed["requirements"], "analysis": analysed},
    })
    assert created.status_code == 200, created.text
    imported = client.post("/api/procedures/import", json={
        "project_id": created.json()["id"],
        "procedures": [{
            "procedure_id": "VP-04",
            "applies_to": ["SYS-010"],
            "verification_status": "Blocked",
            "blocked_reason": "Needs the stand.",
            "steps": [{"number": 1, "action": "Wait.", "expected_result": "Ready.", "status": "Blocked"}],
        }],
    })
    assert imported.status_code == 200, imported.text
    assert imported.json()["closure"]["by_state"]["Blocked"] == 1
    opened = client.get(f"/api/projects/{created.json()['id']}").json()["document"]
    assert opened["rows"][0]["verification_status"] == "Blocked"
    assert opened["analysis"]["requirements"][0]["closure"] == "Blocked"
    assert opened["analysis"]["summary"]["closure"]["by_state"]["Blocked"] == 1
    close()


def test_legacy_procedure_dict_is_stripped_on_save_and_check(tmp_path, monkeypatch):
    monkeypatch.setenv("VERIREQ_DATA_DIR", str(tmp_path))
    from verireq.store import close
    close()
    client = TestClient(app)
    row = {
        "id": "SYS-010",
        "text": "The bus shall provide 28 V.",
        "procedure": {
            "procedure_id": "VP-OLD",
            "steps": [{"number": 1, "action": "Measure.", "expected_result": "28 V.", "status": "Not run"}],
        },
    }
    analysed = client.post("/api/analyze", json={"requirements": [row], "profile": "nasa"}).json()
    checked = analysed["requirements"][0]
    assert "procedure" not in checked
    assert checked["procedure_id"] == "VP-OLD"
    assert checked["steps"][0]["action"] == "Measure."
    created = client.post("/api/projects", json={
        "name": "Legacy",
        "document": {"profile_id": "nasa", "rows": [row], "analysis": None},
    })
    stored = client.get(f"/api/projects/{created.json()['id']}").json()["document"]["rows"][0]
    assert "procedure" not in stored
    assert stored["procedure_id"] == "VP-OLD"
    imported = client.post("/api/procedures/import", json={
        "requirements": [row],
        "procedures": [{
            "procedure_id": "VP-04",
            "applies_to": ["SYS-010"],
            "procedure": {"procedure_id": "VP-NESTED"},
            "steps": [{"number": 1, "action": "Measure again.", "expected_result": "28 V.", "status": "Not run"}],
        }],
    }).json()["requirements"][0]
    assert "procedure" not in imported
    assert imported["procedure_id"] == "VP-04"
    close()
