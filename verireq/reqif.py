"""ReqIF 1.1 import and export.

The file written here is the interchange shape common tools accept: a header,
string and XHTML text, enumeration, integer, real, boolean, and date
attributes, parent and depends-on relations, and a specification hierarchy.
Reviewer ballots are attributes, not a vendor extension. Import also reads
looser files that only carry SPEC-OBJECTs.

XHTML is kept only after a tag allow-list. Script and other active markup
is dropped. The plain text used by the checks is stored separately from the
markup. Parsing goes through defusedxml, and the file and the object count
stay inside the shared caps.
"""
from __future__ import annotations

import io
import re
from datetime import datetime, timezone
from typing import List
from xml.etree import ElementTree as ET

from .safe_xml import parse_xml

from .brand import PRODUCT_NAME
from .insight import disagreement_keys
from .limits import MAX_REQUIREMENTS, MAX_REVIEWS, MAX_TEXT_CHARS
from .models import VERIFICATION_STATUSES, Requirement
from .procedures import (
    BLOCKED_REASON, ENVIRONMENT, EVIDENCE, EVIDENCE_ENTRIES, LEVEL, PASS_CRITERIA,
    PREREQUISITES, PROC_ID, STEPS, decode_evidence_entries, decode_steps, encode_evidence_entries,
    encode_steps,
)

NS = "http://www.omg.org/spec/ReqIF/20110401/reqif.xsd"
XHTML = "http://www.w3.org/1999/xhtml"
REQIF_VERSION = "1.1"

_PARENT_NAMES = {"parent", "parent requirement", "derived from", "satisfies"}
_DEPENDS_NAMES = {"depends on", "dependency", "depends", "refines"}
_XHTML_KEEP = {"div", "p", "span", "b", "i", "em", "strong", "ul", "ol", "li", "br", "sub", "sup"}
_STATUS_VALUES = list(VERIFICATION_STATUSES)
_STRING_SKIP = {
    "reqif.foreignid", "foreign id", "foreignid", "id", "identifier",
    "reqif.text", "text", "requirement", "requirement text",
    "verification method", "verification status",
    "review ballots", "reviewer ballots",
    "parent", "parent id", "parent requirement",
    "depends on", "dependencies", "dependency",
    "procedure id", "verification level", "environment", "prerequisites",
    "pass criteria", "blocked reason", "procedure steps", "evidence entries", "evidence",
}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if tag else ""


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _q(tag: str) -> str:
    return f"{{{NS}}}{tag}"


