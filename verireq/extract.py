"""Extract individual requirements from uploaded documents or pasted text.

Supported: .txt/.md (or pasted text), .docx (paragraphs + tables), .pdf (text layer),
.csv, .xlsx, .reqif/.xml (best effort). Scanned PDFs (no text layer) are not supported.
"""
from __future__ import annotations

import csv
import io
import re
from typing import List, Optional, Tuple

from .limits import (
    MAX_PDF_PAGES,
    MAX_TABLE_ROWS,
    MAX_ZIP_ENTRIES,
    MAX_ZIP_UNCOMPRESSED,
    MAX_DEPENDS,
    MAX_ID_CHARS,
    MAX_REVIEWS,
    MAX_TEXT_CHARS,
)
from .models import Requirement
from .procedures import canonicalize_row, clean_evidence_entries, clean_steps

# Requirement IDs: letter prefix, at least one separator and a digit group,
# e.g. SYS-010, PIPIT-EPS-020, REQ_12, R-3.2.1, OBC.SW.004
ID_RE = re.compile(r"^\s*\[?((?=[A-Z0-9._-]*\d)[A-Z][A-Z0-9]*(?:[-_.][A-Z0-9]+)+)\]?\s*[:.)\-–]?\s+(.*)$")
NUM_ID_RE = re.compile(r"^\s*(\d+(?:\.\d+){1,6})\s+(.+)$")
SHALL_RE = re.compile(r"\bshall\b", re.I)
ID_HEADERS = ("id", "req id", "req. id", "requirement id", "identifier", "ref", "reference", "req #", "no.", "number", "key")
TEXT_HEADERS = ("requirement", "requirement text", "text", "statement", "description", "req text", "shall statement")


class ExtractionError(Exception):
    pass


# ---------------------------------------------------------------------------
# Plain text
# ---------------------------------------------------------------------------

def _looks_like_heading(line: str) -> bool:
    s = line.strip()
    return bool(re.match(r"^(?:\d+(?:\.\d+)*\.?\s+)?[A-Z][\w /&()-]{0,60}$", s)) and not SHALL_RE.search(s) and len(s.split()) <= 8


MODAL_RE = re.compile(r"\b(?:shall|should|must|will|may)\b", re.I)


def _match_id_line(line: str):
    m = ID_RE.match(line)
    if m:
        return m.group(1), m.group(2)
    m = NUM_ID_RE.match(line)
    if m:
        return m.group(1), m.group(2)
    return None


def _is_req_body(body: str) -> bool:
    """Distinguish 'SYS-010 The X shall ...' from a heading like 'LARK-1 System Overview'."""
    b = body.strip()
    return bool(MODAL_RE.search(b)) or (len(b.split()) >= 6 and b.endswith("."))


