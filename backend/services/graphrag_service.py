import asyncio
import os
import json
import re

from google import genai

from services.neo4j_service import get_full_graph


# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

MODEL_NAME = "gemini-3.8-flash"
REQUEST_TIMEOUT = 60
MAX_RETRIES = 1
MAX_IMPACT_DEPTH = 10


# --------------------------------------------------
# SYSTEM PROMPT
# --------------------------------------------------

SYSTEM_PROMPT = """
You are CodeGraph, an AI assistant that helps developers understand
large software codebases.

Answer questions using ONLY the supplied knowledge graph context.

Explain:
- Relevant files, classes, functions and modules.
- Relationships and dependencies between components.
- How a component is connected to other components.
- Potential impact of changing a component.

If the graph does not contain enough information, clearly say so.
Never invent files, functions, relationships or dependencies.

Keep answers clear, structured and useful for developers.
"""


# --------------------------------------------------
# RESPONSE HELPER
# --------------------------------------------------

def make_response(answer, nodes=None, edges=None):
    """Return the response format expected by the frontend."""

    nodes = nodes or []
    edges = edges or []

    return {
        "answer": answer,
        "retrieved_nodes": [
            str(node["id"])
            for node in nodes
            if node.get("id") is not None
        ],
        "retrieved_edges": [
            str(edge["id"])
            for edge in edges
            if edge.get("id") is not None
        ],
        "suggested_followups": []
    }


# --------------------------------------------------
# NODE AND EDGE HELPERS
# --------------------------------------------------

def get_node_path(node):
    """Get a useful file path/name from a graph node."""

    for key in ("path", "file_path", "file", "name", "label"):
        value = node.get(key)

        if value:
            return str(value).replace("\\", "/")

    return ""


def get_edge_relationship(edge):
    """Read the relationship name from different edge formats."""

    for key in ("type", "label", "relationship", "name"):
        value = edge.get(key)

        if value:
            return str(value).upper()

    return ""


def normalize_path(path):
    return str(path).replace("\\", "/").strip().lower()


def extract_php_filenames(question):
    """Extract PHP filenames mentioned in a question."""

    filenames = re.findall(
        r"[a-zA-Z0-9_./\\-]+\.php\b",
        question,
        re.IGNORECASE
    )

    return list(dict.fromkeys(filenames))


# --------------------------------------------------
# GRAPH-BASED DEPENDENCY AND IMPACT FALLBACK
# --------------------------------------------------

