"""Local project database.

Projects live in one SQLite file under VERIREQ_DATA_DIR (default: .verireq
in the working directory). The file name is fixed. Request fields never
become part of a filesystem path. Nothing here opens a network connection.

When VERIREQ_SANDBOX is set, the database is a fresh temporary file seeded
with the built-in DemoSat project. VERIREQ_DATA_DIR is ignored in that mode
so a public process cannot open a private project store.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .closure import refresh_rows, summarize
from .limits import MAX_REQUIREMENTS, MAX_UPLOAD_BYTES
from .procedures import canonicalize_row

_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_PROFILE_RE = re.compile(r"^[A-Za-z0-9_-]{0,40}$")
_DB_NAME = "projects.db"

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None
_dir: Path | None = None


class StoreError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def close() -> None:
    """Drop the cached connection. Tests use this when the data directory changes."""
    global _conn, _dir
    with _lock:
        if _conn is not None:
            _conn.close()
        _conn = None
        _dir = None


def data_dir() -> Path:
    from .sandbox import data_dir as sandbox_data_dir
    from .sandbox import enabled as sandbox_enabled

    if sandbox_enabled():
        return sandbox_data_dir()
    raw = os.environ.get("VERIREQ_DATA_DIR", "").strip()
    if "\x00" in raw:
        raise StoreError("VERIREQ_DATA_DIR is not a usable path.")
    path = Path(raw).expanduser() if raw else Path.cwd() / ".verireq"
    try:
        resolved = path.resolve()
    except OSError as exc:
        raise StoreError("VERIREQ_DATA_DIR is not a usable path.") from exc
    if resolved.exists() and not resolved.is_dir():
        raise StoreError("VERIREQ_DATA_DIR must be a directory.")
    return resolved


def database_path() -> Path:
    directory = data_dir()
    db = (directory / _DB_NAME).resolve()
    if db.parent != directory:
        raise StoreError("Refusing to place the database outside the data directory.")
    if db.is_symlink():
        raise StoreError("Refusing to use a symlinked database file.")
    return db


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _connect() -> sqlite3.Connection:
    global _conn, _dir
    directory = data_dir()
    with _lock:
        if _conn is not None and _dir == directory:
            return _conn
        if _conn is not None:
            _conn.close()
            _conn = None
        directory.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
        db = database_path()
        conn = sqlite3.connect(db, check_same_thread=False, isolation_level=None, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                document TEXT NOT NULL,
                requirement_count INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        try:
            os.chmod(db, 0o600)
        except OSError:
            pass
        _conn = conn
        _dir = directory
    from .sandbox import enabled as sandbox_enabled
    from .sandbox import seed_if_empty

    if sandbox_enabled():
        seed_if_empty()
    return _conn


def _txn(fn):
    conn = _connect()
    with _lock:
        conn.execute("BEGIN IMMEDIATE")
        try:
            result = fn(conn)
            conn.execute("COMMIT")
            return result
        except Exception:
            conn.execute("ROLLBACK")
            raise


def _clean_name(name: str) -> str:
    text = str(name or "").strip()
    if not text or len(text) > 120:
        raise StoreError("Give the project a name of 1 to 120 characters.")
    if any(ch in text for ch in "/\\\x00") or ".." in text:
        raise StoreError("Project name cannot include a path.")
    if any(ord(ch) < 32 for ch in text):
        raise StoreError("Project name cannot include control characters.")
    return text


def _check_id(project_id: str) -> str:
    text = str(project_id or "").strip().lower()
    if not _ID_RE.fullmatch(text):
        raise StoreError("Unknown project.", 404)
    return text


def _requirement_count(document: dict) -> int:
    rows = document.get("rows")
    analysis = document.get("analysis")
    count = len(rows) if isinstance(rows, list) else 0
    if isinstance(analysis, dict) and isinstance(analysis.get("requirements"), list):
        count = max(count, len(analysis["requirements"]))
    if count > MAX_REQUIREMENTS:
        raise StoreError(f"A project can hold at most {MAX_REQUIREMENTS} requirements.", 413)
    return count


def _clean_document(document) -> dict:
    if not isinstance(document, dict):
        raise StoreError("Project document must be an object.")
    profile_id = str(document.get("profile_id") or "")
    if not _PROFILE_RE.fullmatch(profile_id):
        raise StoreError("Profile id is not valid.")
    rows = document.get("rows") if isinstance(document.get("rows"), list) else []
    if len(rows) > MAX_REQUIREMENTS:
        raise StoreError(f"A project can hold at most {MAX_REQUIREMENTS} requirements.", 413)
    rows = [canonicalize_row(dict(row)) if isinstance(row, dict) else row for row in rows]
    analysis = document.get("analysis") if isinstance(document.get("analysis"), dict) else None
    if isinstance(analysis, dict):
        analysis = dict(analysis)
        reqs = analysis.get("requirements") if isinstance(analysis.get("requirements"), list) else None
        if reqs is not None:
            analysis["requirements"] = [
                canonicalize_row(dict(row)) if isinstance(row, dict) else row for row in reqs
            ]
            refresh_rows(analysis["requirements"])
            summary = dict(analysis.get("summary") or {})
            summary["closure"] = summarize(analysis["requirements"])
            analysis["summary"] = summary
        elif rows:
            refresh_rows(rows)
    cleaned = {"profile_id": profile_id, "rows": rows, "analysis": analysis}
    _requirement_count(cleaned)
    _reject_deep(cleaned, 24)
    try:
        raw = json.dumps(cleaned, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise StoreError("Project document must be JSON.") from exc
    if len(raw) > MAX_UPLOAD_BYTES:
        raise StoreError("Project is too large (15 MB max).", 413)
    return cleaned


def _reject_deep(value, limit: int) -> None:
    if limit < 0:
        raise StoreError("Project document is nested too deeply.")
    if isinstance(value, dict):
        for item in value.values():
            _reject_deep(item, limit - 1)
    elif isinstance(value, list):
        for item in value:
            _reject_deep(item, limit - 1)


def _row_summary(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "requirement_count": row["requirement_count"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _set_current(conn: sqlite3.Connection, project_id: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES('current_id', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (project_id,),
    )


def _current(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT value FROM meta WHERE key = 'current_id'").fetchone()
    return row["value"] if row else ""


def list_projects() -> dict:
    def op(conn):
        rows = conn.execute(
            "SELECT id, name, requirement_count, created_at, updated_at FROM projects ORDER BY updated_at DESC"
        ).fetchall()
        return {"projects": [_row_summary(row) for row in rows], "current_id": _current(conn)}

    return _txn(op)


def create_project(name: str, document) -> dict:
    project_id = uuid.uuid4().hex
    clean_name = _clean_name(name)
    payload = _clean_document(document)
    stamp = _stamp()

    def op(conn):
        conn.execute(
            "INSERT INTO projects(id, name, document, requirement_count, created_at, updated_at) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (project_id, clean_name, json.dumps(payload, separators=(",", ":")), _requirement_count(payload), stamp, stamp),
        )
        _set_current(conn, project_id)
        return {
            "id": project_id,
            "name": clean_name,
            "requirement_count": _requirement_count(payload),
            "created_at": stamp,
            "updated_at": stamp,
        }

    return _txn(op)


def get_project(project_id: str) -> dict:
    project_id = _check_id(project_id)

    def op(conn):
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            raise StoreError("Unknown project.", 404)
        _set_current(conn, project_id)
        body = dict(_row_summary(row))
        body["document"] = json.loads(row["document"])
        return body

    return _txn(op)


def save_project(project_id: str, document, expected_updated_at: str | None = None, name: str | None = None) -> dict:
    project_id = _check_id(project_id)
    payload = _clean_document(document)
    new_name = _clean_name(name) if name is not None else None
    stamp = _stamp()

    def op(conn):
        row = conn.execute("SELECT name, updated_at FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            raise StoreError("Unknown project.", 404)
        if expected_updated_at and row["updated_at"] != expected_updated_at:
            raise StoreError("This project was saved somewhere else. Open it again, then save.", 409)
        stored_name = new_name or row["name"]
        conn.execute(
            "UPDATE projects SET name = ?, document = ?, requirement_count = ?, updated_at = ? WHERE id = ?",
            (stored_name, json.dumps(payload, separators=(",", ":")), _requirement_count(payload), stamp, project_id),
        )
        _set_current(conn, project_id)
        return {
            "id": project_id,
            "name": stored_name,
            "requirement_count": _requirement_count(payload),
            "updated_at": stamp,
        }

    return _txn(op)


def rename_project(project_id: str, name: str) -> dict:
    project_id = _check_id(project_id)
    clean_name = _clean_name(name)
    stamp = _stamp()

    def op(conn):
        row = conn.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            raise StoreError("Unknown project.", 404)
        conn.execute("UPDATE projects SET name = ?, updated_at = ? WHERE id = ?", (clean_name, stamp, project_id))
        _set_current(conn, project_id)
        return {"id": project_id, "name": clean_name, "updated_at": stamp}

    return _txn(op)


def delete_project(project_id: str) -> dict:
    project_id = _check_id(project_id)

    def op(conn):
        cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        if cur.rowcount == 0:
            raise StoreError("Unknown project.", 404)
        if _current(conn) == project_id:
            nxt = conn.execute("SELECT id FROM projects ORDER BY updated_at DESC LIMIT 1").fetchone()
            if nxt:
                _set_current(conn, nxt["id"])
            else:
                conn.execute("DELETE FROM meta WHERE key = 'current_id'")
        return {"deleted": project_id, "current_id": _current(conn)}

    return _txn(op)
