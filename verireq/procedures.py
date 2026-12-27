"""Verification procedures stored on each requirement.

The short evidence string stays. Steps, evidence entries, and the blocked
reason sit beside it. Unknown keys on an imported row are kept so a later
check does not throw them away.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Iterable, List, Optional

from .closure import closure_state
from .limits import MAX_EVIDENCE_ENTRIES, MAX_ID_CHARS, MAX_STEPS, MAX_TEXT_CHARS

STEP_STATUSES = ("Not run", "Pass", "Fail", "Blocked", "N/A")
_STEP_FIELDS = ("number", "action", "expected_result", "actual_result", "status", "note")
_EVIDENCE_FIELDS = ("evidence_id", "description", "link", "date")
_FIRST_CLASS = (
    "procedure_id",
    "verification_level",
    "environment",
    "prerequisites",
    "pass_criteria",
    "blocked_reason",
    "steps",
    "evidence_entries",
)

# ReqIF attribute names. Plain strings under any other name are kept too.
PROC_ID = "Procedure ID"
LEVEL = "Verification Level"
ENVIRONMENT = "Environment"
PREREQUISITES = "Prerequisites"
PASS_CRITERIA = "Pass Criteria"
BLOCKED_REASON = "Blocked Reason"
STEPS = "Procedure Steps"
EVIDENCE_ENTRIES = "Evidence Entries"
EVIDENCE = "Evidence"


def clean_steps(raw) -> List[dict]:
    if not isinstance(raw, list):
        return []
    out = []
    for index, item in enumerate(raw[:MAX_STEPS], 1):
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "Not run").strip()
        if status not in STEP_STATUSES:
            status = "Not run"
        try:
            number = int(item.get("number") or index)
        except (TypeError, ValueError):
            number = index
        out.append({
            "number": number,
            "action": _clip(item.get("action"), 2000),
            "expected_result": _clip(item.get("expected_result"), 2000),
            "actual_result": _clip(item.get("actual_result"), 2000),
            "status": status,
            "note": _clip(item.get("note"), 1000),
        })
    return out


def clean_evidence_entries(raw) -> List[dict]:
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw[:MAX_EVIDENCE_ENTRIES]:
        if not isinstance(item, dict):
            continue
        evidence_id = _clip(item.get("evidence_id"), MAX_ID_CHARS)
        description = _clip(item.get("description"), 500)
        link = _clip(item.get("link"), 500)
        date = _clip(item.get("date"), 20)
        if not any((evidence_id, description, link, date)):
            continue
        out.append({
            "evidence_id": evidence_id,
            "description": description,
            "link": link,
            "date": date,
        })
    return out


def suggested_evidence_id(procedure_id: str, req_id: str, when: Optional[datetime] = None) -> str:
    """Return ``EV-<procedure>-<requirement>-<YYYYMMDD>``.

    Procedure and requirement tokens keep letters, digits, and hyphens.
    Other characters become a hyphen, so ``VP-04`` stays ``VP-04`` and the
    suggested id is ``EV-VP-04-SYS-010-20261204``, not ``EV-VP04-...``.
    """
    day = (when or datetime.now(timezone.utc)).strftime("%Y%m%d")
    proc = _token(procedure_id) or "PROC"
    rid = _token(req_id) or "REQ"
    return f"EV-{proc}-{rid}-{day}"


def encode_steps(steps: Iterable[dict]) -> str:
    lines = []
    for step in clean_steps(list(steps)):
        lines.append(" | ".join([
            str(step["number"]),
            _bar(step["action"]),
            _bar(step["expected_result"]),
            _bar(step["actual_result"]),
            step["status"],
            _bar(step["note"]),
        ]))
    return "\n".join(lines)


def decode_steps(raw: str) -> List[dict]:
    steps = []
    for line in (raw or "").splitlines():
        if not line.strip():
            continue
        bits = [part.strip() for part in line.split("|")]
        while len(bits) < 6:
            bits.append("")
        steps.append({
            "number": bits[0],
            "action": bits[1],
            "expected_result": bits[2],
            "actual_result": bits[3],
            "status": bits[4],
            "note": bits[5],
        })
    return clean_steps(steps)


def encode_evidence_entries(entries: Iterable[dict]) -> str:
    lines = []
    for entry in clean_evidence_entries(list(entries)):
        lines.append(" | ".join([
            _bar(entry["evidence_id"]),
            _bar(entry["description"]),
            _bar(entry["link"]),
            _bar(entry["date"]),
        ]))
    return "\n".join(lines)


def decode_evidence_entries(raw: str) -> List[dict]:
    entries = []
    for line in (raw or "").splitlines():
        if not line.strip():
            continue
        bits = [part.strip() for part in line.split("|")]
        while len(bits) < 4:
            bits.append("")
        entries.append({
            "evidence_id": bits[0],
            "description": bits[1],
            "link": bits[2],
            "date": bits[3],
        })
    return clean_evidence_entries(entries)


def template_for(profile, method: str) -> dict:
    """Return a copy of the profile template for this method, or an empty procedure."""
    templates = {}
    if profile is not None:
        templates = getattr(profile, "procedure_templates", None) or {}
        if not templates and isinstance(getattr(profile, "data", None), dict):
            templates = profile.data.get("procedure_templates") or {}
    raw = templates.get(method) if isinstance(templates, dict) else None
    if not isinstance(raw, dict):
        return empty_procedure()
    steps = []
    for index, step in enumerate(raw.get("steps") or [], 1):
        if isinstance(step, dict):
            steps.append({
                "number": index,
                "action": step.get("action") or "",
                "expected_result": step.get("expected_result") or "",
                "actual_result": "",
                "status": "Not run",
                "note": "",
            })
    return {
        "verification_level": str(raw.get("verification_level") or ""),
        "environment": str(raw.get("environment") or ""),
        "prerequisites": str(raw.get("prerequisites") or ""),
        "pass_criteria": str(raw.get("pass_criteria") or ""),
        "steps": clean_steps(steps),
    }


def empty_procedure() -> dict:
    return {
        "verification_level": "",
        "environment": "",
        "prerequisites": "",
        "pass_criteria": "",
        "steps": [],
    }


def canonicalize_row(row: dict) -> dict:
    """Keep first-class procedure fields and drop a legacy nested ``procedure`` dict."""
    if not isinstance(row, dict):
        return row
    nested = row.pop("procedure", None)
    if isinstance(nested, dict):
        for key in _FIRST_CLASS:
            if key in {"steps", "evidence_entries"}:
                if not row.get(key) and nested.get(key):
                    row[key] = nested[key]
            elif not str(row.get(key) or "").strip() and nested.get(key) not in (None, ""):
                row[key] = nested[key]
        if nested.get("verification_status") and not str(row.get("verification_status") or "").strip():
            row["verification_status"] = nested.get("verification_status")
    if "steps" in row:
        row["steps"] = clean_steps(row.get("steps"))
    if "evidence_entries" in row:
        row["evidence_entries"] = clean_evidence_entries(row.get("evidence_entries"))
    if "evidence" not in row or row.get("evidence") is None:
        row["evidence"] = ""
    row["closure"] = closure_state(row.get("verification_status") or "Not started", row.get("evidence") or "")
    return row


def apply_import(requirements: List[dict], procedures: List[dict]) -> dict:
    """Merge a procedure set onto requirement rows, matched by id.

    A procedure may name ``applies_to`` (requirement ids) or a single
    ``requirement_id``. Valid rows are updated. Unknown ids are returned in
    ``unmatched`` and ``warnings``. Suggested evidence ids stay on
    ``evidence_entries`` and do not fill the short ``evidence`` field.
    """
    rows = [canonicalize_row(dict(row)) for row in requirements if isinstance(row, dict)]
    by_id = {}
    for row in rows:
        rid = str(row.get("id") or "").strip()
        if rid:
            by_id[rid] = row
    unmatched: List[str] = []
    warnings: List[str] = []
    applied = 0
    seen_unmatched = set()
    for proc in procedures or []:
        if not isinstance(proc, dict):
            warnings.append("Skipped a procedure entry that was not an object.")
            continue
        canonicalize_row(proc)
        targets = proc.get("applies_to") or proc.get("requirement_ids") or []
        if isinstance(targets, str):
            targets = [targets]
        single = str(proc.get("requirement_id") or "").strip()
        if single:
            targets = list(targets) + [single]
        cleaned_targets = []
        for rid in targets:
            token = str(rid).strip()
            if token and token not in cleaned_targets:
                cleaned_targets.append(token)
        if not cleaned_targets:
            label = _clip(proc.get("procedure_id"), MAX_ID_CHARS) or "unnamed procedure"
            warnings.append(f"{label} did not name a requirement id.")
            continue
        payload = {
            "procedure_id": _clip(proc.get("procedure_id"), MAX_ID_CHARS),
            "verification_level": _clip(proc.get("verification_level"), 80),
            "environment": _clip(proc.get("environment"), 500),
            "prerequisites": _clip(proc.get("prerequisites"), MAX_TEXT_CHARS),
            "pass_criteria": _clip(proc.get("pass_criteria"), MAX_TEXT_CHARS),
            "blocked_reason": _clip(proc.get("blocked_reason"), 500),
            "steps": clean_steps(proc.get("steps")),
            "evidence_entries": clean_evidence_entries(proc.get("evidence_entries") or proc.get("evidence")),
        }
        if isinstance(proc.get("verification_status"), str) and proc.get("verification_status"):
            payload["verification_status"] = _clip(proc.get("verification_status"), 40)
        for rid in cleaned_targets:
            row = by_id.get(rid)
            if row is None:
                if rid not in seen_unmatched:
                    unmatched.append(rid)
                    seen_unmatched.add(rid)
                    warnings.append(f"{rid} is not in this project.")
                continue
            row.update(payload)
            canonicalize_row(row)
            applied += 1
    for row in rows:
        canonicalize_row(row)
    return {
        "requirements": rows,
        "unmatched": unmatched,
        "warnings": warnings,
        "applied": applied,
    }


def all_steps_passed(steps: List[dict]) -> bool:
    cleaned = clean_steps(steps)
    if not cleaned:
        return False
    if any(step["status"] == "Fail" or step["status"] == "Blocked" or step["status"] == "Not run" for step in cleaned):
        return False
    return any(step["status"] == "Pass" for step in cleaned)


def _clip(value, limit: int) -> str:
    return str(value or "").replace("\x00", "").strip()[:limit]


def _bar(value: str) -> str:
    return str(value or "").replace("|", "/").replace("\n", " ").strip()


def _token(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", str(value or "")).strip("-")[:40]