def loads(data: bytes) -> List[Requirement]:
    root = parse_xml(data)
    attr_names = {}
    attr_kinds = {}
    rel_types = {}
    enum_names = {}
    for el in root.iter():
        kind = _local(el.tag)
        ident = el.get("IDENTIFIER")
        if kind == "ENUM-VALUE" and ident:
            enum_names[ident] = el.get("LONG-NAME") or ""
        if not ident:
            continue
        if kind.startswith("ATTRIBUTE-DEFINITION-"):
            attr_names[ident] = el.get("LONG-NAME") or ""
            attr_kinds[ident] = kind.removeprefix("ATTRIBUTE-DEFINITION-").lower()
        elif kind == "SPEC-RELATION-TYPE":
            rel_types[ident] = (el.get("LONG-NAME") or "").strip().lower()

    objects = {}
    order: List[Requirement] = []
    for obj in root.iter():
        if _local(obj.tag) != "SPEC-OBJECT":
            continue
        if len(order) >= MAX_REQUIREMENTS:
            raise ValueError(f"ReqIF has more than {MAX_REQUIREMENTS} requirements.")
        values, typed, xhtml = _object_values(obj, attr_names, attr_kinds, enum_names)
        text = _first(values, ("reqif.text", "text", "requirement", "requirement text"))
        if not text:
            loose = [v for v in values.values() if isinstance(v, str) and v.strip()]
            text = max(loose, key=len) if loose else ""
        rid = _first(values, ("reqif.foreignid", "foreign id", "foreignid", "id", "identifier"))
        rid = rid or obj.get("LONG-NAME") or ""
        gen = False
        if not rid:
            gen = True
            rid = f"AUTO-{len(order) + 1:03d}"
        parent = _first(values, ("parent", "parent id", "parent requirement"))
        depends = _split_ids(_first(values, ("depends on", "dependencies", "dependency")))
        status = _first(values, ("verification status",)) or "Not started"
        method = _first(values, ("verification method",))
        reviews = _decode_reviews(_first(values, ("review ballots", "reviewer ballots")))
        evidence = _first(values, ("evidence",))
        req = Requirement(
            id=_clean(rid)[:80], text=_clean(text)[:MAX_TEXT_CHARS], source="reqif", id_generated=gen,
            parent_id=_clean(parent)[:80], depends_on=depends[:30],
            verification_status=_clean(status)[:40] or "Not started",
            method_override=_clean(method)[:80],
            evidence=_clean(evidence)[:500],
            procedure_id=_clean(_first(values, ("procedure id",)))[:80],
            verification_level=_clean(_first(values, ("verification level",)))[:80],
            environment=_clean(_first(values, ("environment",)))[:500],
            prerequisites=_first(values, ("prerequisites",))[:MAX_TEXT_CHARS],
            steps=decode_steps(_first(values, ("procedure steps",))),
            pass_criteria=_first(values, ("pass criteria",))[:MAX_TEXT_CHARS],
            evidence_entries=decode_evidence_entries(_first(values, ("evidence entries",))),
            blocked_reason=_clean(_first(values, ("blocked reason",)))[:500],
            reviews=reviews,
            xhtml=xhtml[:MAX_TEXT_CHARS],
            attributes=typed,
        )
        objects[obj.get("IDENTIFIER")] = req
        order.append(req)

    for rel in root.iter():
        if _local(rel.tag) != "SPEC-RELATION":
            continue
        type_id = _child_text(rel, {"SPEC-RELATION-TYPE-REF"})
        kind = rel_types.get(type_id, "")
        source = objects.get(_child_text(rel, {"SPEC-OBJECT-REF"}, under={"SOURCE"}))
        target = objects.get(_child_text(rel, {"SPEC-OBJECT-REF"}, under={"TARGET"}))
        if source is None or target is None or source is target:
            continue
        if kind in _DEPENDS_NAMES:
            if target.id not in source.depends_on:
                source.depends_on.append(target.id)
        else:
            if not source.parent_id:
                source.parent_id = target.id

    _apply_hierarchy(root, objects)
    return order


