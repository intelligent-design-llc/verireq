"""Layered layout: fewer crossings, stable coordinates, and rank collapse."""
import json
from pathlib import Path

from fastapi.testclient import TestClient

from verireq.app import app
from verireq.layout import layered_layout


def _ids(layout, rank):
    rows = [n for n in layout["nodes"] if n["rank"] == rank]
    return [n["id"] for n in sorted(rows, key=lambda n: n["y"])]


def test_barycenter_untangles_a_reversed_layer():
    nodes = ["A", "B", "C", "D", "E", "F"]
    edges = [
        {"from": "A", "to": "F", "kind": "parent"},
        {"from": "B", "to": "E", "kind": "parent"},
        {"from": "C", "to": "D", "kind": "parent"},
    ]
    naive = layered_layout(nodes, edges, reorder=False)
    laid = layered_layout(nodes, edges)
    assert _ids(naive, 1) == ["D", "E", "F"]
    assert naive["crossings"] == 3
    assert _ids(laid, 1) == ["F", "E", "D"]
    assert laid["crossings"] == 0
    assert laid["crossings"] < naive["crossings"]


def test_a_tree_does_not_cross_itself():
    edges = [{"from": "ROOT", "to": f"C{i}", "kind": "parent"} for i in range(6)]
    edges += [{"from": "C1", "to": "C1a", "kind": "parent"}, {"from": "C1", "to": "C1b", "kind": "parent"}]
    nodes = ["ROOT"] + [f"C{i}" for i in range(6)] + ["C1a", "C1b"]
    laid = layered_layout(nodes, edges)
    assert laid["crossings"] == 0
    assert _ids(laid, 0) == ["ROOT"]
    assert set(_ids(laid, 2)) == {"C1a", "C1b"}


def test_cycles_finish_and_the_result_is_stable():
    nodes = ["A", "B"]
    edges = [
        {"from": "A", "to": "B", "kind": "parent"},
        {"from": "B", "to": "A", "kind": "parent"},
    ]
    first = layered_layout(nodes, edges)
    second = layered_layout(nodes, edges)
    assert first == second
    assert {n["rank"] for n in first["nodes"]} <= {0, 1}
    assert len(first["nodes"]) == 2


def test_max_rank_drops_deeper_nodes_and_edges():
    nodes = ["A", "B", "C"]
    edges = [
        {"from": "A", "to": "B", "kind": "parent"},
        {"from": "B", "to": "C", "kind": "parent"},
        {"from": "A", "to": "C", "kind": "depends"},
    ]
    laid = layered_layout(nodes, edges, max_rank=0)
    assert [n["id"] for n in laid["nodes"]] == ["A"]
    assert laid["edges"] == []
    assert laid["max_rank"] == 2
    assert laid["shown_rank"] == 0


def test_unknown_endpoints_are_not_invented():
    laid = layered_layout(["A"], [{"from": "A", "to": "../etc/passwd", "kind": "parent"}])
    assert [n["id"] for n in laid["nodes"]] == ["A"]
    assert laid["edges"] == []


def test_demosat_layout_is_deterministic_and_beats_input_order():
    payload = json.loads((Path(__file__).resolve().parent.parent / "verireq" / "data" / "demosat.json").read_text())
    nodes = [row["id"] for row in payload["requirements"]]
    edges = []
    for row in payload["requirements"]:
        if row.get("parent_id"):
            edges.append({"from": row["parent_id"], "to": row["id"], "kind": "parent"})
        for dep in row.get("depends_on") or []:
            edges.append({"from": row["id"], "to": dep, "kind": "depends"})
    naive = layered_layout(nodes, edges, reorder=False)
    laid = layered_layout(nodes, edges)
    assert laid == layered_layout(nodes, edges)
    assert laid["crossings"] <= naive["crossings"]
    assert {n["id"] for n in laid["nodes"]} == set(nodes)
    assert laid["width"] > 0 and laid["height"] > 0
    assert all(edge["points"] for edge in laid["edges"] if edge["from"] in nodes and edge["to"] in nodes)


def test_layout_endpoint_collapses_and_rejects_a_huge_graph():
    client = TestClient(app)
    ok = client.post("/api/trace/layout", json={
        "nodes": ["A", "B"],
        "edges": [{"from": "A", "to": "B", "kind": "parent"}],
        "max_rank": 0,
    })
    assert ok.status_code == 200
    assert [n["id"] for n in ok.json()["nodes"]] == ["A"]
    huge = client.post("/api/trace/layout", json={"nodes": [f"N{i}" for i in range(5000)], "edges": []})
    assert huge.status_code == 413
