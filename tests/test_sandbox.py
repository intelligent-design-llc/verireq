"""Public DemoSat sandbox: ephemeral seed, no outbound connectors, default mode unchanged."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from verireq.app import app
from verireq.store import close, database_path


ROOT = Path(__file__).resolve().parent.parent
DEMO = json.loads((ROOT / "verireq" / "data" / "demosat.json").read_text(encoding="utf-8"))
SITE = "https://verireq.intelligent-design.us"
REPO = "https://github.com/intelligent-design-llc/verireq"
BANNER = "Public DemoSat Sandbox · Research use only · Changes reset on restart"


def _reset_sandbox():
    try:
        from verireq import sandbox
    except ImportError:
        return
    sandbox.reset()


@pytest.fixture
def sandbox_client(monkeypatch):
    monkeypatch.setenv("VERIREQ_SANDBOX", "1")
    monkeypatch.delenv("VERIREQ_DATA_DIR", raising=False)
    _reset_sandbox()
    close()
    with TestClient(app) as client:
        yield client
    close()
    _reset_sandbox()


@pytest.fixture
def default_client(tmp_path, monkeypatch):
    monkeypatch.delenv("VERIREQ_SANDBOX", raising=False)
    monkeypatch.setenv("VERIREQ_DATA_DIR", str(tmp_path / "projects"))
    close()
    with TestClient(app) as client:
        yield client
    close()


def test_default_mode_stays_empty_and_unbannered(default_client):
    listed = default_client.get("/api/projects")
    assert listed.status_code == 200
    assert listed.json()["projects"] == []
    assert listed.json()["current_id"] == ""
    html = default_client.get("/").text
    assert BANNER not in html
    assert 'id="sandbox-banner"' not in html
    config = default_client.get("/api/config").json()
    assert config.get("sandbox") in (None, False)
    assert config["llm"]["enabled"] is False
    assert config["jira"]["enabled"] is False


def test_sandbox_seeds_only_demosat_with_trace_and_procedures(sandbox_client):
    listed = sandbox_client.get("/api/projects").json()
    assert len(listed["projects"]) == 1
    assert listed["projects"][0]["name"] == "DemoSat"
    assert listed["current_id"] == listed["projects"][0]["id"]
    opened = sandbox_client.get(f"/api/projects/{listed['current_id']}").json()
    rows = opened["document"]["rows"]
    ids = {row["id"] for row in rows}
    demo_ids = {row["id"] for row in DEMO["requirements"]}
    assert ids == demo_ids
    assert 40 <= len(rows) <= 60
    assert any(row.get("parent_id") in ids for row in rows)
    assert any(row.get("depends_on") for row in rows)
    eps = next(row for row in rows if row["id"] == "DS-EPS-010")
    assert eps["procedure_id"] == "VP-EPS"
    assert eps["steps"][0]["status"] == "Pass"
    analysis = opened["document"]["analysis"]
    assert analysis["source"] == "DemoSat sample project"
    assert analysis["summary"]["requirements"] == len(rows)
    assert analysis["insight"]["disagreements"] >= 1
    blob = json.dumps(opened)
    assert "LARK-1" not in blob
    db = database_path()
    assert db.is_file()
    assert db.name == "projects.db"
    assert ".verireq" not in str(db)
    assert str(db).startswith("/tmp") or "verireq-sandbox-" in str(db)


def test_sandbox_ignores_a_persistent_data_dir(tmp_path, monkeypatch):
    persistent = tmp_path / "private-projects"
    persistent.mkdir()
    (persistent / "projects.db").write_bytes(b"not-a-real-db")
    monkeypatch.setenv("VERIREQ_SANDBOX", "1")
    monkeypatch.setenv("VERIREQ_DATA_DIR", str(persistent))
    _reset_sandbox()
    close()
    client = TestClient(app)
    listed = client.get("/api/projects").json()
    assert [p["name"] for p in listed["projects"]] == ["DemoSat"]
    db = database_path().resolve()
    assert persistent.resolve() not in db.parents
    assert (persistent / "projects.db").read_bytes() == b"not-a-real-db"
    close()
    _reset_sandbox()


def test_sandbox_banner_and_config_hide_connectors_and_paths(sandbox_client, monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.invalid/v1")
    monkeypatch.setenv("LLM_MODEL", "secret-model")
    monkeypatch.setenv("LLM_API_KEY", "secret-llm-key")
    monkeypatch.setenv("JIRA_BASE_URL", "https://jira.example.invalid")
    monkeypatch.setenv("JIRA_API_TOKEN", "secret-jira-token")
    monkeypatch.setenv("JIRA_PROJECT_KEY", "PRIV")
    monkeypatch.setenv("JIRA_EMAIL", "owner@example.invalid")
    html = sandbox_client.get("/").text
    assert BANNER in html
    assert SITE in html
    assert REPO in html
    assert "Advisory drafts only" in html
    assert 'id="store-note"' in html
    config = sandbox_client.get("/api/config")
    assert config.status_code == 200
    body = config.json()
    dumped = json.dumps(body)
    assert body["sandbox"] is True
    assert body["llm"]["enabled"] is False
    assert body["jira"]["enabled"] is False
    assert body["llm"].get("base_url") in ("", None)
    assert body["jira"].get("base_url") in ("", None)
    assert "secret-llm-key" not in dumped
    assert "secret-jira-token" not in dumped
    assert "llm.example.invalid" not in dumped
    assert "jira.example.invalid" not in dumped
    assert "owner@example.invalid" not in dumped
    assert "/tmp" not in dumped
    assert "verireq-sandbox-" not in dumped
    assert str(database_path()) not in dumped


def test_sandbox_blocks_live_jira_and_llm_even_when_configured(sandbox_client, monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.invalid/v1")
    monkeypatch.setenv("LLM_MODEL", "secret-model")
    monkeypatch.setenv("JIRA_BASE_URL", "https://jira.example.invalid")
    monkeypatch.setenv("JIRA_API_TOKEN", "secret-jira-token")
    monkeypatch.setenv("JIRA_PROJECT_KEY", "PRIV")
    monkeypatch.setenv("JIRA_EMAIL", "owner@example.invalid")

    def boom(*_args, **_kwargs):
        raise AssertionError("sandbox must not open an outbound connector")

    monkeypatch.setattr("verireq.jira_connector.test_connection", boom)
    monkeypatch.setattr("verireq.jira_connector.push_requirements", boom)
    monkeypatch.setattr("verireq.jira_connector.pull_statuses", boom)
    monkeypatch.setattr("verireq.llm.refine", boom)

    demo = sandbox_client.get("/api/demo").json()
    for path, payload in (
        ("/api/jira/test", None),
        ("/api/jira/push", demo),
        ("/api/jira/pull", {"keys": ["PRIV-1"]}),
        ("/api/llm", demo),
    ):
        response = sandbox_client.post(path, json=payload) if payload is not None else sandbox_client.post(path)
        assert response.status_code in {400, 403}, path
        detail = str(response.json().get("detail") or "")
        assert "sandbox" in detail.lower()
        assert "secret-jira-token" not in response.text
        assert "jira.example.invalid" not in response.text


def test_hosted_entrypoint_forces_sandbox_and_seeds_demosat(monkeypatch):
    monkeypatch.delenv("VERIREQ_SANDBOX", raising=False)
    monkeypatch.delenv("VERIREQ_DATA_DIR", raising=False)
    _reset_sandbox()
    close()
    from verireq.hosted import app as hosted_app
    from verireq.sandbox import enabled

    assert enabled() is True
    with TestClient(hosted_app) as client:
        config = client.get("/api/config").json()
        assert config["sandbox"] is True
        listed = client.get("/api/projects").json()
        assert [project["name"] for project in listed["projects"]] == ["DemoSat"]
        html = client.get("/").text
        assert BANNER in html
    close()
    _reset_sandbox()


def test_vercel_entrypoint_points_at_hosted_sandbox():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'entrypoint = "verireq.hosted:app"' in text
    assert "tests.test_demo:app" not in text


def test_sandbox_modules_and_exports_still_work(sandbox_client):
    demo = sandbox_client.get("/api/demo")
    assert demo.status_code == 200
    body = demo.json()
    assert body["summary"]["requirements"] >= 40
    analysed = sandbox_client.post("/api/analyze", json={"profile": "nasa", "requirements": DEMO["requirements"]})
    assert analysed.status_code == 200
    assert analysed.json()["summary"]["findings"] >= 1
    layout = sandbox_client.post("/api/trace/layout", json={
        "nodes": [{"id": row["id"]} for row in body["requirements"]],
        "edges": [],
    })
    assert layout.status_code == 200
    workbook = sandbox_client.post("/api/export", json=body)
    assert workbook.status_code == 200 and workbook.content[:2] == b"PK"
    reqif = sandbox_client.post("/api/reqif", json=body)
    assert reqif.status_code == 200
    profiles = sandbox_client.get("/api/profiles")
    assert profiles.status_code == 200
    library = sandbox_client.get("/api/library", params={"q": "shall"})
    assert library.status_code == 200
