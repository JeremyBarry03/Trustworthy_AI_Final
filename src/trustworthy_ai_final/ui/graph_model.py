"""Filtered projections and stable layouts, evaluated outside the render loop."""

import math
from dataclasses import dataclass

import networkx as nx

from ..networks import network_metrics
from .view import View

LAYERS = ("social", "economic", "information")
LAYOUTS = ("Village clusters", "Spring", "Circular")
SIZE_METRICS = ("Uniform", "Degree", "Betweenness", "PageRank")
METRIC_KEY = {"Degree": "degree_centrality", "Betweenness": "betweenness", "PageRank": "pagerank"}


@dataclass(frozen=True)
class Filters:
    layer: str = "social"
    villages: tuple[str, ...] = ("Buryport", "Greylock")
    minimum: int = 1
    recent: bool = False
    cross: bool = False


@dataclass
class Projection:
    graph: nx.DiGraph
    metrics: dict
    positions: dict[int, tuple[float, float]]
    layout: str
    layout_edges: frozenset[tuple[int, int]]


def project(
    v: View,
    filters: Filters,
    layout: str,
    previous: Projection | None,
    anchors: dict[int, tuple[float, float]],
) -> Projection:
    graph: nx.DiGraph = nx.DiGraph()
    graph.add_nodes_from(
        (i, {"village": a["home"]}) for i, a in v.residents.items() if a["home"] in filters.villages
    )
    edges = v.values["edges"][filters.layer]
    if filters.layer == "information" and filters.recent:
        window: dict[tuple[int, int], dict] = {}
        for msg in v.values["recent"]:
            edge = window.setdefault((msg["sender"], msg["recipient"]), {"weight": 0, "message_ids": []})
            edge["weight"] += 1
            edge["message_ids"].append(msg["id"])
            edge["last_tick"] = msg["tick"]
        edges = [(s, t, edge) for (s, t), edge in window.items()]
    for s, t, edge in edges:
        if s not in graph or t not in graph or edge["weight"] < filters.minimum:
            continue
        if not filters.cross or graph.nodes[s]["village"] != graph.nodes[t]["village"]:
            graph.add_edge(s, t, **edge)
    topology = frozenset(graph.edges)
    stable = previous is not None and previous.layout == layout and set(graph) == set(previous.graph)
    if (
        stable
        and previous
        and (layout == "Circular" or len(topology ^ previous.layout_edges) <= len(previous.layout_edges) // 8)
    ):
        coords = {i: previous.positions[i] for i in graph}
        layout_edges = previous.layout_edges
    else:
        coords = _layout(graph, layout, anchors, v.values["seed"])
        layout_edges = topology
    metrics = network_metrics(graph)
    return Projection(graph, metrics, coords, layout, layout_edges)


def _layout(
    graph: nx.DiGraph,
    layout: str,
    anchors: dict[int, tuple[float, float]],
    seed: int,
) -> dict[int, tuple[float, float]]:
    if not graph:
        return {}
    if layout == "Village clusters":
        coords = {}
        for village, center in (("Buryport", -0.51), ("Greylock", 0.51)):
            ids = [i for i in graph if graph.nodes[i]["village"] == village]
            local = graph.subgraph(ids)
            points = nx.circular_layout(local)
            if local.number_of_edges() and len(ids) > 2:
                start = {
                    i: ((anchors[i][0] - center) / 0.43, anchors[i][1] / 0.78) for i in ids if i in anchors
                }
                points = nx.spring_layout(
                    local.to_undirected(),
                    pos=start or points,
                    seed=seed % (2**32),
                    weight=None,
                    iterations=40,
                    k=2 / math.sqrt(len(ids)),
                )
            if not points:
                continue
            xs, ys = zip(*points.values(), strict=True)
            mid_x, mid_y = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
            span_x, span_y = max(0.1, max(xs) - min(xs)), max(0.1, max(ys) - min(ys))
            for i, (x, y) in points.items():
                coords[i] = (center + float(x - mid_x) * 0.86 / span_x, float(y - mid_y) * 1.56 / span_y)
        return coords
    if layout == "Circular":
        points = nx.circular_layout(graph)
    else:
        # Keep isolated nodes readable. A previous arrangement seeds topology changes.
        start = {i: anchors[i] for i in graph if i in anchors}
        points = nx.spring_layout(
            graph,
            seed=seed % (2**32),
            pos=start or None,
            weight=None,
            k=1.5 / math.sqrt(len(graph)),
            iterations=45,
        )
    return {i: (float(x), float(y)) for i, (x, y) in points.items()}