def dependency_question_fallback(question, nodes, edges):
    """
    Answer dependency and impact questions directly from graph edges.

    Supported questions:

- Which files depend on connection.php?
- Explain the dependency between login.php and connection.php
- Which files might be affected if connection.php is changed?
- What is the impact of modifying connection.php?
    """

    question_lower = question.lower()

    dependency_phrases = [
        "depend on",
        "depends on",
        "dependent on",
        "depend upon",
        "depends upon",
        "which files use",
        "what files use",
        "files importing",
        "files include",
        "who imports",
        "dependency between",
        "relationship between",
        "connection between",
        "explain the dependency",
    ]

    impact_phrases = [
        "affected",
        "impact",
        "what happens if",
        "changing",
        "change ",
        "changed",
        "modifying",
        "modified",
        "modify",
        "update ",
        "updated",
        "updating",
    ]

    is_impact_question = any(
        phrase in question_lower
        for phrase in impact_phrases
    )

    is_dependency_question = any(
        phrase in question_lower
        for phrase in dependency_phrases
    )

    if not is_dependency_question and not is_impact_question:
        return None

    filenames = extract_php_filenames(question)

    # Build node lookup.
    node_by_id = {
        str(node.get("id")): node
        for node in nodes
        if node.get("id") is not None
    }

    def find_file(filename):
        requested = normalize_path(filename)
        basename = requested.split("/")[-1]

        exact_matches = [
            node for node in nodes
            if normalize_path(get_node_path(node)) == requested
        ]

        if len(exact_matches) == 1:
            return exact_matches[0]

        if len(exact_matches) > 1:
            return None

        basename_matches = [
            node for node in nodes
            if normalize_path(get_node_path(node)).split("/")[-1]
            == basename
        ]

        if len(basename_matches) == 1:
            return basename_matches[0]

        return None

    # Only use DEPENDS_ON edges for these answers.
    dependency_edges = [
        edge for edge in edges
        if "DEPENDS_ON" in get_edge_relationship(edge)
    ]

    # --------------------------------------------------
    # CASE 1: IMPACT ANALYSIS
    # --------------------------------------------------

    if is_impact_question:

        if not filenames:
            return make_response(
                "Please mention the file you want to change.\n\n"
                "For example: Which files might be affected "
                "if connection.php is changed?"
            )

        if len(filenames) > 1:
            return make_response(
                "Please mention one target file at a time "
                "for impact analysis."
            )

        target_node = find_file(filenames[0])

        if not target_node:
            return make_response(
                f"The file `{filenames[0]}` could not be found "
                "uniquely in the current knowledge graph."
            )

        target_id = str(target_node["id"])
        target_path = get_node_path(target_node)

        # If A -> B, A depends on B.
        # Therefore, changing B may affect A.
        visited = {target_id}
        frontier = {target_id}

        affected_depth = {}
        impact_edges = []
        seen_edge_ids = set()

        for depth in range(1, MAX_IMPACT_DEPTH + 1):

            next_frontier = set()

            for edge in dependency_edges:

                source_id = str(edge.get("source", ""))
                destination_id = str(edge.get("target", ""))

                # Reverse dependency traversal.
                if destination_id not in frontier:
                    continue

                if source_id not in node_by_id:
                    continue

                if source_id in visited:
                    continue

                next_frontier.add(source_id)
                affected_depth[source_id] = depth

                edge_id = str(
                    edge.get("id", f"{source_id}->{destination_id}")
                )

                if edge_id not in seen_edge_ids:
                    impact_edges.append(edge)
                    seen_edge_ids.add(edge_id)

            next_frontier -= visited

            if not next_frontier:
                break

            visited.update(next_frontier)
            frontier = next_frontier

        direct_nodes = []
        indirect_nodes = []

        for node_id, depth in affected_depth.items():

            node = node_by_id[node_id]

            if depth == 1:
                direct_nodes.append(node)
            else:
                indirect_nodes.append(node)

        answer_parts = [
            f"## Impact analysis for `{target_path}`",
            "",
        ]

        if direct_nodes:
            answer_parts.extend([
                "**Directly affected files:**",
                *[
                    f"- `{get_node_path(node)}`"
                    for node in direct_nodes
                ],
                "",
            ])
        else:
            answer_parts.extend([
                "**Directly affected files:** None found.",
                "",
            ])

        if indirect_nodes:
            answer_parts.extend([
                "**Indirectly affected files:**",
                *[
                    f"- `{get_node_path(node)}`"
                    for node in indirect_nodes
                ],
                "",
            ])
        else:
            answer_parts.extend([
                "**Indirectly affected files:** None found.",
                "",
            ])

        if not affected_depth:
            answer_parts.append(
                "No incoming `DEPENDS_ON` relationships were found "
                "for this file in the current graph."
            )
        else:
            answer_parts.append(
                "These results are based on reverse `DEPENDS_ON` "
                "relationships in the knowledge graph. They indicate "
                "potential impact, not guaranteed runtime impact. "
                "Inspect the source code and tests before making changes."
            )

        affected_nodes = [
            node_by_id[node_id]
            for node_id in affected_depth
        ]

        return make_response(
            "\n".join(answer_parts),
            [target_node] + affected_nodes,
            impact_edges
        )

    # --------------------------------------------------
    # CASE 2: RELATIONSHIP BETWEEN TWO FILES
    # --------------------------------------------------

    if len(filenames) >= 2:

        first_node = find_file(filenames[0])
        second_node = find_file(filenames[1])

        if not first_node or not second_node:
            return make_response(
                "I could not uniquely identify both files in "
                "the current knowledge graph. Please check their names."
            )

        first_id = str(first_node["id"])
        second_id = str(second_node["id"])

        matching_edges = []

        for edge in dependency_edges:

            source_id = str(edge.get("source", ""))
            target_id = str(edge.get("target", ""))

            if (
                source_id == first_id and target_id == second_id
            ) or (
                source_id == second_id and target_id == first_id
            ):
                matching_edges.append(edge)

        first_path = get_node_path(first_node)
        second_path = get_node_path(second_node)

        if matching_edges:

            edge = matching_edges[0]

            source_id = str(edge.get("source", ""))
            target_id = str(edge.get("target", ""))

            source_name = get_node_path(node_by_id[source_id])
            target_name = get_node_path(node_by_id[target_id])

            answer = (
                f"## Dependency between `{first_path}` "
                f"and `{second_path}`\n\n"
                f"The knowledge graph contains a `DEPENDS_ON` "
                f"relationship:\n\n"
                f"**`{source_name}` → `{target_name}`**\n\n"
                f"This means `{source_name}` depends on "
                f"`{target_name}` according to the graph.\n\n"
                "The graph confirms the file-level relationship. "
                "It does not contain enough source-code detail to "
                "explain the exact statements or implementation."
            )

            return make_response(
                answer,
                [first_node, second_node],
                matching_edges
            )

        return make_response(
            f"No direct `DEPENDS_ON` relationship was found "
            f"between `{first_path}` and `{second_path}`. "
            "This does not rule out an indirect dependency."
        )

    # --------------------------------------------------
    # CASE 3: FILES DEPENDING ON ONE FILE
    # --------------------------------------------------

    if len(filenames) == 1:

        target_node = find_file(filenames[0])

        if not target_node:
            return make_response(
                f"The file `{filenames[0]}` could not be found "
                "uniquely in the current knowledge graph."
            )

        target_id = str(target_node["id"])
        target_path = get_node_path(target_node)

        dependent_nodes = []
        matched_edges = []
        seen_ids = set()

        for edge in dependency_edges:

            source_id = str(edge.get("source", ""))
            destination_id = str(edge.get("target", ""))

            if destination_id == target_id:

                source_node = node_by_id.get(source_id)

                if source_node and source_id not in seen_ids:
                    dependent_nodes.append(source_node)
                    matched_edges.append(edge)
                    seen_ids.add(source_id)

        if dependent_nodes:

            answer = (
                f"## Files that depend on `{target_path}`\n\n"
                + "\n".join(
                    f"- `{get_node_path(node)}`"
                    for node in dependent_nodes
                )
                + "\n\n"
                "The graph identifies these files as direct dependents."
            )

        else:

            answer = (
                f"No incoming `DEPENDS_ON` relationships to "
                f"`{target_path}` were found in the current graph."
            )

        return make_response(
            answer,
            [target_node] + dependent_nodes,
            matched_edges
        )

    return None


