"""Wording checks, unit cues, and the optional local embedding model.

The model is not downloaded here. Precision and recall are computed on the
labelled DemoSat pairs with embeddings left off, which is the default.
"""
import json
import sys
import types
from pathlib import Path

from verireq.consistency import consistency_findings
from verireq.extract import requirement_from_mapping
from verireq.models import Requirement
from verireq import semantic

ROOT = Path(__file__).resolve().parent.parent
PAIRS = json.loads((ROOT / "tests" / "fixtures" / "demosat_pairs.json").read_text(encoding="utf-8"))


def _flagged(reqs, vectors=None):
    found = set()
    for finding in consistency_findings(reqs, vectors):
        if finding.rule_id.startswith("CON-"):
            found.add(frozenset((finding.req_id, finding.match)))
    return found


def _score(reqs, labels, vectors=None):
    flagged = _flagged(reqs, vectors)
    tp = fp = fn = tn = 0
    for row in labels:
        pair = frozenset((row["left"], row["right"]))
        positive = row["label"] in {"duplicate", "contradiction"}
        hit = pair in flagged
        if positive and hit:
            tp += 1
        elif positive and not hit:
            fn += 1
        elif hit:
            fp += 1
        else:
            tn += 1
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    return {"precision": precision, "recall": recall, "tp": tp, "fp": fp, "fn": fn, "tn": tn}


def test_demosat_pair_precision_and_recall():
    rows = json.loads((ROOT / "verireq" / "data" / "demosat.json").read_text(encoding="utf-8"))["requirements"]
    reqs = [requirement_from_mapping(row) for row in rows]
    report = _score(reqs, PAIRS["pairs"])
    assert report == {"precision": 1.0, "recall": 1.0, "tp": 2, "fp": 0, "fn": 0, "tn": 7}, report


def test_unit_conversion_and_mismatched_dimensions():
    converted = [
        Requirement("A", "The structure shall not exceed 4 kg."),
        Requirement("B", "The structure shall be at least 6000 g."),
    ]
    clash = consistency_findings(converted)
    assert any(f.rule_id == "CON-02" and "kg" in f.message for f in clash)

    mixed = [
        Requirement("A", "The structure shall not exceed 4 kg."),
        Requirement("B", "The structure shall not exceed 4 V."),
    ]
    units = consistency_findings(mixed)
    assert [f.rule_id for f in units] == ["CON-04"]


def test_vectors_catch_a_paraphrase_the_wording_misses():
    reqs = [
        Requirement("A", "The payload shall store image data for later downlink."),
        Requirement("B", "The camera instrument shall keep pictures until the ground can receive them."),
    ]
    assert consistency_findings(reqs) == []
    vectors = [[1.0, 0.0, 0.0], [0.96, 0.28, 0.0]]
    found = consistency_findings(reqs, vectors)
    assert len(found) == 1
    assert found[0].rule_id == "CON-01"
    assert "similar meaning" in found[0].message


def test_embeddings_stay_off_and_do_not_construct_a_model(monkeypatch, tmp_path):
    monkeypatch.delenv("VERIREQ_EMBEDDINGS", raising=False)
    monkeypatch.delenv("VERIREQ_EMBEDDINGS_DOWNLOAD", raising=False)
    semantic.reset()
    assert semantic.embed(["The bus shall provide 5 V."]) is None
    assert semantic.public_status()["enabled"] is False
    assert semantic.public_status()["model"] == ""

    monkeypatch.setenv("VERIREQ_EMBEDDINGS", "1")
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    monkeypatch.setenv("SENTENCE_TRANSFORMERS_HOME", str(tmp_path))
    monkeypatch.setattr(semantic, "library_installed", lambda: True)
    called = {}

    def ctor(*_args, **_kwargs):
        called["yes"] = True
        raise RuntimeError("should not run")

    fake = types.ModuleType("sentence_transformers")
    fake.SentenceTransformer = ctor
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake)
    semantic.reset()
    assert semantic.embed(["The bus shall provide 5 V."]) is None
    assert called == {}
