
"""
Neo4j service with automatic in-memory fallback.

When Neo4j is configured, graph data is persisted and retrieved from Neo4j.
If Neo4j is unavailable or not configured, the in-memory store is used.
"""

import os
import numpy as np

from typing import Optional


URI = os.getenv("NEO4J_URI", "")
USER = os.getenv("NEO4J_USER", "neo4j")
PASSWORD = os.getenv("NEO4J_PASSWORD", "")


# ── In-memory store ──────────────────────────────────────────────────────────

# Use job_id + node_id to prevent collisions between different jobs.
_mem_nodes: dict[str, dict] = {}

# Each edge contains source, target, type and job_id.
_mem_edges: list[dict] = []


def _memory_key(job_id: str, node_id: str) -> str:
    return f"{job_id}::{node_id}"


def _use_neo4j() -> bool:
    return bool(URI and PASSWORD)


def _get_driver():
    from neo4j import AsyncGraphDatabase

    return AsyncGraphDatabase.driver(
        URI,
        auth=(USER, PASSWORD),
    )


_driver = None


def get_driver():
    global _driver

    if _driver is None:
        _driver = _get_driver()

    return _driver


# ── Clear graph ──────────────────────────────────────────────────────────────

async def clear_job_graph(job_id: str):

    # Clear memory
    keys_to_delete = [
        key
        for key, node in _mem_nodes.items()
        if node.get("job_id") == job_id
    ]

    for key in keys_to_delete:
        del _mem_nodes[key]

    global _mem_edges

    _mem_edges = [
        edge
        for edge in _mem_edges
        if edge.get("job_id") != job_id
    ]

    # Clear Neo4j
    if _use_neo4j():
        try:
            async with get_driver().session() as session:
                await session.run(
                    """
                    MATCH (n {job_id: $job_id})
                    DETACH DELETE n
                    """,
                    job_id=job_id,
                )

            print(f"[neo4j] Cleared graph for job {job_id}")

        except Exception as e:
            print(f"[neo4j] clear_job_graph failed: {e}")


_BATCH = 500


# ── Save nodes ───────────────────────────────────────────────────────────────

async def save_nodes(job_id: str, nodes: list):

    # Always save to memory as fallback.
    for node in nodes:

        props = {
            key: value
            for key, value in node.items()
            if value is not None
        }

        props["job_id"] = job_id

        key = _memory_key(job_id, node["id"])

        _mem_nodes[key] = props

    if not _use_neo4j():
        print("[neo4j] Not configured. Nodes saved in memory.")
        return

    try:
        from collections import defaultdict

        by_type = defaultdict(list)

        for node in nodes:

            props = {
                key: value
                for key, value in node.items()
                if value is not None
            }

            props["job_id"] = job_id

            by_type[node["type"]].append(props)

        async with get_driver().session() as session:

            for label, batch in by_type.items():

                for i in range(0, len(batch), _BATCH):

                    chunk = batch[i:i + _BATCH]

                    await session.run(
                        f"""
                        UNWIND $rows AS row

                        MERGE (n:{label} {{
                            id: row.id,
                            job_id: row.job_id
                        }})

                        SET n += row
                        """,
                        rows=chunk,
                    )

        print(f"[neo4j] Saved {len(nodes)} nodes for job {job_id}")

    except Exception as e:
        print(f"[neo4j] save_nodes failed. Using memory fallback: {e}")


# ── Save edges ───────────────────────────────────────────────────────────────

async def save_edges(job_id: str, edges: list):

    # Always save to memory.
    for edge in edges:

        _mem_edges.append({
            **edge,
            "job_id": job_id,
        })

    if not _use_neo4j():
        print("[neo4j] Not configured. Edges saved in memory.")
        return

    try:
        from collections import defaultdict

        by_type = defaultdict(list)

        for edge in edges:

            by_type[edge["type"]].append({
                "src": edge["source"],
                "tgt": edge["target"],
            })

        async with get_driver().session() as session:

            for rel_type, batch in by_type.items():

                for i in range(0, len(batch), _BATCH):

                    chunk = batch[i:i + _BATCH]

                    await session.run(
                        f"""
                        UNWIND $rows AS row

                        MATCH (a {{
                            id: row.src,
                            job_id: $job_id
                        }})

                        MATCH (b {{
                            id: row.tgt,
                            job_id: $job_id
                        }})

                        MERGE (a)-[r:{rel_type} {{
                            job_id: $job_id
                        }}]->(b)
                        """,
                        rows=chunk,
                        job_id=job_id,
                    )

        print(f"[neo4j] Saved {len(edges)} edges for job {job_id}")

    except Exception as e:
        print(f"[neo4j] save_edges failed. Using memory fallback: {e}")


# ── Vector index ─────────────────────────────────────────────────────────────

async def create_vector_index():

    if not _use_neo4j():
        return

    try:
        async with get_driver().session() as session:

            await session.run(
                """
                CREATE VECTOR INDEX function_embeddings IF NOT EXISTS

                FOR (n:Function)
                ON (n.embedding)

                OPTIONS {
                    indexConfig: {
                        `vector.dimensions`: 1536,
                        `vector.similarity_function`: 'cosine'
                    }
                }
                """
            )

        print("[neo4j] Vector index ready")

    except Exception as e:
        print(f"[neo4j] Vector index creation skipped: {e}")


# ── Save embedding ───────────────────────────────────────────────────────────

async def save_embedding(
    node_id: str,
    job_id: str,
    embedding: list,
):

    key = _memory_key(job_id, node_id)

    if key in _mem_nodes:
        _mem_nodes[key]["embedding"] = embedding

    if not _use_neo4j():
        return

    try:
        async with get_driver().session() as session:

            await session.run(
                """
                MATCH (n {
                    id: $node_id,
                    job_id: $job_id
                })

                SET n.embedding = $embedding
                """,
                node_id=node_id,
                job_id=job_id,
                embedding=embedding,
            )

    except Exception as e:
        print(f"[neo4j] save_embedding failed: {e}")


