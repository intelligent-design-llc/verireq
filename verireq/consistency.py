"""Duplicate and conflict checks that sit beside the shared quality rules.

Shared wording and numeric bounds always run. When a caller passes embedding
vectors, a high cosine similarity can also mark a near-duplicate or can let
the same contradiction cues fire on a pair the wording gate would skip.
The cues themselves stay rule-based: shall / shall not, numeric bounds, and
units. Findings name the other requirement so a reviewer can decide.
"""
from __future__ import annotations

import re
from typing import List

from .models import Finding, Requirement

_STOP = {
    "the", "a", "an", "of", "to", "and", "or", "for", "in", "on", "by", "with",
    "shall", "should", "will", "must", "may", "be", "is", "are", "its", "their",
    "that", "this", "from", "at", "as", "not", "than", "within", "into",
}

_UPPER = re.compile(
    r"\b(?:not exceed|no greater than|at most|less than|below|under|no more than)\s+"
    r"([-+]?\d+(?:\.\d+)?)\s*([A-Za-z%°µ/²³]+)?",
    re.I,
)
_LOWER = re.compile(
    r"\b(?:at least|no less than|greater than|more than|above|minimum of|not less than)\s+"
    r"([-+]?\d+(?:\.\d+)?)\s*([A-Za-z%°µ/²³]+)?",
    re.I,
)


def _tokens(text: str) -> set:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w for w in words if w not in _STOP and len(w) > 1}


def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _subject(text: str) -> set:
    head = re.split(r"\b(?:shall|should|must|will|may)\b", text, maxsplit=1, flags=re.I)[0]
    return _tokens(head)


# dimension, multiply to reach the base unit (kg, V, W, Wh, s, Hz, deg, m, °C)
_UNITS = {
    "kg": ("mass", 1.0), "g": ("mass", 0.001),
    "v": ("voltage", 1.0), "mv": ("voltage", 0.001),
    "w": ("power", 1.0), "mw": ("power", 0.001),
    "wh": ("energy", 1.0),
    "s": ("time", 1.0), "sec": ("time", 1.0), "min": ("time", 60.0), "ms": ("time", 0.001),
    "hz": ("frequency", 1.0),
    "deg": ("angle", 1.0), "°": ("angle", 1.0),
    "m": ("length", 1.0), "mm": ("length", 0.001), "km": ("length", 1000.0),
    "°c": ("temperature", 1.0),
}
_QTY = re.compile(r"([-+]?\d+(?:\.\d+)?)\s*(°C|°c|[A-Za-z%µ/²³]+|°)", re.I)


def _measure(number: str, unit: str):
    token = (unit or "").lower()
    family = _UNITS.get(token)
    if not family:
        return None
    return float(number) * family[1], family[0], token


def _bounds(text: str):
    uppers = []
    lowers = []
    for match in _UPPER.finditer(text):
        measured = _measure(match.group(1), match.group(2) or "")
        if measured:
            uppers.append(measured)
    for match in _LOWER.finditer(text):
        measured = _measure(match.group(1), match.group(2) or "")
        if measured:
            lowers.append(measured)
    return uppers, lowers


def _dimensions(text: str) -> set:
    found = set()
    for match in _QTY.finditer(text):
        measured = _measure(match.group(1), match.group(2) or "")
        if measured:
            found.add(measured[1])
    return found


def _norm(text: str) -> str:
    return re.sub(r"\W+", " ", text.lower()).strip()


def _f(req, rule_id, name, sev, msg, sug, match=""):
    return Finding(req_id=req.id, rule_id=rule_id, rule_name=name, severity=sev, message=msg,
                   suggestion=sug, match=match)


def _cosine(vectors, i: int, j: int):
    if not vectors or i >= len(vectors) or j >= len(vectors):
        return None
    a, b = vectors[i], vectors[j]
    if not a or not b or len(a) != len(b):
        return None
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if na == 0 or nb == 0:
        return None
    return dot / (na * nb)