# --------------------------------------------------
# KEYWORD SEARCH
# --------------------------------------------------

def keyword_search(nodes, question, top_k=8):
    """Find graph nodes that match important words."""

    words = [
        word.lower().strip(".,?!:;()[]{}\"'")
        for word in question.split()
        if len(word) > 2
    ]

    scored = []

    for node in nodes:

        searchable_text = " ".join([
            str(node.get("label", "")),
            str(node.get("name", "")),
            str(node.get("type", "")),
            str(node.get("file", "")),
            str(node.get("path", "")),
            str(node.get("id", ""))
        ]).lower()

        score = sum(
            1 for word in words
            if word in searchable_text
        )

        if score > 0:
            scored.append((score, node))

    scored.sort(
        key=lambda item: item[0],
        reverse=True
    )

    return [
        node for _, node in scored[:top_k]
    ]


# --------------------------------------------------
# SUBGRAPH EXPANSION
# --------------------------------------------------

def build_subgraph(nodes, edges, seed_ids, hops=2):
    """Expand relevant nodes using graph relationships."""

    node_by_id = {
        str(node.get("id")): node
        for node in nodes
        if node.get("id") is not None
    }

    visited = {
        str(node_id)
        for node_id in seed_ids
        if str(node_id) in node_by_id
    }

    frontier = set(visited)

    for _ in range(hops):

        next_frontier = set()

        for edge in edges:

            source = str(edge.get("source", ""))
            target = str(edge.get("target", ""))

            if source in frontier and target in node_by_id:
                next_frontier.add(target)

            if target in frontier and source in node_by_id:
                next_frontier.add(source)

        next_frontier -= visited

        if not next_frontier:
            break

        visited.update(next_frontier)
        frontier = next_frontier

    relevant_nodes = [
        node_by_id[node_id]
        for node_id in visited
    ]

    relevant_edges = [
        edge for edge in edges
        if str(edge.get("source", "")) in visited
        and str(edge.get("target", "")) in visited
    ]

    return relevant_nodes, relevant_edges


# --------------------------------------------------
# GEMINI ERROR HANDLING
# --------------------------------------------------

def is_quota_error(exc):
    """Identify Gemini quota exhaustion."""

    message = str(exc).upper()

    return (
        "RESOURCE_EXHAUSTED" in message
        or "QUOTA_EXCEEDED" in message
        or "PER_DAY" in message
        or "429" in message
    )


