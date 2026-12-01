"""Local project database: save, open, rename, delete, and a few hostile inputs."""
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from verireq.app import app
from verireq.limits import MAX_REQUIREMENTS
from verireq.store import StoreError, close, create_project, database_path, save_project


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("VERIREQ_DATA_DIR", str(tmp_path / "projects"))
    close()
    with TestClient(app) as test_client:
        yield test_client
    close()


def _doc(text="The bus shall provide 5 V."):
    return {
        "profile_id": "nasa",
        "rows": [{"id": "SYS-010", "text": text, "parent_id": "", "depends_on": []}],
        "analysis": None,
    }


def test_save_as_open_rename_autosave_and_delete(client):
    created = client.post("/api/projects", json={"name": "DemoSat", "document": _doc()})
    assert created.status_code == 200, created.text
    body = created.json()
    assert len(body["id"]) == 32
    assert body["requirement_count"] == 1

    listed = client.get("/api/projects").json()
    assert listed["current_id"] == body["id"]
    assert listed["projects"][0]["name"] == "DemoSat"

    opened = client.get(f"/api/projects/{body['id']}")
    assert opened.status_code == 200
    assert opened.json()["document"]["rows"][0]["text"].startswith("The bus")

    saved = client.put(
        f"/api/projects/{body['id']}",
        json={"updated_at": body["updated_at"], "document": _doc("The radio shall transmit.")},
    )
    assert saved.status_code == 200
    assert saved.json()["updated_at"] != body["updated_at"]

    renamed = client.post(f"/api/projects/{body['id']}/rename", json={"name": "Radio set"})
    assert renamed.status_code == 200
    assert client.get("/api/projects").json()["projects"][0]["name"] == "Radio set"

    conflict = client.put(
        f"/api/projects/{body['id']}",
        json={"updated_at": body["updated_at"], "document": _doc()},
    )
    assert conflict.status_code == 409

    deleted = client.delete(f"/api/projects/{body['id']}")
    assert deleted.status_code == 200
    assert client.get(f"/api/projects/{body['id']}").status_code == 404
    assert client.get("/api/projects").json()["current_id"] == ""


def test_names_and_ids_cannot_escape_the_data_directory(client, tmp_path):
    assert client.get("/api/projects").status_code == 200
    bad_name = client.post("/api/projects", json={"name": "../../etc/passwd", "document": _doc()})
    assert bad_name.status_code == 400
    slash = client.post("/api/projects", json={"name": "a/b", "document": _doc()})
    assert slash.status_code == 400

    missing = client.get("/api/projects/..%2F..%2Fetc%2Fpasswd")
    assert missing.status_code == 404
    dotted = client.get("/api/projects/" + ("../" * 4) + "etc/passwd")
    assert dotted.status_code == 404

    db = database_path()
    assert db.parent == (tmp_path / "projects").resolve()
    assert db.name == "projects.db"
    assert db.is_file()
    extra = [p.name for p in db.parent.iterdir()]
    assert set(extra) <= {"projects.db", "projects.db-wal", "projects.db-shm"}
    assert not (tmp_path / "etc").exists()


def test_rejects_oversized_sets_and_bad_documents(client):
    huge = {"profile_id": "nasa", "rows": [{"id": "A", "text": "The bus shall work."}] * (MAX_REQUIREMENTS + 1), "analysis": None}
    assert client.post("/api/projects", json={"name": "Too big", "document": huge}).status_code == 413
    assert client.post("/api/projects", json={"name": "Bad", "document": ["nope"]}).status_code == 400
    assert client.post("/api/projects", json={"name": "Bad profile", "document": {**_doc(), "profile_id": "../x"}}).status_code == 400
    nested = {"profile_id": "nasa", "rows": [], "analysis": None}
    cursor = nested
    for _ in range(40):
        cursor["analysis"] = {"requirements": [], "child": {}}
        cursor = cursor["analysis"]["child"]
    assert client.post("/api/projects", json={"name": "Deep", "document": nested}).status_code == 400


def test_concurrent_saves_one_conflict(tmp_path, monkeypatch):
    monkeypatch.setenv("VERIREQ_DATA_DIR", str(tmp_path))
    close()
    created = create_project("Set", _doc())
    barrier = threading.Barrier(2)
    results = []

    def worker(text):
        barrier.wait()
        try:
            save_project(created["id"], _doc(text), created["updated_at"])
            results.append(200)
        except StoreError as exc:
            results.append(exc.status)

    threads = [threading.Thread(target=worker, args=(f"The bus shall provide {n} V.",)) for n in (5, 6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    close()
    assert sorted(results) == [200, 409]


def test_ui_offers_save_and_a_saved_indicator():
    html = (Path(__file__).resolve().parent.parent / "verireq" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="project-saveas"' in html
    assert 'id="save-state"' in html
    assert "Not saved yet" in html
    assert "local database" in html