def dumps(reqs: List[Requirement], title: str = "Requirements") -> bytes:
    ET.register_namespace("", NS)
    ET.register_namespace("xhtml", XHTML)
    stamp = _stamp()
    root = ET.Element(_q("REQ-IF"))
    header = ET.SubElement(root, _q("THE-HEADER"))
    hdr = ET.SubElement(header, _q("REQ-IF-HEADER"), {"IDENTIFIER": "_header"})
    _text(hdr, "COMMENT", f"{PRODUCT_NAME} interchange file. Advisory draft.")
    _text(hdr, "CREATION-TIME", stamp)
    _text(hdr, "REQ-IF-TOOL-ID", PRODUCT_NAME)
    _text(hdr, "REQ-IF-VERSION", REQIF_VERSION)
    _text(hdr, "SOURCE-TOOL-ID", PRODUCT_NAME)
    _text(hdr, "TITLE", title or "Requirements")

    content = ET.SubElement(ET.SubElement(root, _q("CORE-CONTENT")), _q("REQ-IF-CONTENT"))
    enums = _enum_catalog(reqs)
    _write_datatypes(content, stamp, enums)

    types = ET.SubElement(content, _q("SPEC-TYPES"))
    sot = ET.SubElement(types, _q("SPEC-OBJECT-TYPE"), {
        "IDENTIFIER": "_sot", "LONG-NAME": "Requirement", "LAST-CHANGE": stamp,
    })
    attrs = ET.SubElement(sot, _q("SPEC-ATTRIBUTES"))
    _attr_string(attrs, "_ad_id", "ReqIF.ForeignID", stamp)
    _attr_xhtml(attrs, "_ad_text", "ReqIF.Text", stamp)
    _attr_string(attrs, "_ad_method", "Verification Method", stamp)
    _attr_enum(attrs, "_ad_status", "Verification Status", "_dt_status", stamp)
    _attr_string(attrs, "_ad_ballots", "Review Ballots", stamp)
    _attr_string(attrs, "_ad_proc", PROC_ID, stamp)
    _attr_string(attrs, "_ad_level", LEVEL, stamp)
    _attr_string(attrs, "_ad_env", ENVIRONMENT, stamp)
    _attr_string(attrs, "_ad_prereq", PREREQUISITES, stamp)
    _attr_string(attrs, "_ad_criteria", PASS_CRITERIA, stamp)
    _attr_string(attrs, "_ad_blocked", BLOCKED_REASON, stamp)
    _attr_string(attrs, "_ad_steps", STEPS, stamp)
    _attr_string(attrs, "_ad_evrows", EVIDENCE_ENTRIES, stamp)
    _attr_string(attrs, "_ad_evidence", EVIDENCE, stamp)
    _attr_integer(attrs, "_ad_reviews", "Review Count", stamp)
    _attr_boolean(attrs, "_ad_disagree", "Reviewer Disagreement", stamp)
    extra_ids = _extra_attribute_defs(attrs, enums, _collect_scalars(reqs), stamp)

    for ident, name in (("_rt_parent", "Parent"), ("_rt_depends", "Depends On")):
        rt = ET.SubElement(types, _q("SPEC-RELATION-TYPE"), {
            "IDENTIFIER": ident, "LONG-NAME": name, "LAST-CHANGE": stamp,
        })
        ET.SubElement(rt, _q("SPEC-ATTRIBUTES"))

    st = ET.SubElement(types, _q("SPECIFICATION-TYPE"), {
        "IDENTIFIER": "_st", "LONG-NAME": "Specification", "LAST-CHANGE": stamp,
    })
    ET.SubElement(st, _q("SPEC-ATTRIBUTES"))

    objects = ET.SubElement(content, _q("SPEC-OBJECTS"))
    id_to_spec = {}
    for i, req in enumerate(reqs):
        spec_id = f"_obj_{i}"
        id_to_spec[req.id] = spec_id
        obj = ET.SubElement(objects, _q("SPEC-OBJECT"), {
            "IDENTIFIER": spec_id, "LONG-NAME": req.id, "LAST-CHANGE": stamp,
        })
        tref = ET.SubElement(obj, _q("TYPE"))
        ET.SubElement(tref, _q("SPEC-OBJECT-TYPE-REF")).text = "_sot"
        values = ET.SubElement(obj, _q("VALUES"))
        _value_string(values, "_ad_id", req.id)
        _value_xhtml(values, "_ad_text", req.xhtml or req.text, plain=not req.xhtml)
        _value_string(values, "_ad_method", req.method_override or "")
        _value_enum(values, "_ad_status", _status_ref(req.verification_status))
        _value_string(values, "_ad_ballots", _encode_reviews(req.reviews))
        _value_string(values, "_ad_proc", req.procedure_id or "")
        _value_string(values, "_ad_level", req.verification_level or "")
        _value_string(values, "_ad_env", req.environment or "")
        _value_string(values, "_ad_prereq", req.prerequisites or "")
        _value_string(values, "_ad_criteria", req.pass_criteria or "")
        _value_string(values, "_ad_blocked", req.blocked_reason or "")
        _value_string(values, "_ad_steps", encode_steps(req.steps))
        _value_string(values, "_ad_evrows", encode_evidence_entries(req.evidence_entries))
        _value_string(values, "_ad_evidence", req.evidence or "")
        _value_integer(values, "_ad_reviews", len(req.reviews or []))
        _value_boolean(values, "_ad_disagree", bool(disagreement_keys(req.reviews)))
        _write_extra_values(values, req, extra_ids)

    relations = ET.SubElement(content, _q("SPEC-RELATIONS"))
    rel_i = 0
    for req in reqs:
        if req.parent_id and req.parent_id in id_to_spec and req.parent_id != req.id:
            _relation(relations, rel_i, "_rt_parent", id_to_spec[req.id], id_to_spec[req.parent_id], stamp)
            rel_i += 1
        for dep in req.depends_on:
            if dep in id_to_spec and dep != req.id:
                _relation(relations, rel_i, "_rt_depends", id_to_spec[req.id], id_to_spec[dep], stamp)
                rel_i += 1

    specs = ET.SubElement(content, _q("SPECIFICATIONS"))
    spec = ET.SubElement(specs, _q("SPECIFICATION"), {
        "IDENTIFIER": "_spec", "LONG-NAME": title or "Requirements", "LAST-CHANGE": stamp,
    })
    tref = ET.SubElement(spec, _q("TYPE"))
    ET.SubElement(tref, _q("SPECIFICATION-TYPE-REF")).text = "_st"
    children = ET.SubElement(spec, _q("CHILDREN"))
    _write_hierarchy(children, reqs, id_to_spec)

    buf = io.BytesIO()
    tree = ET.ElementTree(root)
    tree.write(buf, encoding="utf-8", xml_declaration=True)
    return buf.getvalue()