def is_temporary_gemini_error(exc):
    """Identify retryable Gemini service errors."""

    if is_quota_error(exc):
        return False

    message = str(exc).upper()
    error_code = getattr(exc, "code", None)

    temporary_codes = {500, 502, 503, 504}

    temporary_messages = [
        "UNAVAILABLE",
        "SERVICE UNAVAILABLE",
        "INTERNAL SERVER ERROR",
        "GATEWAY TIMEOUT"
    ]

    return (
        error_code in temporary_codes
        or any(
            text in message
            for text in temporary_messages
        )
    )


async def generate_gemini_answer(client, prompt):
    """Generate Gemini response with timeout and limited retries."""

    for attempt in range(MAX_RETRIES + 1):

        try:

            print(
                f"[Gemini] Generating response "
                f"(attempt {attempt + 1}/{MAX_RETRIES + 1})..."
            )

            response = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=MODEL_NAME,
                    contents=prompt
                ),
                timeout=REQUEST_TIMEOUT
            )

            answer = response.text

            if not answer:
                raise RuntimeError(
                    "Gemini returned an empty response."
                )

            print("[Gemini] Response generated successfully.")

            return answer

        except asyncio.TimeoutError:

            if attempt < MAX_RETRIES:
                print("[Gemini] Timeout. Retrying once...")
                await asyncio.sleep(1)
                continue

            raise RuntimeError(
                f"Gemini request timed out after "
                f"{REQUEST_TIMEOUT} seconds."
            )

        except Exception as exc:

            if is_quota_error(exc):
                raise RuntimeError(
                    f"Gemini daily quota exhausted: {exc}"
                ) from exc

            if (
                attempt < MAX_RETRIES
                and is_temporary_gemini_error(exc)
            ):
                print(
                    f"[Gemini] Temporary error: {exc}. "
                    "Retrying once..."
                )

                await asyncio.sleep(2)
                continue

            raise RuntimeError(
                f"Gemini API request failed: {exc}"
            ) from exc

    raise RuntimeError(
        "Gemini could not generate a response."
    )


# --------------------------------------------------
# GRAPH STATISTICS FALLBACK
# --------------------------------------------------

def graph_statistics_fallback(question, nodes, edges):
    """
    Answer graph count and class-list questions directly
    using the complete graph.
    """

    q = question.lower().strip()

    class_nodes = [
        node for node in nodes
        if node.get("type", "").lower() == "class"
    ]

    file_nodes = [
        node for node in nodes
        if node.get("type", "").lower() == "file"
    ]

    # Total class count
    if (
        "how many" in q or "total number" in q or "count" in q
    ) and "class" in q:

        return (
            f"The complete repository graph contains "
            f"{len(class_nodes)} Class nodes."
        )

    # Total file count
    if (
        ("how many" in q or "total number" in q or "count" in q)
        and "file" in q
    ):

        return (
            f"The complete repository graph contains "
            f"{len(file_nodes)} File nodes."
        )

    # Total node count
    if (
        "total nodes" in q
        or "number of nodes" in q
        or "node count" in q
    ):

        return (
            f"The complete repository graph contains "
            f"{len(nodes)} nodes."
        )

    # Total relationship count
    if (
        "total relationships" in q
        or "number of relationships" in q
        or "relationship count" in q
        or "total edges" in q
    ):

        return (
            f"The complete repository graph contains "
            f"{len(edges)} relationships."
        )

    # List all classes and their defining files
    if (
        "list all classes" in q
        or "all classes" in q
        or "classes recorded" in q
        or "class names" in q
    ):

        if not class_nodes:
            return "No Class nodes were found in the repository graph."

        file_map = {
            node["id"]: node
            for node in file_nodes
        }

        
        definitions = {}

        file_map = {
            node["id"]: node
            for node in file_nodes
            if node.get("id")
        }

        class_ids = {
            node.get("id")
            for node in class_nodes
        }

        for edge in edges:

            if edge.get("type") != "DEFINED_IN":
                continue

            source = edge.get("source")
            target = edge.get("target")

            # Actual direction confirmed in Neo4j:
            # Class -> DEFINED_IN -> File

            if source in class_ids and target in file_map:
                definitions[source] = file_map[target]

        lines = [
            f"Total Class nodes: {len(class_nodes)}",
            "",
        ]

        for node in sorted(
            class_nodes,
            key=lambda item: (
                item.get("name")
                or item.get("label")
                or item.get("id", "")
            )
        ):

            class_name = (
                node.get("name")
                or node.get("label")
                or node.get("id")
            )

            defining_file = definitions.get(node.get("id"))

            file_name = (
    defining_file.get("label")
    or defining_file.get("path")
    or defining_file.get("shortLabel")
    or defining_file.get("name")
    or defining_file.get("id")
    if defining_file
    else "Defining file not found"
)

            lines.append(
                f"- {class_name} — {file_name}"
            )

        return "\n".join(lines)

    return None