# ── Vector search ────────────────────────────────────────────────────────────

async def vector_search(
    job_id: str,
    embedding: list,
    top_k: int = 5,
) -> list:

    candidates = [
        node
        for node in _mem_nodes.values()
        if (
            node.get("job_id") == job_id
            and node.get("embedding") is not None
        )
    ]

    if not candidates:
        return []

    query_vector = np.array(
        embedding,
        dtype=np.float32,
    )

    scored = []

    for node in candidates:

        vector = np.array(
            node["embedding"],
            dtype=np.float32,
        )

        denominator = (
            np.linalg.norm(query_vector)
            * np.linalg.norm(vector)
        )

        score = (
            float(np.dot(query_vector, vector) / denominator)
            if denominator > 0
            else 0.0
        )

        scored.append({
            "id": node["id"],
            "label": node.get("label"),
            "type": node.get("type"),
            "score": score,
        })

    scored.sort(
        key=lambda item: item["score"],
        reverse=True,
    )

    return scored[:top_k]


# ── Expand subgraph ──────────────────────────────────────────────────────────

async def expand_subgraph(
    job_id: str,
    node_ids: list,
    hops: int = 2,
) -> dict:

    if not node_ids:
        return {
            "nodes": [],
            "edges": [],
        }

    # Only consider nodes and edges belonging to this job.
    job_nodes = {
        node["id"]: node
        for node in _mem_nodes.values()
        if node.get("job_id") == job_id
    }

    job_edges = [
        edge
        for edge in _mem_edges
        if edge.get("job_id") == job_id
    ]

    visited = set(node_ids)
    frontier = set(node_ids)

    for _ in range(hops):

        next_frontier = set()

        for edge in job_edges:

            source = edge["source"]
            target = edge["target"]

            if source in frontier and target not in visited:
                next_frontier.add(target)

            if target in frontier and source not in visited:
                next_frontier.add(source)

        visited.update(next_frontier)

        frontier = next_frontier

    nodes = [
        job_nodes[node_id]
        for node_id in visited
        if node_id in job_nodes
    ]

    edges = [
        {
            "source": edge["source"],
            "target": edge["target"],
            "type": edge["type"],
        }
        for edge in job_edges
        if (
            edge["source"] in visited
            and edge["target"] in visited
        )
    ]

    return {
        "nodes": nodes,
        "edges": edges,
    }


# ── Get complete graph ───────────────────────────────────────────────────────

async def get_full_graph(job_id: str) -> dict:

    nodes = []
    edges = []

    # IMPORTANT:
    # When Neo4j is configured, always try Neo4j first.
    # Do not return potentially stale in-memory data before checking Neo4j.

    if _use_neo4j():

        try:
            async with get_driver().session() as session:

                # Retrieve all nodes belonging to this job.
                node_result = await session.run(
                    """
                    MATCH (n {job_id: $job_id})

                    RETURN properties(n) AS node
                    """,
                    job_id=job_id,
                )

                neo4j_nodes = [
                    record["node"]
                    async for record in node_result
                ]

                # Retrieve all relationships belonging to this job.
                edge_result = await session.run(
                    """
                    MATCH (a {job_id: $job_id})-[r]->(b {job_id: $job_id})

                    RETURN
                        a.id AS source,
                        b.id AS target,
                        type(r) AS type,
                        a.id + '_' + type(r) + '_' + b.id AS id
                    """,
                    job_id=job_id,
                )

                neo4j_edges = [
                    dict(record)
                    async for record in edge_result
                ]

                nodes = neo4j_nodes
                edges = neo4j_edges

                # Update memory cache with the latest Neo4j nodes.
                for node in nodes:

                    if node.get("id") is not None:

                        key = _memory_key(
                            job_id,
                            node["id"],
                        )

                        _mem_nodes[key] = node

                # Replace this job's memory edges with Neo4j edges.
                global _mem_edges

                _mem_edges = [
                    edge
                    for edge in _mem_edges
                    if edge.get("job_id") != job_id
                ]

                for edge in edges:

                    _mem_edges.append({
                        **edge,
                        "job_id": job_id,
                    })

                print(
                    f"[GraphCheck] Source: Neo4j | "
                    f"Nodes: {len(nodes)} | "
                    f"Edges: {len(edges)} | "
                    f"Classes: {sum(1 for n in nodes if n.get('type') == 'Class')}"
                )

                return {
                    "nodes": nodes,
                    "edges": edges,
                }

        except Exception as e:

            print(
                f"[neo4j] get_full_graph failed. "
                f"Using in-memory fallback: {e}"
            )

    # ── In-memory fallback ───────────────────────────────────────────────

    nodes = [
        node
        for node in _mem_nodes.values()
        if node.get("job_id") == job_id
    ]

    edges = [
        {
            "id": (
                f"{edge['source']}_"
                f"{edge['type']}_"
                f"{edge['target']}"
            ),
            "source": edge["source"],
            "target": edge["target"],
            "type": edge["type"],
        }
        for edge in _mem_edges
        if edge.get("job_id") == job_id
    ]

    class_count = sum(
        1
        for node in nodes
        if node.get("type") == "Class"
    )

    print(
        f"[GraphCheck] Source: Memory | "
        f"Nodes: {len(nodes)} | "
        f"Edges: {len(edges)} | "
        f"Classes: {class_count}"
    )

    return {
        "nodes": nodes,
        "edges": edges,
    }