def _enum_catalog(reqs: List[Requirement]) -> dict:
    """Extra enumeration attributes, name -> ordered values."""
    catalog = {}
    for req in reqs:
        block = (req.attributes or {}).get("enumeration") or {}
        if not isinstance(block, dict):
            continue
        for name, value in block.items():
            if name.strip().lower() == "verification status":
                continue
            text = str(value).strip()
            if not text:
                continue
            catalog.setdefault(str(name).strip()[:80], [])
            if text not in catalog[str(name).strip()[:80]]:
                catalog[str(name).strip()[:80]].append(text[:80])
    return catalog


def _write_datatypes(content, stamp, enums: dict) -> None:
    dts = ET.SubElement(content, _q("DATATYPES"))
    ET.SubElement(dts, _q("DATATYPE-DEFINITION-STRING"), {
        "IDENTIFIER": "_dt_string", "LONG-NAME": "String", "MAX-LENGTH": "32000", "LAST-CHANGE": stamp,
    })
    ET.SubElement(dts, _q("DATATYPE-DEFINITION-XHTML"), {
        "IDENTIFIER": "_dt_xhtml", "LONG-NAME": "XHTML", "LAST-CHANGE": stamp,
    })
    ET.SubElement(dts, _q("DATATYPE-DEFINITION-INTEGER"), {
        "IDENTIFIER": "_dt_integer", "LONG-NAME": "Integer", "MIN": "-1000000000", "MAX": "1000000000",
        "LAST-CHANGE": stamp,
    })
    ET.SubElement(dts, _q("DATATYPE-DEFINITION-REAL"), {
        "IDENTIFIER": "_dt_real", "LONG-NAME": "Real", "MIN": "-1E12", "MAX": "1E12", "ACCURACY": "6",
        "LAST-CHANGE": stamp,
    })
    ET.SubElement(dts, _q("DATATYPE-DEFINITION-BOOLEAN"), {
        "IDENTIFIER": "_dt_boolean", "LONG-NAME": "Boolean", "LAST-CHANGE": stamp,
    })
    ET.SubElement(dts, _q("DATATYPE-DEFINITION-DATE"), {
        "IDENTIFIER": "_dt_date", "LONG-NAME": "Date", "LAST-CHANGE": stamp,
    })
    _enum_datatype(dts, "_dt_status", "Verification Status", _STATUS_VALUES, "_ev_status", stamp)
    for index, (name, values) in enumerate(enums.items()):
        _enum_datatype(dts, f"_dt_enum_{index}", name, values, f"_ev_extra_{index}", stamp)


def _enum_datatype(parent, ident, name, values, prefix, stamp) -> None:
    dt = ET.SubElement(parent, _q("DATATYPE-DEFINITION-ENUMERATION"), {
        "IDENTIFIER": ident, "LONG-NAME": name, "LAST-CHANGE": stamp,
    })
    box = ET.SubElement(dt, _q("SPECIFIED-VALUES"))
    for index, value in enumerate(values):
        ev = ET.SubElement(box, _q("ENUM-VALUE"), {
            "IDENTIFIER": f"{prefix}_{index}", "LONG-NAME": value, "LAST-CHANGE": stamp,
        })
        props = ET.SubElement(ev, _q("PROPERTIES"))
        ET.SubElement(props, _q("EMBEDDED-VALUE"), {"KEY": str(index), "OTHER-CONTENT": ""})


def _collect_scalars(reqs: List[Requirement]) -> dict:
    found = {"integer": [], "real": [], "boolean": [], "date": [], "string": []}
    skip = {("integer", "review count"), ("boolean", "reviewer disagreement")}
    for req in reqs:
        attrs = req.attributes or {}
        for kind in found:
            block = attrs.get(kind) or {}
            if not isinstance(block, dict):
                continue
            for name, value in block.items():
                label = str(name).strip()[:80]
                if not label or (kind, label.lower()) in skip:
                    continue
                if kind == "integer" and not (isinstance(value, int) and not isinstance(value, bool)):
                    continue
                if kind == "real" and (isinstance(value, bool) or not isinstance(value, (int, float))):
                    continue
                if kind == "boolean" and not isinstance(value, bool):
                    continue
                if kind == "date" and not str(value).strip():
                    continue
                if kind == "string" and not str(value).strip():
                    continue
                if label not in found[kind]:
                    found[kind].append(label)
    return found


