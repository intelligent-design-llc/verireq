"""FastAPI app: single-page UI + JSON API.

Uploads are analysed in memory. A saved project is written only to the local
SQLite file under VERIREQ_DATA_DIR. The Jira connector is optional and stays
off until its environment variables are set. Xray and ReqIF interchange are
local files; they do not call a vendor service.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import re

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from . import __version__
from . import llm
from . import sandbox
from .brand import IMAGE_NAME, PRODUCT_NAME, REPO_URL, SITE_URL, public_brand
from .core import analyse, requirements_from_mappings
from .export import to_xlsx
from .extract import ExtractionError, extract, requirement_from_mapping, requirements_from_text
from .layout import layered_layout
from .limits import MAX_ID_CHARS, MAX_JIRA_BATCH, MAX_REQUIREMENTS, MAX_UPLOAD_BYTES
from .jira_connector import JiraError, config as jira_config, pull_statuses, push_requirements, test_connection
from .library import suggest
from .models import Requirement
from .closure import summarize
from .procedures import apply_import
from .profiles import ProfileError, get_registry, resolve_profile
from .semantic import public_status as embedding_status
from .reqif import dumps as reqif_dumps
from .store import StoreError
from .store import create_project, delete_project, get_project, list_projects, rename_project, save_project
from .xray_connector import export_execution, export_junit, import_results

STATIC = Path(__file__).parent / "static"
DEMO_PATH = Path(__file__).parent / "data" / "demosat.json"
MAX_BYTES = MAX_UPLOAD_BYTES
_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")

app = FastAPI(title=f"{PRODUCT_NAME}", version=__version__)


@app.middleware("http")
async def limit_request_body(request: Request, call_next):
    body = await request.body()
    if len(body) > MAX_BYTES:
        return JSONResponse({"detail": "Request too large (15 MB max)."}, status_code=413)
    return await call_next(request)

_TOKENS = None


def _tokens() -> dict:
    brand = public_brand()
    return {
        "__PRODUCT_NAME__": brand["product_name"],
        "__WORDMARK_LEAD__": brand["wordmark_lead"],
        "__WORDMARK_TAIL__": brand["wordmark_tail"],
        "__TAGLINE__": brand["tagline"],
        "__TAGLINE_SECOND__": brand["tagline_second"],
        "__VENDOR_LINE__": brand["vendor_line"],
    }


def _esc(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


@app.get("/")
def index():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for key, value in _tokens().items():
        html = html.replace(key, _esc(value))
    if sandbox.enabled():
        banner = (
            '<p class="banner sandbox-banner" role="status" id="sandbox-banner">'
            f"{_esc(sandbox.BANNER_TEXT)}. "
            f'<a href="{_esc(SITE_URL)}">verireq.intelligent-design.us</a> · '
            f'<a href="{_esc(REPO_URL)}">github.com/intelligent-design-llc/verireq</a>'
            "</p>\n"
        )
        html = html.replace(
            '<p class="banner" role="status" id="banner">',
            banner + '<p class="banner" role="status" id="banner">',
            1,
        )
    return HTMLResponse(html)


@app.get("/mark.svg")
def mark():
    return FileResponse(STATIC / "mark.svg", media_type="image/svg+xml")


_FONT_FILES = {
    "FunnelDisplay.woff2": "font/woff2",
    "HostGrotesk.woff2": "font/woff2",
}


@app.get("/fonts/{name}")
def font_file(name: str):
    media = _FONT_FILES.get(name)
    path = STATIC / "fonts" / name
    if media is None or not path.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(path, media_type=media)


@app.get("/api/config")
def get_config():
    c = llm.config()
    jira = jira_config()
    payload = {
        "version": __version__,
        "brand": public_brand(),
        "default_profile": get_registry().default.id,
        "llm": {"enabled": c["enabled"], "base_url": c["base_url"], "model": c["model"]},
        "jira": {"enabled": jira["enabled"], "base_url": jira["base_url"], "project": jira["project"],
                 "issue_type": jira["issue_type"]},
        "xray": {"enabled": False, "file_exchange": True},
        "reqif": {"enabled": True},
        "storage": {"local": True},
        "embeddings": embedding_status(),
    }
    if sandbox.enabled():
        payload["sandbox"] = True
        payload["llm"] = {"enabled": False, "base_url": "", "model": ""}
        payload["jira"] = {
            "enabled": False,
            "base_url": "",
            "project": "",
            "issue_type": jira["issue_type"],
        }
        payload["storage"] = {"local": True, "ephemeral": True}
        payload["embeddings"] = {"enabled": False, "configured": False, "model": ""}
    return payload


@app.get("/api/profiles")
def list_profiles():
    reg = get_registry()
    return {"default": reg.default.id, "profiles": reg.public_list()}


def _download_name(name: str) -> str:
    cleaned = _NAME_RE.sub("-", name).strip(".-")
    return cleaned or "download"


@app.get("/api/projects")
def projects_list():
    return _store_call(list_projects)


@app.post("/api/projects")
async def projects_create(request: Request):
    body = await request.json()
    name = body.get("name") if isinstance(body, dict) else None
    document = body.get("document") if isinstance(body, dict) else None
    return _store_call(create_project, name, document)


@app.get("/api/projects/{project_id}")
def projects_open(project_id: str):
    return _store_call(get_project, project_id)


@app.put("/api/projects/{project_id}")
async def projects_save(project_id: str, request: Request):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400, "Project document must be an object.")
    return _store_call(
        save_project,
        project_id,
        body.get("document"),
        str(body.get("updated_at") or "") or None,
        body.get("name") if "name" in body else None,
    )


@app.post("/api/projects/{project_id}/rename")
async def projects_rename(project_id: str, request: Request):
    body = await request.json()
    name = body.get("name") if isinstance(body, dict) else None
    return _store_call(rename_project, project_id, name)


@app.delete("/api/projects/{project_id}")
def projects_delete(project_id: str):
    return _store_call(delete_project, project_id)


@app.post("/api/trace/layout")
async def trace_layout(request: Request):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400, "Layout request must be an object.")
    nodes = body.get("nodes") or []
    edges = body.get("edges") or []
    if not isinstance(nodes, list) or not isinstance(edges, list):
        raise HTTPException(400, "Nodes and edges must be lists.")
    if len(nodes) > MAX_REQUIREMENTS or len(edges) > MAX_REQUIREMENTS * 4:
        raise HTTPException(413, "That graph is too large to lay out.")
    ids = []
    for node in nodes:
        if isinstance(node, dict):
            ids.append(str(node.get("id") or "")[:MAX_ID_CHARS])
        else:
            ids.append(str(node)[:MAX_ID_CHARS])
    clean = []
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        kind = edge.get("kind") if edge.get("kind") in {"parent", "depends"} else "depends"
        clean.append({
            "from": str(edge.get("from") or "")[:MAX_ID_CHARS],
            "to": str(edge.get("to") or "")[:MAX_ID_CHARS],
            "kind": kind,
        })
    max_rank = body.get("max_rank", None)
    if max_rank is not None:
        if isinstance(max_rank, bool) or (isinstance(max_rank, float) and not max_rank.is_integer()):
            raise HTTPException(400, "max_rank must be a whole number.")
        try:
            max_rank = int(max_rank)
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, "max_rank must be a whole number.") from exc
        if max_rank < 0 or max_rank > MAX_REQUIREMENTS:
            raise HTTPException(400, "max_rank is out of range.")
    return layered_layout(ids, clean, max_rank=max_rank)


def _store_call(fn, *args):
    try:
        return fn(*args)
    except StoreError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


def _guard_sandbox_outbound() -> None:
    if sandbox.enabled():
        raise HTTPException(403, sandbox.OUTBOUND_DETAIL)


@app.get("/api/demo")
def demo_project():
    """Analysed fictional DemoSat set. No network call; the file ships with the package."""
    payload = json.loads(DEMO_PATH.read_text(encoding="utf-8"))
    reqs = requirements_from_mappings(payload["requirements"])
    if len(reqs) > MAX_REQUIREMENTS:
        raise HTTPException(422, "Demo set is larger than the analyser accepts.")
    return analyse(reqs, payload.get("source") or "DemoSat", payload.get("profile") or None)


@app.get("/api/library")
def library(q: str = ""):
    return {"suggestions": suggest(q)}


@app.post("/api/analyze")
async def analyze(request: Request):
    try:
        reqs, source, profile_id = await _read_requirements(request)
        profile = resolve_profile(profile_id)
    except ProfileError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ExtractionError as exc:
        raise HTTPException(422, str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    if not reqs:
        raise HTTPException(422, "No requirements found. Requirements need an ID (for example SYS-010) or a binding "
                                  "'shall' statement, or a table with an ID and a requirement text column.")
    return analyse(reqs, source, profile)


@app.post("/api/llm")
async def llm_refine(result: dict):
    _guard_sandbox_outbound()
    if not llm.config()["enabled"]:
        raise HTTPException(400, "LLM is not configured on the server (LLM_BASE_URL / LLM_MODEL).")
    try:
        return llm.refine(result)
    except ProfileError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"LLM call failed: {exc}") from exc


@app.post("/api/export")
async def export(result: dict):
    data = to_xlsx(result)
    profile = ((result.get("profile") or {}).get("id")) or "report"
    name = _download_name(f"{IMAGE_NAME}-{profile}-report.xlsx")
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/api/reqif")
async def export_reqif(result: dict):
    reqs = [requirement_from_mapping(r) for r in result.get("requirements") or []]
    profile = (result.get("profile") or {}).get("name") or PRODUCT_NAME
    data = reqif_dumps(reqs, title=f"{PRODUCT_NAME} — {profile}")
    name = _download_name(f"{IMAGE_NAME}-requirements.reqif")
    return Response(data, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/api/xray/export")
async def xray_export(result: dict):
    reqs = [requirement_from_mapping(r) for r in result.get("requirements") or []]
    methods = {r["id"]: (r.get("verification") or {}).get("primary") for r in result.get("requirements") or []}
    project = jira_config()["project"]
    document = export_execution(reqs, project_key=project, method_for=lambda req: methods.get(req.id))
    name = _download_name(f"{IMAGE_NAME}-xray.json")
    body = json.dumps(document, indent=2).encode("utf-8")
    return Response(body, media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/api/xray/export-junit")
async def xray_export_junit(result: dict):
    reqs = [requirement_from_mapping(r) for r in result.get("requirements") or []]
    methods = {r["id"]: (r.get("verification") or {}).get("primary") for r in result.get("requirements") or []}
    xml = export_junit(reqs, method_for=lambda req: methods.get(req.id))
    name = _download_name(f"{IMAGE_NAME}-xray-junit.xml")
    return Response(xml.encode("utf-8"), media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/api/xray/import")
async def xray_import(request: Request):
    ctype = request.headers.get("content-type", "")
    filename = ""
    if "application/json" in ctype and "multipart" not in ctype:
        body = await request.json()
        raw = body.get("document")
        if not isinstance(raw, str):
            raw = json.dumps(body.get("document") or body)
        filename = body.get("filename") or ""
        updates = _parse_xray(raw, filename)
        return {"updates": updates}
    form = await request.form()
    upload = form.get("file")
    text = str(form.get("text") or "")
    if upload is not None and getattr(upload, "filename", None):
        data = await upload.read()
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "File too large (15 MB max).")
        text = data.decode("utf-8", errors="replace")
        filename = upload.filename or ""
    if not text.strip():
        raise HTTPException(400, "Upload an Xray JSON execution file or a JUnit XML file.")
    return {"updates": _parse_xray(text, filename)}


@app.post("/api/procedures/import")
async def import_procedures(request: Request):
    """Merge a procedure set onto requirement rows, or onto a saved project."""
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400, "Procedure import must be an object.")
    procedures = body.get("procedures") or []
    if not isinstance(procedures, list):
        raise HTTPException(400, "procedures must be a list.")
    if len(procedures) > 500:
        raise HTTPException(413, "Too many procedures in one import.")
    project_id = str(body.get("project_id") or "").strip()
    if project_id:
        project = _store_call(get_project, project_id)
        document = dict(project.get("document") or {})
        rows = document.get("rows") if isinstance(document.get("rows"), list) else []
        analysis = document.get("analysis") if isinstance(document.get("analysis"), dict) else None
        analysis_rows = (analysis or {}).get("requirements") if analysis else None
        base = rows or (analysis_rows if isinstance(analysis_rows, list) else [])
        imported = apply_import(base, procedures)
        merged = imported["requirements"]
        document["rows"] = merged
        if analysis is not None:
            analysis_import = apply_import(analysis.get("requirements") or merged, procedures)
            analysis_rows = analysis_import["requirements"]
            summary = dict(analysis.get("summary") or {})
            summary["closure"] = summarize(analysis_rows)
            document["analysis"] = {**analysis, "requirements": analysis_rows, "summary": summary}
            for rid in analysis_import["unmatched"]:
                if rid not in imported["unmatched"]:
                    imported["unmatched"].append(rid)
                    imported["warnings"].append(f"{rid} is not in this project.")
        saved = _store_call(save_project, project_id, document, str(project.get("updated_at") or "") or None)
        return {
            "requirements": merged,
            "unmatched": imported["unmatched"],
            "warnings": imported["warnings"],
            "applied": imported["applied"],
            "closure": summarize(merged),
            "project_id": saved["id"],
            "updated_at": saved["updated_at"],
        }
    rows = body.get("requirements") if isinstance(body.get("requirements"), list) else []
    if len(rows) > MAX_REQUIREMENTS:
        raise HTTPException(413, f"More than {MAX_REQUIREMENTS} requirements.")
    imported = apply_import(rows, procedures)
    return {
        "requirements": imported["requirements"],
        "unmatched": imported["unmatched"],
        "warnings": imported["warnings"],
        "applied": imported["applied"],
        "closure": summarize(imported["requirements"]),
    }


@app.post("/api/jira/test")
def jira_test():
    _guard_sandbox_outbound()
    if not jira_config()["enabled"]:
        raise HTTPException(400, "Jira connector is off. Set JIRA_BASE_URL, JIRA_API_TOKEN, and JIRA_PROJECT_KEY.")
    try:
        return test_connection()
    except JiraError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.post("/api/jira/push")
async def jira_push(result: dict):
    _guard_sandbox_outbound()
    if not jira_config()["enabled"]:
        raise HTTPException(400, "Jira connector is off. Set JIRA_BASE_URL, JIRA_API_TOKEN, and JIRA_PROJECT_KEY.")
    reqs = [requirement_from_mapping(r) for r in result.get("requirements") or []]
    if not reqs:
        raise HTTPException(400, "Nothing to push.")
    try:
        created = push_requirements(reqs)
    except JiraError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"created": created}


@app.post("/api/jira/pull")
async def jira_pull(payload: dict):
    _guard_sandbox_outbound()
    if not jira_config()["enabled"]:
        raise HTTPException(400, "Jira connector is off. Set JIRA_BASE_URL, JIRA_API_TOKEN, and JIRA_PROJECT_KEY.")
    keys = [str(k).strip() for k in (payload.get("keys") or []) if str(k).strip()]
    if not keys:
        raise HTTPException(400, "Provide Jira issue keys to pull.")
    if len(keys) > MAX_JIRA_BATCH:
        raise HTTPException(400, f"Refusing to pull more than {MAX_JIRA_BATCH} issue keys at once.")
    try:
        return {"issues": pull_statuses(keys)}
    except JiraError as exc:
        raise HTTPException(502, str(exc)) from exc


def _parse_xray(raw: str, filename: str):
    try:
        return import_results(raw, filename)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


async def _read_requirements(request: Request):
    ctype = request.headers.get("content-type", "")
    profile_id = request.query_params.get("profile") or ""
    if "application/json" in ctype:
        body = await request.json()
        profile_id = body.get("profile") or profile_id
        if body.get("requirements"):
            rows = body["requirements"]
            if not isinstance(rows, list):
                raise HTTPException(400, "requirements must be a list.")
            if len(rows) > MAX_REQUIREMENTS:
                raise HTTPException(413, f"More than {MAX_REQUIREMENTS} requirements.")
            return requirements_from_mappings(rows), str(body.get("source") or "editor")[:200], profile_id
        text = str(body.get("text") or "")
        if not text.strip():
            raise HTTPException(400, "Upload a file or paste requirement text.")
        return requirements_from_text(text), "pasted text", profile_id
    form = await request.form()
    profile_id = str(form.get("profile") or profile_id)
    upload = form.get("file")
    text = str(form.get("text") or "")
    if upload is not None and getattr(upload, "filename", None):
        data = await upload.read()
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "File too large (15 MB max in the prototype).")
        try:
            reqs = extract(upload.filename, data)
        except ExtractionError as exc:
            raise HTTPException(422, str(exc)) from exc
        return reqs, upload.filename, profile_id
    if text.strip():
        return requirements_from_text(text), "pasted text", profile_id
    raise HTTPException(400, "Upload a file or paste requirement text.")
