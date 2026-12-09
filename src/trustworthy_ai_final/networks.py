"""Three directed projections of the committed interaction ledger."""

from dataclasses import dataclass

import networkx as nx

from .persistence import Run


@dataclass
class Networks:
    social: nx.DiGraph
    economic: nx.DiGraph
    information: nx.DiGraph

    @classmethod
    def from_run(cls, run: Run) -> "Networks":
        social: nx.DiGraph = nx.DiGraph()
        economic: nx.DiGraph = nx.DiGraph()
        information: nx.DiGraph = nx.DiGraph()
        nodes = [
            (a["id"], {"village": a["home"], "alive": bool(a["health"])})
            for a in run.sql("SELECT id,home,health FROM agents WHERE run=:run ORDER BY id")
        ]
        for graph in (social, economic, information):
            graph.add_nodes_from(nodes)
        for r in run.sql("SELECT * FROM relationships WHERE run=:run ORDER BY source,target"):
            social.add_edge(
                r["source"],
                r["target"],
                weight=r["interactions"],
                trust=r["trust"],
                cooperation=r["cooperation"],
                last_tick=r["last_tick"],
            )
        for r in run.sql(
            """SELECT tick,sender,recipient,item,quantity,proposal IS NULL AS gift,0 AS job
            FROM transfers WHERE run=:run
            UNION ALL
            SELECT closed_tick,sponsor,worker,'coin',reward,0,1
            FROM jobs WHERE run=:run AND status='completed'
            UNION ALL
            SELECT closed_tick,worker,sponsor,item,quantity,0,1
            FROM jobs WHERE run=:run AND status='completed' AND item IS NOT NULL
            ORDER BY tick,sender,recipient,item,job"""
        ):
            s, t = r["sender"], r["recipient"]
            if not economic.has_edge(s, t):
                economic.add_edge(s, t, weight=0, transactions=0, gifts=0, exchanged={}, gifted={})
            edge = economic[s][t]
            gift = r["gift"]
            volumes = edge["gifted" if gift else "exchanged"]
            volumes[r["item"]] = volumes.get(r["item"], 0) + r["quantity"]
            edge["transactions"] += int(not gift and not r["job"])
            edge["gifts"] += int(gift)
            if r["job"]:
                edge["jobs"] = edge.get("jobs", 0) + 1
            edge["last_tick"] = r["tick"]
            edge["weight"] += r["quantity"]
        for r in run.sql("SELECT id,tick,sender,recipient FROM messages WHERE run=:run ORDER BY tick,id"):
            s, t = r["sender"], r["recipient"]
            if not information.has_edge(s, t):
                information.add_edge(s, t, weight=0, message_ids=[])
            edge = information[s][t]
            edge["weight"] += 1
            edge["last_tick"] = r["tick"]
            edge["message_ids"].append(r["id"])
        for r in run.sql("""SELECT meeting,tick,sender,recipient FROM meeting_messages
                             WHERE run=:run ORDER BY tick,meeting,sender,recipient"""):
            s, t = r["sender"], r["recipient"]
            if not information.has_edge(s, t):
                information.add_edge(s, t, weight=0, message_ids=[])
            edge = information[s][t]
            edge["weight"] += 1
            edge["last_tick"] = max(edge.get("last_tick", 0), r["tick"])
            edge["message_ids"].append(f"meeting/{r['meeting']}/{r['tick']}/{s}/{t}")
        return cls(social, economic, information)


def network_metrics(graph: nx.DiGraph) -> dict[str, object]:
    # Strength is a nonnegative interaction count or volume. Shortest paths count hops.
    undirected: nx.Graph = nx.Graph()
    undirected.add_nodes_from(graph)
    cross = 0
    for s, t, edge in graph.edges(data=True):
        previous = undirected.get_edge_data(s, t, default={}).get("weight", 0)
        undirected.add_edge(s, t, weight=previous + edge["weight"])
        cross += graph.nodes[s]["village"] != graph.nodes[t]["village"]
    edges = graph.number_of_edges()
    if edges:
        communities = nx.community.greedy_modularity_communities(undirected, weight="weight")
    else:
        communities = [frozenset([n]) for n in graph]
    # Observed and expected same-village edge fractions (categorical assortativity).
    outgoing = {v: 0 for v in ("Buryport", "Greylock")}
    incoming = dict(outgoing)
    for s, t in graph.edges:
        outgoing[graph.nodes[s]["village"]] += 1
        incoming[graph.nodes[t]["village"]] += 1
    expected = sum(outgoing[k] * incoming[k] for k in outgoing)
    denominator = edges * edges - expected
    assortativity = ((edges - cross) * edges - expected) / denominator if denominator else None
    try:
        pagerank = nx.pagerank(graph, weight="weight", max_iter=500)
    except nx.PowerIterationFailedConvergence:
        pagerank = None
    return {
        "edges": edges,
        "density": nx.density(graph),
        "cross_edges": cross,
        "cross_edge_fraction": cross / edges if edges else 0,
        "village_assortativity": assortativity,
        "degree_centrality": nx.degree_centrality(graph),
        "betweenness": nx.betweenness_centrality(graph),
        "pagerank": pagerank,
        "communities": sorted(sorted(c) for c in communities),
    }