def _extra_attribute_defs(parent, enums: dict, scalars: dict, stamp) -> dict:
    """Return {(kind, name): definition id or (id, values)} for attributes beyond the fixed set."""
    ids = {}
    enum_index = {name: i for i, name in enumerate(enums)}
    for name, values in enums.items():
        ident = f"_ad_enum_{enum_index[name]}"
        _attr_enum(parent, ident, name, f"_dt_enum_{enum_index[name]}", stamp)
        ids[("enumeration", name)] = (ident, values)
    for index, name in enumerate(scalars["integer"]):
        ident = f"_ad_int_{index}"
        _attr_integer(parent, ident, name, stamp)
        ids[("integer", name)] = ident
    for index, name in enumerate(scalars["real"]):
        ident = f"_ad_real_{index}"
        _attr_real(parent, ident, name, stamp)
        ids[("real", name)] = ident
    for index, name in enumerate(scalars["boolean"]):
        ident = f"_ad_bool_{index}"
        _attr_boolean(parent, ident, name, stamp)
        ids[("boolean", name)] = ident
    for index, name in enumerate(scalars["date"]):
        ident = f"_ad_date_{index}"
        _attr_date(parent, ident, name, stamp)
        ids[("date", name)] = ident
    for index, name in enumerate(scalars["string"]):
        ident = f"_ad_str_{index}"
        _attr_string(parent, ident, name, stamp)
        ids[("string", name)] = ident
    return ids


def _write_extra_values(parent, req: Requirement, extra_ids: dict) -> None:
    attrs = req.attributes or {}
    for kind, block in attrs.items():
        if not isinstance(block, dict):
            continue
        for name, value in block.items():
            key = (kind, str(name).strip()[:80])
            spec = extra_ids.get(key)
            if spec is None:
                continue
            if kind == "enumeration":
                ident, values = spec
                if isinstance(value, str) and value in values:
                    _value_enum(parent, ident, f"_ev_extra_{enums_index(extra_ids, key)}_{values.index(value)}")
            elif kind == "integer":
                _value_integer(parent, spec, int(value))
            elif kind == "real":
                _value_real(parent, spec, float(value))
            elif kind == "boolean":
                _value_boolean(parent, spec, bool(value))
            elif kind == "date":
                _value_date(parent, spec, str(value).strip()[:10])
            elif kind == "string":
                _value_string(parent, spec, str(value))


def enums_index(extra_ids: dict, key) -> int:
    names = [name for (kind, name) in extra_ids if kind == "enumeration"]
    return names.index(key[1])


def _object_values(obj, attr_names, attr_kinds, enum_names):
    values = {}
    typed = {"integer": {}, "real": {}, "boolean": {}, "date": {}, "enumeration": {}}
    xhtml = ""
    for node in obj.iter():
        kind = _local(node.tag)
        if not kind.startswith("ATTRIBUTE-VALUE-"):
            continue
        def_id = _definition_ref(node)
        name = (attr_names.get(def_id) or "").strip()
        low = name.lower()
        value_kind = kind.removeprefix("ATTRIBUTE-VALUE-").lower()
        if value_kind == "xhtml":
            raw = _xhtml_fragment(node)
            safe = _sanitize_xhtml(raw)
            plain = _clean(_plain_xhtml(safe if safe else raw))
            if low:
                values[low] = plain
            if low in {"reqif.text", "text", "requirement", "requirement text"} or not xhtml:
                xhtml = safe
            continue
        if value_kind == "enumeration":
            text = _enum_text(node, enum_names)
            if low:
                values[low] = text
                typed["enumeration"][name] = text
            continue
        raw = node.get("THE-VALUE")
        if raw is None:
            raw = _child_text(node, {"THE-VALUE"})
        if value_kind == "integer":
            try:
                number = int(raw)
            except (TypeError, ValueError):
                continue
            if low:
                values[low] = str(number)
                typed["integer"][name] = number
        elif value_kind == "real":
            try:
                number = float(raw)
            except (TypeError, ValueError):
                continue
            if number != number or abs(number) == float("inf"):
                continue
            if low:
                values[low] = str(number)
                typed["real"][name] = number
        elif value_kind == "boolean":
            flag = str(raw).strip().lower() == "true"
            if low:
                values[low] = "true" if flag else "false"
                typed["boolean"][name] = flag
        elif value_kind == "date":
            text = _clean(str(raw or ""))[:40]
            if low and text:
                values[low] = text[:10]
                typed["date"][name] = text[:10]
        else:
            text = raw or ""
            if low:
                values[low] = text
                if value_kind == "string" and low not in _STRING_SKIP and name:
                    typed.setdefault("string", {})[name] = str(text).replace("\x00", "")[:MAX_TEXT_CHARS]
    typed = {k: v for k, v in typed.items() if v}
    return values, typed, xhtml