def consistency_findings(reqs: List[Requirement], vectors=None) -> List[Finding]:
    out: List[Finding] = []
    if vectors is not None and len(vectors) != len(reqs):
        vectors = None
    norms = [_norm(r.text) for r in reqs]
    token_sets = [_tokens(r.text) for r in reqs]
    subjects = [_subject(r.text) for r in reqs]
    bounds = [_bounds(r.text) for r in reqs]
    dims = [_dimensions(r.text) for r in reqs]
    seen_pairs = set()

    for i, left in enumerate(reqs):
        for j in range(i + 1, len(reqs)):
            right = reqs[j]
            pair = (left.id, right.id)
            if pair in seen_pairs:
                continue
            if norms[i] and norms[i] == norms[j]:
                continue  # exact copy is DOC-02
            sim = _jaccard(token_sets[i], token_sets[j])
            cos = _cosine(vectors, i, j)
            subject = _jaccard(subjects[i], subjects[j])
            long_enough = len(token_sets[i]) >= 4 and len(token_sets[j]) >= 4
            if long_enough and (sim >= 0.72 or (cos is not None and cos >= 0.82)):
                seen_pairs.add(pair)
                if sim >= 0.72:
                    detail = f"shared terms {sim:.0%}"
                else:
                    detail = f"similar meaning {cos:.0%}"
                out.append(_f(
                    right, "CON-01", "Near-duplicate statement", "Medium",
                    f"Wording is close to {left.id} ({detail}). The two statements may be the same need.",
                    "Merge them, or rewrite one so the difference in scope is explicit.",
                    left.id,
                ))
                continue
            related = subject >= 0.5 or (cos is not None and cos >= 0.74 and subject >= 0.34)
            if not related:
                continue
            clash = _bound_clash(bounds[i], bounds[j])
            if clash:
                seen_pairs.add(pair)
                out.append(_f(
                    right, "CON-02", "Contradictory bounds", "High",
                    f"Numeric bounds disagree with {left.id}: {clash}. Both cannot be met as written.",
                    "Keep one bound, or split the cases (modes, phases) so each statement has its own range.",
                    left.id,
                ))
                continue
            units = _unit_conflict(dims[i], dims[j], subject, cos)
            if units:
                seen_pairs.add(pair)
                out.append(_f(
                    right, "CON-04", "Inconsistent units", "Medium",
                    f"Units are not comparable with {left.id}: {units}.",
                    "Use one dimension, or say which quantity each number measures.",
                    left.id,
                ))
                continue
            if _polarity_clash(left.text, right.text, token_sets[i], token_sets[j], cos):
                seen_pairs.add(pair)
                out.append(_f(
                    right, "CON-03", "Contradictory obligation", "High",
                    f"One statement requires behaviour that {left.id} prohibits, or the reverse.",
                    "Decide which obligation stands and retire or re-scope the other.",
                    left.id,
                ))
    return out


def _bound_clash(left, right) -> str:
    lu, ll = left
    ru, rl = right
    for hi, hdim, _htok in lu:
        for lo, ldim, _ltok in rl:
            if hdim == ldim and lo > hi:
                return _bound_text(lo, hi, hdim)
    for hi, hdim, _htok in ru:
        for lo, ldim, _ltok in ll:
            if hdim == ldim and lo > hi:
                return _bound_text(lo, hi, hdim)
    return ""


_DIM_LABEL = {
    "mass": "kg", "voltage": "V", "power": "W", "energy": "Wh", "time": "s",
    "frequency": "Hz", "angle": "deg", "length": "m", "temperature": "°C",
}


def _bound_text(lo: float, hi: float, dim: str) -> str:
    label = _DIM_LABEL.get(dim, dim)
    return f"lower bound {lo:g} {label} is above upper bound {hi:g} {label}"


def _unit_conflict(left: set, right: set, subject: float, cos) -> str:
    if not left or not right or (left & right):
        return ""
    related = subject >= 0.8 or (cos is not None and cos >= 0.8 and subject >= 0.5)
    if not related:
        return ""
    return f"{sorted(left)[0]} and {sorted(right)[0]}"


def _polarity_clash(a: str, b: str, ta: set, tb: set, cos=None) -> bool:
    a_neg = bool(re.search(r"\bshall\s+not\b", a, re.I)) and not re.search(
        r"\bshall\s+not\s+(?:exceed|be\s+(?:less|more|greater|lower|higher))\b", a, re.I)
    b_neg = bool(re.search(r"\bshall\s+not\b", b, re.I)) and not re.search(
        r"\bshall\s+not\s+(?:exceed|be\s+(?:less|more|greater|lower|higher))\b", b, re.I)
    if a_neg == b_neg:
        return False
    if _jaccard(ta, tb) >= 0.55:
        return True
    return cos is not None and cos >= 0.78 and _jaccard(ta, tb) >= 0.4
