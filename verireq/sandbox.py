"""Public DemoSat sandbox.

When VERIREQ_SANDBOX is set, the process uses a fresh temporary SQLite
directory, seeds only the built-in DemoSat project, and refuses outbound
connector calls. Default (non-sandbox) behaviour is unchanged.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
from pathlib import Path

_TRUE = {"1", "true", "yes", "on"}
_lock = threading.RLock()
_dir: Path | None = None

BANNER_TEXT = "Public DemoSat Sandbox · Research use only · Changes reset on restart"
OUTBOUND_DETAIL = "Outbound connectors are disabled in the public DemoSat sandbox."


def enabled() -> bool:
    return os.environ.get("VERIREQ_SANDBOX", "").strip().lower() in _TRUE


def data_dir() -> Path:
    """Return the process-lifetime temporary directory used by the sandbox."""
    global _dir
    with _lock:
        if _dir is None:
            _dir = Path(tempfile.mkdtemp(prefix="verireq-sandbox-")).resolve()
        return _dir


def reset() -> None:
    """Drop the temporary directory. Tests use this between cases."""
    global _dir
    with _lock:
        if _dir is not None:
            shutil.rmtree(_dir, ignore_errors=True)
        _dir = None


def seed_if_empty() -> None:
    """Insert the built-in DemoSat project when the sandbox database is empty."""
    from .core import analyse, requirements_from_mappings
    from .store import create_project, list_projects

    with _lock:
        listed = list_projects()
        if listed.get("projects"):
            return
        payload = json.loads((Path(__file__).parent / "data" / "demosat.json").read_text(encoding="utf-8"))
        reqs = requirements_from_mappings(payload["requirements"])
        analysis = analyse(
            reqs,
            payload.get("source") or "DemoSat sample project",
            payload.get("profile") or None,
        )
        create_project(
            "DemoSat",
            {
                "profile_id": analysis["profile"]["id"],
                "rows": analysis["requirements"],
                "analysis": analysis,
            },
        )