def _definition_ref(node) -> str:
    for child in node.iter():
        if _local(child.tag).endswith("-REF") and "DEFINITION" in _local(child.tag) and (child.text or "").strip():
            return child.text.strip()
    return ""


def _enum_text(node, enum_names) -> str:
    names = []
    for child in node.iter():
        if _local(child.tag) == "ENUM-VALUE-REF" and (child.text or "").strip():
            names.append(enum_names.get(child.text.strip()) or child.text.strip())
    return ", ".join(n for n in names if n)


def _xhtml_fragment(node) -> str:
    for child in node.iter():
        if _local(child.tag) == "THE-VALUE":
            parts = []
            if child.text:
                parts.append(child.text)
            for sub in list(child):
                # tostring already includes the element's tail.
                parts.append(ET.tostring(sub, encoding="unicode"))
            return "".join(parts)
    return ""


def _plain_xhtml(fragment: str) -> str:
    if not fragment.strip():
        return ""
    try:
        node = parse_xml(f'<div xmlns="{XHTML}">{fragment}</div>'.encode("utf-8"))
    except ValueError:
        return _clean(re.sub(r"<[^>]+>", " ", fragment))
    return "".join(node.itertext())


def _sanitize_xhtml(fragment: str) -> str:
    if not fragment.strip():
        return ""
    try:
        node = parse_xml(f'<div xmlns="{XHTML}">{fragment}</div>'.encode("utf-8"))
    except ValueError:
        return ""
    clean = ET.Element(f"{{{XHTML}}}div")
    if node.text:
        clean.text = node.text
    _copy_safe(node, clean)
    inner = "".join(ET.tostring(child, encoding="unicode") for child in list(clean))
    if clean.text:
        inner = clean.text + inner
    return inner.strip()


def _copy_safe(source, target) -> None:
    for child in list(source):
        name = _local(child.tag).lower()
        if name not in _XHTML_KEEP:
            before = len(list(target))
            _copy_safe(child, target)
            if child.tail:
                if len(list(target)) > before:
                    last = list(target)[-1]
                    last.tail = (last.tail or "") + child.tail
                else:
                    target.text = (target.text or "") + child.tail
            continue
        made = ET.SubElement(target, f"{{{XHTML}}}{name}")
        if child.text:
            made.text = child.text
        _copy_safe(child, made)
        if child.tail:
            made.tail = child.tail


def _encode_reviews(reviews) -> str:
    parts = []
    for rev in (reviews or [])[:MAX_REVIEWS]:
        if not isinstance(rev, dict):
            continue
        fields = []
        for key in ("reviewer", "review", "priority", "disposition"):
            fields.append(str(rev.get(key) or "").replace(";", ",").replace("/", "-").strip()[:80])
        if not any(fields):
            continue
        parts.append(" / ".join(fields))
    return "; ".join(parts)


def _decode_reviews(raw: str) -> list:
    out = []
    for part in (raw or "").split(";"):
        if not part.strip():
            continue
        bits = [b.strip()[:80] for b in part.split("/")]
        while len(bits) < 4:
            bits.append("")
        out.append({
            "reviewer": bits[0], "review": bits[1], "priority": bits[2], "disposition": bits[3],
        })
        if len(out) >= MAX_REVIEWS:
            break
    return out


def _status_ref(status: str) -> str:
    try:
        index = _STATUS_VALUES.index(status)
    except ValueError:
        index = 0
    return f"_ev_status_{index}"


def _write_hierarchy(parent_el, reqs: List[Requirement], id_to_spec: dict) -> None:
    by_parent = {}
    for req in reqs:
        by_parent.setdefault(req.parent_id if req.parent_id in id_to_spec else "", []).append(req)
    seen = set()

    def emit(container, req, index):
        if req.id in seen:
            return
        seen.add(req.id)
        node = ET.SubElement(container, _q("SPEC-HIERARCHY"), {"IDENTIFIER": f"_h_{index[0]}"})
        index[0] += 1
        obj = ET.SubElement(node, _q("OBJECT"))
        ET.SubElement(obj, _q("SPEC-OBJECT-REF")).text = id_to_spec[req.id]
        kids = by_parent.get(req.id) or []
        if kids:
            box = ET.SubElement(node, _q("CHILDREN"))
            for kid in kids:
                emit(box, kid, index)

    index = [0]
    for req in by_parent.get("", []):
        emit(parent_el, req, index)
    for req in reqs:
        if req.id not in seen:
            emit(parent_el, req, index)


