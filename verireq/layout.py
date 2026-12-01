"""Layered graph layout.

Ranks follow parent links. A few up-and-down passes then order each rank by
the average position of its neighbors (Sugiyama / barycenter), which cuts
crossings. Dependency links use the same ranks and the same passes. The
result is deterministic: the same graph always lays out the same way.
"""
from __future__ import annotations

NODE_W = 118
NODE_H = 22
GAP_X = 48
GAP_Y = 16
MARGIN = 18


def layered_layout(node_ids, edges, max_rank=None, reorder=True) -> dict:
    ids = []
    seen = set()
    for raw in node_ids or []:
        ident = raw.get("id") if isinstance(raw, dict) else raw
        ident = str(ident or "").strip()
        if not ident or ident in seen:
            continue
        seen.add(ident)
        ids.append(ident)
    clean = []
    for edge in edges or []:
        if not isinstance(edge, dict):
            continue
        src = str(edge.get("from") or "").strip()
        dst = str(edge.get("to") or "").strip()
        if not src or not dst or src == dst or src not in seen or dst not in seen:
            continue
        kind = edge.get("kind") if edge.get("kind") in {"parent", "depends"} else "depends"
        clean.append({"from": src, "to": dst, "kind": kind})

    if not ids:
        return _empty()

    ranks = _ranks(ids, [e for e in clean if e["kind"] == "parent"])
    full_max = max(ranks.values()) if ranks else 0
    if max_rank is not None:
        limit = max(0, int(max_rank))
        ids = [i for i in ids if ranks[i] <= limit]
        keep = set(ids)
        ranks = {i: ranks[i] for i in ids}
        clean = [e for e in clean if e["from"] in keep and e["to"] in keep]
    if not ids:
        return _empty()

    layers, dummy_rank, chains = _prepare(ids, ranks, clean)
    if reorder:
        _sweep(layers, dummy_rank, ranks, chains)
    placed = _coordinates(layers, dummy_rank, ranks)
    routed = _route(clean, chains, placed)
    crossings = _count(layers, dummy_rank, ranks, chains)
    real = [n for n in placed if not n["id"].startswith("\u0000")]
    width = MARGIN + (max(ranks.values()) + 1) * (NODE_W + GAP_X) - GAP_X + MARGIN
    height = MARGIN
    if placed:
        height = max(n["y"] + NODE_H for n in placed) + MARGIN
    return {
        "nodes": real,
        "edges": routed,
        "width": width,
        "height": max(height, 72),
        "crossings": crossings,
        "max_rank": full_max,
        "shown_rank": max(ranks.values()) if ranks else 0,
    }


def _empty() -> dict:
    return {
        "nodes": [], "edges": [], "width": 320, "height": 80,
        "crossings": 0, "max_rank": 0, "shown_rank": 0,
    }


def _ranks(ids, parent_edges) -> dict:
    parents = {i: [] for i in ids}
    for edge in parent_edges:
        parents[edge["to"]].append(edge["from"])
    rank = {}

    def walk(node, stack):
        if node in rank and node not in stack:
            return rank[node]
        if node in stack:
            return 0
        stack.add(node)
        best = 0
        for parent in parents[node]:
            if parent in stack:
                continue
            best = max(best, walk(parent, stack) + 1)
        if best > len(ids):
            best = len(ids)
        stack.remove(node)
        rank[node] = best
        return best

    for ident in ids:
        walk(ident, set())
    return rank


def _prepare(ids, ranks, edges):
    layers = {}
    for ident in ids:
        layers.setdefault(ranks[ident], []).append(ident)
    dummy_rank = {}
    chains = []
    for index, edge in enumerate(edges):
        src, dst = edge["from"], edge["to"]
        low, high = src, dst
        if ranks[src] == ranks[dst]:
            chains.append([src, dst])
            continue
        if ranks[src] > ranks[dst]:
            low, high = dst, src
        chain = [low]
        cursor = low
        for rank in range(ranks[low] + 1, ranks[high]):
            dummy = "\u0000" + f"{index}:{rank}"
            while dummy in ranks or dummy in dummy_rank:
                dummy += "~"
            dummy_rank[dummy] = rank
            layers.setdefault(rank, []).append(dummy)
            chain.append(dummy)
        chain.append(high)
        # Chain is stored low-rank to high-rank. Drawing uses the original direction.
        if ranks[src] > ranks[dst]:
            chains.append(list(reversed(chain)))
        else:
            chains.append(chain)
    return layers, dummy_rank, chains


def _rank_of(node, ranks, dummy_rank):
    if node in ranks:
        return ranks[node]
    return dummy_rank[node]