# --------------------------------------------------
# MAIN GRAPHRAG QUERY
# --------------------------------------------------

async def graphrag_query(
    question,
    job_id,
    context_node_ids=None
):
    """
    Answer questions using the knowledge graph.

    Dependency and impact questions are answered directly
    from graph relationships before Gemini is called.
    """

    # 1. Retrieve graph.

    print(
        f"[GraphRAG] Retrieving graph for job: {job_id}"
    )

    graph = await get_full_graph(job_id)

    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])

    # 2. Handle empty graph.

    if not nodes:

        return make_response(
            "I couldn't find any nodes in the knowledge graph "
            "for this repository. Please check whether the graph "
            "was successfully created and saved."
        )

    print(
        f"[GraphRAG] Retrieved {len(nodes)} nodes "
        f"and {len(edges)} edges."
    )

    # 3. Try deterministic graph-based answers FIRST.

    statistics_result = graph_statistics_fallback(
        question,
        nodes,
        edges
    )

    if statistics_result is not None:

        print(
            "[GraphRAG] Answered using direct "
            "graph statistics fallback."
        )

        return make_response(
            statistics_result,
            nodes,
            edges
        )

    # 4. Try dependency and impact fallback.

    fallback_result = dependency_question_fallback(
        question,
        nodes,
        edges
    )

    if fallback_result is not None:

        print(
            "[GraphRAG] Answered using graph-based "
            "dependency/impact fallback."
        )

        return fallback_result

    # 5. Find relevant nodes.

    matched_nodes = keyword_search(
        nodes,
        question,
        top_k=8
    )

    seed_ids = [
        node["id"]
        for node in matched_nodes
        if node.get("id") is not None
    ]

    # 6. Include nodes selected in graph UI.

    if context_node_ids:

        seed_ids.extend(context_node_ids)

    seed_ids = list(
        dict.fromkeys(
            str(node_id)
            for node_id in seed_ids
        )
    )

    # 7. Expand relevant graph.

    relevant_nodes, relevant_edges = build_subgraph(
        nodes,
        edges,
        seed_ids,
        hops=2
    )

    if not relevant_nodes:
        relevant_nodes = nodes[:30]
        relevant_edges = edges[:50]

    print(
        f"[GraphRAG] Context contains "
        f"{len(relevant_nodes)} nodes and "
        f"{len(relevant_edges)} edges."
    )

    # 8. Prepare graph context.

    graph_context = {
        "nodes": relevant_nodes,
        "relationships": relevant_edges
    }

    context_text = json.dumps(
        graph_context,
        indent=2,
        default=str
    )

    # 9. Check API key.

    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:

        return make_response(
            "Gemini API key is missing. The knowledge graph "
            "was retrieved, but AI-generated answers are "
            "currently unavailable.",
            relevant_nodes,
            relevant_edges
        )

    # 10. Prepare prompt.

    prompt = f"""
{SYSTEM_PROMPT}

USER QUESTION:
{question}

KNOWLEDGE GRAPH CONTEXT:
{context_text}

Answer the user's question based on this graph.
Mention relevant node names, files and relationships where available.
If information is missing, explain the limitation.
"""

    # 11. Generate Gemini answer.

    try:

        client = genai.Client(
            api_key=api_key
        )

        answer = await generate_gemini_answer(
            client,
            prompt
        )

    except RuntimeError as exc:

        print(f"[Gemini] {exc}")

        if is_quota_error(exc):

            message = (
                "Gemini's daily API quota has been exhausted. "
                "Graph retrieval is working, but AI-generated "
                "answers are temporarily unavailable. "
                "Dependency and impact questions supported by "
                "the graph can still be answered using the "
                "graph-based fallback."
            )

        else:

            message = (
                "The knowledge graph was retrieved successfully, "
                "but Gemini could not generate an answer.\n\n"
                f"Reason: {str(exc)}"
            )

        answer = message

    # 12. Return API response.

    return make_response(
        answer,
        relevant_nodes,
        relevant_edges
    )