def _relation(parent, index, type_id, source_id, target_id, stamp):
    rel = ET.SubElement(parent, _q("SPEC-RELATION"), {
        "IDENTIFIER": f"_rel_{index}", "LAST-CHANGE": stamp,
    })
    typ = ET.SubElement(rel, _q("TYPE"))
    ET.SubElement(typ, _q("SPEC-RELATION-TYPE-REF")).text = type_id
    src = ET.SubElement(rel, _q("SOURCE"))
    ET.SubElement(src, _q("SPEC-OBJECT-REF")).text = source_id
    tgt = ET.SubElement(rel, _q("TARGET"))
    ET.SubElement(tgt, _q("SPEC-OBJECT-REF")).text = target_id


def _attr_string(parent, ident, name, stamp):
    el = ET.SubElement(parent, _q("ATTRIBUTE-DEFINITION-STRING"), {
        "IDENTIFIER": ident, "LONG-NAME": name, "LAST-CHANGE": stamp,
    })
    typ = ET.SubElement(el, _q("TYPE"))
    ET.SubElement(typ, _q("DATATYPE-DEFINITION-STRING-REF")).text = "_dt_string"


def _attr_xhtml(parent, ident, name, stamp):
    el = ET.SubElement(parent, _q("ATTRIBUTE-DEFINITION-XHTML"), {
        "IDENTIFIER": ident, "LONG-NAME": name, "LAST-CHANGE": stamp,
    })
    typ = ET.SubElement(el, _q("TYPE"))
    ET.SubElement(typ, _q("DATATYPE-DEFINITION-XHTML-REF")).text = "_dt_xhtml"


def _attr_enum(parent, ident, name, datatype, stamp):
    el = ET.SubElement(parent, _q("ATTRIBUTE-DEFINITION-ENUMERATION"), {
        "IDENTIFIER": ident, "LONG-NAME": name, "LAST-CHANGE": stamp, "MULTI-VALUED": "false",
    })
    typ = ET.SubElement(el, _q("TYPE"))
    ET.SubElement(typ, _q("DATATYPE-DEFINITION-ENUMERATION-REF")).text = datatype


def _attr_integer(parent, ident, name, stamp):
    el = ET.SubElement(parent, _q("ATTRIBUTE-DEFINITION-INTEGER"), {
        "IDENTIFIER": ident, "LONG-NAME": name, "LAST-CHANGE": stamp,
    })
    typ = ET.SubElement(el, _q("TYPE"))
    ET.SubElement(typ, _q("DATATYPE-DEFINITION-INTEGER-REF")).text = "_dt_integer"


def _attr_boolean(parent, ident, name, stamp):
    el = ET.SubElement(parent, _q("ATTRIBUTE-DEFINITION-BOOLEAN"), {
        "IDENTIFIER": ident, "LONG-NAME": name, "LAST-CHANGE": stamp,
    })
    typ = ET.SubElement(el, _q("TYPE"))
    ET.SubElement(typ, _q("DATATYPE-DEFINITION-BOOLEAN-REF")).text = "_dt_boolean"


def _value_string(parent, def_id, value):
    el = ET.SubElement(parent, _q("ATTRIBUTE-VALUE-STRING"), {"THE-VALUE": value or ""})
    d = ET.SubElement(el, _q("DEFINITION"))
    ET.SubElement(d, _q("ATTRIBUTE-DEFINITION-STRING-REF")).text = def_id


def _value_xhtml(parent, def_id, value, plain=True):
    el = ET.SubElement(parent, _q("ATTRIBUTE-VALUE-XHTML"))
    d = ET.SubElement(el, _q("DEFINITION"))
    ET.SubElement(d, _q("ATTRIBUTE-DEFINITION-XHTML-REF")).text = def_id
    body = ET.SubElement(el, _q("THE-VALUE"))
    if plain:
        div = ET.SubElement(body, f"{{{XHTML}}}div")
        div.text = value or ""
        return
    safe = _sanitize_xhtml(value or "")
    if not safe:
        ET.SubElement(body, f"{{{XHTML}}}div")
        return
    wrapper = parse_xml(f'<div xmlns="{XHTML}">{safe}</div>'.encode("utf-8"))
    if wrapper.text:
        body.text = wrapper.text
    for child in list(wrapper):
        body.append(child)