def _sweep(layers, dummy_rank, ranks, chains):
    rank_of = lambda n: _rank_of(n, ranks, dummy_rank)
    ordered = {r: list(nodes) for r, nodes in layers.items()}
    rank_keys = sorted(ordered)

    def positions():
        return {node: index for nodes in ordered.values() for index, node in enumerate(nodes)}

    for _ in range(6):
        for downward in (True, False):
            pos = positions()
            sequence = rank_keys if downward else list(reversed(rank_keys))
            for rank in sequence:
                neighbor = {}
                for chain in chains:
                    for left, right in zip(chain, chain[1:]):
                        lr, rr = rank_of(left), rank_of(right)
                        if downward and rr == rank and lr == rank - 1:
                            neighbor.setdefault(right, []).append(pos[left])
                        if not downward and lr == rank and rr == rank + 1:
                            neighbor.setdefault(left, []).append(pos[right])
                layer = ordered[rank]
                fallback = {node: index for index, node in enumerate(layer)}

                def key(node, fallback=fallback, neighbor=neighbor):
                    values = neighbor.get(node)
                    if not values:
                        return (1, fallback[node])
                    return (0, sum(values) / len(values), fallback[node])

                ordered[rank] = sorted(layer, key=key)
    layers.clear()
    layers.update(ordered)


def _coordinates(layers, dummy_rank, ranks):
    placed = []
    for rank in sorted(layers):
        for index, node in enumerate(layers[rank]):
            placed.append({
                "id": node,
                "x": MARGIN + rank * (NODE_W + GAP_X),
                "y": MARGIN + index * (NODE_H + GAP_Y),
                "rank": rank,
                "width": NODE_W,
                "height": NODE_H,
                "dummy": node in dummy_rank,
            })
    return placed


def _route(edges, chains, placed):
    pos = {n["id"]: n for n in placed}
    routed = []
    for edge, chain in zip(edges, chains):
        points = []
        for index, node in enumerate(chain):
            box = pos[node]
            y = box["y"] + NODE_H / 2
            if index == 0:
                x = box["x"] + NODE_W
            elif index == len(chain) - 1:
                x = box["x"]
            else:
                x = box["x"] + NODE_W / 2
            # Direction may run high-rank to low-rank. Anchors above assume
            # the chain walks in drawing order, so flip the end caps when needed.
            points.append([x, y])
        if len(chain) >= 2:
            start, end = pos[chain[0]], pos[chain[-1]]
            if start["rank"] > end["rank"]:
                points[0][0] = start["x"]
                points[-1][0] = end["x"] + NODE_W
            elif start["rank"] == end["rank"]:
                points[0][0] = start["x"] + NODE_W / 2
                points[-1][0] = end["x"] + NODE_W / 2
                points[0][1] = start["y"] + NODE_H
                points[-1][1] = end["y"]
        routed.append({
            "from": edge["from"],
            "to": edge["to"],
            "kind": edge["kind"],
            "points": _orthogonal(points),
        })
    return routed


def _orthogonal(points):
    if len(points) < 2:
        return points
    out = [points[0]]
    for nxt in points[1:]:
        prev = out[-1]
        if prev[0] != nxt[0] and prev[1] != nxt[1]:
            mid = round((prev[0] + nxt[0]) / 2, 2)
            out.append([mid, prev[1]])
            out.append([mid, nxt[1]])
        out.append([round(nxt[0], 2), round(nxt[1], 2)])
    out[0] = [round(out[0][0], 2), round(out[0][1], 2)]
    return out


def _count(layers, dummy_rank, ranks, chains) -> int:
    rank_of = lambda n: _rank_of(n, ranks, dummy_rank)
    pos = {node: index for nodes in layers.values() for index, node in enumerate(nodes)}
    by_rank = {}
    for chain in chains:
        for left, right in zip(chain, chain[1:]):
            lr, rr = rank_of(left), rank_of(right)
            if abs(lr - rr) != 1:
                continue
            if lr > rr:
                left, right = right, left
            by_rank.setdefault(rank_of(left), []).append((pos[left], pos[right]))
    total = 0
    for pairs in by_rank.values():
        pairs.sort()
        total += _inversions([b for _, b in pairs])
    return total


def _inversions(seq) -> int:
    def sort(values):
        if len(values) < 2:
            return values, 0
        mid = len(values) // 2
        left, left_count = sort(values[:mid])
        right, right_count = sort(values[mid:])
        merged = []
        i = j = 0
        crossed = left_count + right_count
        while i < len(left) and j < len(right):
            if left[i] <= right[j]:
                merged.append(left[i])
                i += 1
            else:
                merged.append(right[j])
                j += 1
                crossed += len(left) - i
        merged.extend(left[i:])
        merged.extend(right[j:])
        return merged, crossed

    return sort(list(seq))[1]