def requirements_from_text(text: str, source_prefix: str = "line") -> List[Requirement]:
    lines = [l.rstrip() for l in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    reqs: List[Requirement] = []
    cur_id: Optional[str] = None
    cur_text: List[str] = []
    cur_src = ""

    def flush():
        nonlocal cur_id, cur_text
        if cur_id is not None:
            t = _clean(re.sub(r"(?<=[a-z])-\s+(?=[a-z])", "-", " ".join(cur_text)))
            if t:
                reqs.append(Requirement(id=cur_id, text=t, source=cur_src))
        cur_id, cur_text = None, []

    any_ids = any(_match_id_line(l) for l in lines)
    if any_ids:
        for i, line in enumerate(lines, 1):
            matched = _match_id_line(line)
            prev = lines[i - 2].rstrip() if i >= 2 else ""
            dangling = bool(re.search(r"(?:-|\b(?:the|a|an|of|for|and|or|to|with|in|on|by|from|at))$", prev, re.I))
            body = " ".join([matched[1]] + [l for l in lines[i:i + 3] if not _match_id_line(l)]) if matched else ""
            if matched and _is_req_body(body) and not dangling:
                flush()
                cur_id, cur_text, cur_src = matched[0], [matched[1]], f"{source_prefix} {i}"
            elif cur_id is not None:
                if not line.strip() or _looks_like_heading(line):
                    flush()
                elif re.match(r"^\s*(?:rationale|note|verification|comment)\s*[:\-]", line, re.I):
                    flush()  # stop at rationale/notes fields
                else:
                    cur_text.append(line.strip())
        flush()
        return reqs

    # No IDs: split into sentences and keep those containing "shall"
    paragraphs = re.split(r"\n\s*\n", text)
    n = 0
    for p_i, para in enumerate(paragraphs, 1):
        para = _clean(para.replace("\n", " "))
        for sent in re.split(r"(?<=[.;])\s+(?=[A-Z])", para):
            if re.search(r"\b(?:shall|should|must|will|may)\b", sent, re.I):
                n += 1
                reqs.append(Requirement(id=f"AUTO-{n:03d}", text=sent.strip(), source=f"paragraph {p_i}",
                                        id_generated=True))
    return reqs


def _clean(s: str) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s


# ---------------------------------------------------------------------------
# Tables (CSV/XLSX/DOCX tables)
# ---------------------------------------------------------------------------

def _pick_columns(header: List[str], rows: List[List[str]]) -> Tuple[Optional[int], Optional[int]]:
    h = [(_clean(str(c)) if c is not None else "").lower() for c in header]
    def _is_id_header(c: str) -> bool:
        if any(k in c for k in ("parent", "depend", "verif", "status", "evidence", "section", "topic", "method")):
            return False
        return c in ID_HEADERS or c.endswith(" id")

    id_col = next((i for i, c in enumerate(h) if _is_id_header(c)), None)
    text_col = next((i for i, c in enumerate(h) if c in TEXT_HEADERS), None)
    if text_col is None:
        text_col = next((i for i, c in enumerate(h) if any(t in c for t in ("requirement", "text", "statement", "description")) and i != id_col), None)
    if text_col is None and rows:
        # longest average text column
        widths = {}
        for r in rows:
            for i, c in enumerate(r):
                widths[i] = widths.get(i, 0) + len(str(c or ""))
        if widths:
            text_col = max(widths, key=widths.get)
    if id_col is None and rows:
        for i in range(len(header)):
            if i == text_col:
                continue
            vals = [str(r[i]) for r in rows if i < len(r) and r[i]]
            if vals and sum(bool(re.match(r"^[A-Z][A-Z0-9]*(?:[-_.][A-Z0-9]+)+$", v.strip())) for v in vals) >= 0.6 * len(vals):
                id_col = i
                break
    return id_col, text_col


def _header_index(header: List[str], pred) -> Optional[int]:
    h = [(_clean(str(c)) if c is not None else "").lower() for c in header]
    return next((i for i, c in enumerate(h) if pred(c)), None)


def requirements_from_table(header: List[str], rows: List[List[str]], source_prefix="row") -> List[Requirement]:
    if len(rows) > MAX_TABLE_ROWS:
        raise ExtractionError(f"Table has more than {MAX_TABLE_ROWS} rows.")
    id_col, text_col = _pick_columns(header, rows)
    if text_col is None:
        return []
    parent_col = _header_index(header, lambda c: "parent" in c)
    depends_col = _header_index(header, lambda c: "depend" in c)
    status_col = _header_index(header, lambda c: "status" in c)
    evidence_col = _header_index(header, lambda c: "evidence" in c)
    reqs = []
    n = 0
    for i, r in enumerate(rows, 2):
        text = _clean(str(r[text_col])) if text_col < len(r) and r[text_col] is not None else ""
        if not text:
            continue
        rid = _clean(str(r[id_col])) if id_col is not None and id_col < len(r) and r[id_col] else ""
        gen = False
        if not rid:
            n += 1
            rid, gen = f"AUTO-{n:03d}", True

        def cell(idx):
            if idx is None or idx >= len(r) or r[idx] is None:
                return ""
            return _clean(str(r[idx]))

        depends = [p.strip() for p in re.split(r"[,;]", cell(depends_col)) if p.strip()] if depends_col is not None else []
        reqs.append(Requirement(
            id=rid, text=text, source=f"{source_prefix} {i}", id_generated=gen,
            parent_id=cell(parent_col), depends_on=depends,
            verification_status=cell(status_col) or "Not started",
            evidence=cell(evidence_col),
        ))
    return reqs


_REPORT_SHEETS = {
    "summary",
    "findings",
    "verification matrix",
    "closure",
    "trace",
    "rules",
    "procedures",
}
_REPORT_MARKERS = (
    "suggested fix",
    "what is still open",
    "triggered by",
    "primary method",
    "findings by rule",
    "draft verification methods",
)


def _table_is_requirements(header: List[str]) -> bool:
    cells = [_clean(str(c)).lower() for c in header]
    joined = " ".join(cells)
    if any(marker in joined for marker in _REPORT_MARKERS):
        return False
    if "rule" in cells and "severity" in cells:
        return False
    if "rule id" in cells and "check" in cells:
        return False
    has_text = any(
        cell in TEXT_HEADERS or "requirement" in cell or cell in {"statement", "shall statement"}
        for cell in cells
    )
    has_id = any(cell in ID_HEADERS or cell.endswith(" id") or cell == "id" for cell in cells)
    if has_text:
        return True
    return has_id and len([cell for cell in cells if cell]) >= 2


# ---------------------------------------------------------------------------
# Format readers
# ---------------------------------------------------------------------------

def guard_office_zip(data: bytes) -> None:
    """Reject zip-based office files that expand too far or point outside the archive."""
    import zipfile
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ExtractionError("File is not a valid Office document.") from exc
    infos = archive.infolist()
    if len(infos) > MAX_ZIP_ENTRIES:
        raise ExtractionError("Document contains too many internal files.")
    total = 0
    for info in infos:
        name = info.filename.replace("\\", "/")
        if name.startswith("/") or ".." in name.split("/"):
            raise ExtractionError("Document contains an unsafe internal path.")
        total += max(info.file_size, 0)
        if total > MAX_ZIP_UNCOMPRESSED:
            raise ExtractionError("Document expands beyond the size limit.")


def from_csv(data: bytes) -> List[Requirement]:
    txt = data.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(txt[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(txt), dialect))
    if len(rows) > MAX_TABLE_ROWS + 1:
        raise ExtractionError(f"CSV has more than {MAX_TABLE_ROWS} rows.")
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return []
    return requirements_from_table(rows[0], rows[1:])


def _procedures_from_sheet(header: List[str], rows: List[list]) -> dict:
    index = {_clean(str(c)).lower(): i for i, c in enumerate(header)}

    def cell(row, name):
        i = index.get(name)
        if i is None or i >= len(row) or row[i] is None:
            return ""
        return _clean(str(row[i]))

    grouped = {}
    for row in rows:
        rid = cell(row, "req id")
        if not rid:
            continue
        proc = grouped.setdefault(rid, {
            "procedure_id": "", "verification_level": "", "environment": "",
            "prerequisites": "", "pass_criteria": "", "blocked_reason": "",
            "steps": [], "evidence_entries": [],
        })
        for key, column in (
            ("procedure_id", "procedure id"),
            ("verification_level", "verification level"),
            ("environment", "environment"),
            ("prerequisites", "prerequisites"),
            ("pass_criteria", "pass criteria"),
            ("blocked_reason", "blocked reason"),
        ):
            value = cell(row, column)
            if value and not proc[key]:
                proc[key] = value
        if cell(row, "action") or cell(row, "step number"):
            proc["steps"].append({
                "number": cell(row, "step number") or len(proc["steps"]) + 1,
                "action": cell(row, "action"),
                "expected_result": cell(row, "expected result"),
                "actual_result": cell(row, "actual result"),
                "status": cell(row, "step status") or "Not run",
                "note": cell(row, "note"),
            })
        if cell(row, "evidence id") or cell(row, "evidence description"):
            proc["evidence_entries"].append({
                "evidence_id": cell(row, "evidence id"),
                "description": cell(row, "evidence description"),
                "link": cell(row, "evidence link"),
                "date": cell(row, "evidence date"),
            })
    for proc in grouped.values():
        proc["steps"] = clean_steps(proc["steps"])
        proc["evidence_entries"] = clean_evidence_entries(proc["evidence_entries"])
    return grouped


def _attach_procedures(reqs: List[Requirement], procedures: dict) -> None:
    for req in reqs:
        proc = procedures.get(req.id)
        if not proc:
            continue
        req.procedure_id = proc["procedure_id"][:MAX_ID_CHARS]
        req.verification_level = proc["verification_level"][:80]
        req.environment = proc["environment"][:500]
        req.prerequisites = proc["prerequisites"][:MAX_TEXT_CHARS]
        req.pass_criteria = proc["pass_criteria"][:MAX_TEXT_CHARS]
        req.blocked_reason = proc["blocked_reason"][:500]
        req.steps = proc["steps"]
        req.evidence_entries = proc["evidence_entries"]


def from_xlsx(data: bytes) -> List[Requirement]:
    import openpyxl
    guard_office_zip(data)
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    procedures = {}
    sheets = []
    has_requirements_sheet = False
    for ws in wb.worksheets:
        title = (ws.title or "").strip()
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        rows = [r for r in rows if any(c not in (None, "") for c in r)]
        if title.lower() == "procedures":
            if len(rows) >= 2:
                procedures = _procedures_from_sheet([str(c or "") for c in rows[0]], rows[1:])
            continue
        sheets.append((title, rows))
        if title.lower() == "requirements":
            has_requirements_sheet = True
    out: List[Requirement] = []
    for title, rows in sheets:
        if len(rows) < 2:
            continue
        name = title.lower()
        if has_requirements_sheet and name != "requirements":
            continue
        if name in _REPORT_SHEETS:
            continue
        header = [str(c or "") for c in rows[0]]
        if name != "requirements" and not _table_is_requirements(header):
            continue
        out.extend(requirements_from_table(header, rows[1:], source_prefix=f"{title} row"))
    unique: List[Requirement] = []
    seen = set()
    for req in out:
        if req.id in seen and not req.id_generated:
            continue
        seen.add(req.id)
        unique.append(req)
    _attach_procedures(unique, procedures)
    return unique


def from_docx(data: bytes) -> List[Requirement]:
    import docx
    guard_office_zip(data)
    d = docx.Document(io.BytesIO(data))
    reqs: List[Requirement] = []
    for t_i, table in enumerate(d.tables, 1):
        rows = [[_clean(c.text) for c in row.cells] for row in table.rows]
        if len(rows) >= 2 and _table_is_requirements(rows[0]):
            reqs.extend(requirements_from_table(rows[0], rows[1:], source_prefix=f"table {t_i} row"))
    para_text = "\n\n".join(p.text for p in d.paragraphs
                              if not (p.style is not None and p.style.name.lower().startswith(("heading", "title"))))
    para_reqs = requirements_from_text(para_text, source_prefix="paragraph")
    known = {r.id for r in reqs}
    para_reqs = [r for r in para_reqs if r.id not in known]
    if reqs:
        # generated IDs continue after any table-generated ones
        n = sum(1 for r in reqs if r.id_generated)
        for r in para_reqs:
            if r.id_generated:
                n += 1
                r.id = f"AUTO-{n:03d}"
    return reqs + para_reqs


def from_pdf(data: bytes) -> List[Requirement]:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    if len(reader.pages) > MAX_PDF_PAGES:
        raise ExtractionError(f"PDF has more than {MAX_PDF_PAGES} pages.")
    text = "\n".join((p.extract_text() or "") for p in reader.pages)
    if not text.strip():
        raise ExtractionError("PDF has no text layer (scanned?). OCR is not supported in v0.1.")
    return requirements_from_text(text, source_prefix="pdf line")


def from_reqif(data: bytes) -> List[Requirement]:
    """ReqIF 1.x import. Reads requirement text, ids, parent and depends-on relations."""
    from .reqif import loads
    try:
        return loads(data)
    except ValueError as exc:
        raise ExtractionError(str(exc)) from exc


def _cap_attributes(raw: dict) -> dict:
    """Keep a small typed-attribute map. Drops anything that is not a plain value."""
    kept = {}
    for kind in ("integer", "real", "boolean", "date", "enumeration", "string"):
        block = raw.get(kind)
        if not isinstance(block, dict):
            continue
        clean = {}
        for key, value in list(block.items())[:12]:
            name = str(key).replace("\x00", "").strip()[:80]
            if not name:
                continue
            if kind == "integer" and isinstance(value, int) and not isinstance(value, bool):
                clean[name] = max(-10**9, min(10**9, value))
            elif kind == "real" and isinstance(value, (int, float)) and not isinstance(value, bool):
                number = float(value)
                if number == number and abs(number) != float("inf"):
                    clean[name] = max(-1e12, min(1e12, number))
            elif kind == "boolean" and isinstance(value, bool):
                clean[name] = value
            elif kind in {"date", "enumeration"} and isinstance(value, str):
                clean[name] = value.replace("\x00", "").strip()[:80]
            elif kind == "string" and isinstance(value, str):
                clean[name] = value.replace("\x00", "").strip()[:MAX_TEXT_CHARS]
        if clean:
            kept[kind] = clean
    return kept


def requirement_from_mapping(row: dict) -> Requirement:
    depends = row.get("depends_on") or []
    if isinstance(depends, str):
        depends = [p.strip() for p in re.split(r"[,;]", depends) if p.strip()]
    row = canonicalize_row(dict(row))
    reviews = row.get("reviews") if isinstance(row.get("reviews"), list) else []
    external = row.get("external") if isinstance(row.get("external"), dict) else {}
    llm = row.get("llm") if isinstance(row.get("llm"), dict) else None
    attributes = row.get("attributes") if isinstance(row.get("attributes"), dict) else {}
    status = str(row.get("verification_status") or "Not started").strip() or "Not started"
    clean_depends = [str(d).strip()[:MAX_ID_CHARS] for d in depends if str(d).strip()][:MAX_DEPENDS]
    clean_reviews = [r for r in reviews if isinstance(r, dict)][:MAX_REVIEWS]
    req = Requirement(
        id=(str(row.get("id") or "").strip() or "AUTO-000")[:MAX_ID_CHARS],
        text=_clean(str(row.get("text") or ""))[:MAX_TEXT_CHARS],
        source=str(row.get("source") or "")[:200],
        id_generated=bool(row.get("id_generated")),
        parent_id=str(row.get("parent_id") or "").strip()[:MAX_ID_CHARS],
        depends_on=clean_depends,
        verification_status=status[:40],
        method_override=str(row.get("method_override") or "").strip()[:80],
        evidence=str(row.get("evidence") or "").strip()[:500],
        procedure_id=str(row.get("procedure_id") or "").strip()[:MAX_ID_CHARS],
        verification_level=str(row.get("verification_level") or "").strip()[:80],
        environment=str(row.get("environment") or "").strip()[:500],
        prerequisites=str(row.get("prerequisites") or "").replace("\x00", "")[:MAX_TEXT_CHARS],
        steps=clean_steps(row.get("steps")),
        pass_criteria=str(row.get("pass_criteria") or "").replace("\x00", "")[:MAX_TEXT_CHARS],
        evidence_entries=clean_evidence_entries(row.get("evidence_entries")),
        blocked_reason=str(row.get("blocked_reason") or "").strip()[:500],
        reviews=clean_reviews,
        external={str(k)[:40]: str(v)[:80] for k, v in list(external.items())[:8]},
        xhtml=str(row.get("xhtml") or "").replace("\x00", "")[:MAX_TEXT_CHARS],
        attributes=_cap_attributes(attributes),
        llm=llm,
    )
    known = set(Requirement.__dataclass_fields__) | {
        "score", "findings", "trace_findings", "verification", "closure",
    }
    req.extra = {key: value for key, value in row.items() if key not in known}
    return req


def extract(filename: str, data: bytes) -> List[Requirement]:
    # The name is only an extension hint. It is never used as a filesystem path.
    name = (filename or "").replace("\\", "/").split("/")[-1].lower()
    if name.endswith(".docx"):
        reqs = from_docx(data)
    elif name.endswith(".pdf"):
        reqs = from_pdf(data)
    elif name.endswith(".csv") or name.endswith(".tsv"):
        reqs = from_csv(data)
    elif name.endswith((".xlsx", ".xlsm")):
        reqs = from_xlsx(data)
    elif name.endswith((".reqif", ".xml")):
        reqs = from_reqif(data)
    elif name.endswith((".txt", ".md")) or "." not in name:
        reqs = requirements_from_text(data.decode("utf-8", errors="replace"))
    else:
        raise ExtractionError(f"Unsupported file type: {filename}")
    return reqs