def _value_enum(parent, def_id, value_id):
    el = ET.SubElement(parent, _q("ATTRIBUTE-VALUE-ENUMERATION"))
    d = ET.SubElement(el, _q("DEFINITION"))
    ET.SubElement(d, _q("ATTRIBUTE-DEFINITION-ENUMERATION-REF")).text = def_id
    values = ET.SubElement(el, _q("VALUES"))
    ET.SubElement(values, _q("ENUM-VALUE-REF")).text = value_id


def _value_integer(parent, def_id, value: int):
    el = ET.SubElement(parent, _q("ATTRIBUTE-VALUE-INTEGER"), {"THE-VALUE": str(int(value))})
    d = ET.SubElement(el, _q("DEFINITION"))
    ET.SubElement(d, _q("ATTRIBUTE-DEFINITION-INTEGER-REF")).text = def_id


def _value_boolean(parent, def_id, value: bool):
    el = ET.SubElement(parent, _q("ATTRIBUTE-VALUE-BOOLEAN"), {"THE-VALUE": "true" if value else "false"})
    d = ET.SubElement(el, _q("DEFINITION"))
    ET.SubElement(d, _q("ATTRIBUTE-DEFINITION-BOOLEAN-REF")).text = def_id


def _attr_real(parent, ident, name, stamp):
    el = ET.SubElement(parent, _q("ATTRIBUTE-DEFINITION-REAL"), {
        "IDENTIFIER": ident, "LONG-NAME": name, "LAST-CHANGE": stamp,
    })
    typ = ET.SubElement(el, _q("TYPE"))
    ET.SubElement(typ, _q("DATATYPE-DEFINITION-REAL-REF")).text = "_dt_real"


def _attr_date(parent, ident, name, stamp):
    el = ET.SubElement(parent, _q("ATTRIBUTE-DEFINITION-DATE"), {
        "IDENTIFIER": ident, "LONG-NAME": name, "LAST-CHANGE": stamp,
    })
    typ = ET.SubElement(el, _q("TYPE"))
    ET.SubElement(typ, _q("DATATYPE-DEFINITION-DATE-REF")).text = "_dt_date"


def _value_real(parent, def_id, value: float):
    el = ET.SubElement(parent, _q("ATTRIBUTE-VALUE-REAL"), {"THE-VALUE": f"{float(value):.6g}"})
    d = ET.SubElement(el, _q("DEFINITION"))
    ET.SubElement(d, _q("ATTRIBUTE-DEFINITION-REAL-REF")).text = def_id


def _value_date(parent, def_id, value: str):
    day = value[:10]
    el = ET.SubElement(parent, _q("ATTRIBUTE-VALUE-DATE"), {"THE-VALUE": f"{day}T00:00:00Z"})
    d = ET.SubElement(el, _q("DEFINITION"))
    ET.SubElement(d, _q("ATTRIBUTE-DEFINITION-DATE-REF")).text = def_id


def _text(parent, tag, value):
    el = ET.SubElement(parent, _q(tag))
    el.text = value
    return el


def _first(values: dict, names) -> str:
    for name in names:
        if values.get(name):
            return str(values[name])
    return ""


def _split_ids(raw: str) -> list:
    if not raw:
        return []
    return [p.strip() for p in re.split(r"[,;]", raw) if p.strip()]


def _child_text(node, names: set, under: set | None = None) -> str:
    for el in node.iter():
        if under is not None and _local(el.tag) not in under and el is not node:
            continue
        if under is not None and _local(el.tag) in under:
            for child in el.iter():
                if _local(child.tag) in names and (child.text or "").strip():
                    return child.text.strip()
            continue
        if _local(el.tag) in names and (el.text or "").strip() and el is not node:
            return el.text.strip()
    return ""


def _apply_hierarchy(root, objects: dict) -> None:
    def walk(node, parent_req):
        for child in list(node):
            if _local(child.tag) != "SPEC-HIERARCHY":
                walk(child, parent_req)
                continue
            ref = _child_text(child, {"SPEC-OBJECT-REF"}, under={"OBJECT"})
            req = objects.get(ref)
            if req is not None and parent_req is not None and not req.parent_id and req is not parent_req:
                req.parent_id = parent_req.id
            for box in list(child):
                if _local(box.tag) == "CHILDREN":
                    walk(box, req if req is not None else parent_req)

    for el in root.iter():
        if _local(el.tag) == "SPECIFICATION":
            for box in list(el):
                if _local(box.tag) == "CHILDREN":
                    walk(box, None)
