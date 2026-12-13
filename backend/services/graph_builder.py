import os
from typing import Dict, List, Optional


def _make_file_id(path: str) -> str:
    return (
        "file_"
        + path.replace("\\", "_")
        .replace("/", "_")
        .replace(".", "_")
        .replace("-", "_")
    )


def _short_label(label: str, max_len: int = 24) -> str:
    short = label.split("/")[-1] if "/" in label else label
    short = short.split("\\")[-1]
    return short[:max_len] + "…" if len(short) > max_len else short


def _normalize_path(path: str) -> str:
    """Normalize a repository-relative path for matching."""
    return os.path.normpath(path.replace("\\", "/")).replace("\\", "/").lstrip("./")


def _resolve_local_file(
    current_file: str,
    import_name: str,
    file_paths: Dict[str, str],
    basename_map: Dict[str, List[str]],
) -> Optional[str]:
    """
    Resolve an imported path to a file in the repository.

    Resolution order:
    1. Relative to the current file.
    2. Relative to repository root.
    3. Unique basename match.
    """
    if not import_name:
        return None

    cleaned = import_name.strip().replace("\\", "/")
    if not cleaned or "://" in cleaned:
        return None

    candidates = [
        os.path.normpath(
            os.path.join(os.path.dirname(current_file), cleaned)
        ).replace("\\", "/"),
        os.path.normpath(cleaned).replace("\\", "/"),
    ]

    for candidate in candidates:
        normalized = _normalize_path(candidate)
        if normalized in file_paths:
            return file_paths[normalized]

    basename = cleaned.split("/")[-1].lower()
    matches = basename_map.get(basename, [])
    return matches[0] if len(matches) == 1 else None


def build_graph(repo_path: str, files: list, parsed: list) -> dict:
    """
    Build a knowledge graph from parsed source files.

    COBOL support:
    - Paragraphs are represented as Function nodes.
    - COBOL data items are represented as Variable nodes.
    - FILLER entries (unnamed data items) are skipped as graph nodes.
    - COBOL paragraph extraction is not limited by the normal 50-function cap.
    """
    nodes: Dict[str, dict] = {}
    edges: List[dict] = []
    edge_set = set()

    func_by_name: Dict[str, List[str]] = {}
    class_by_name: Dict[str, str] = {}
    module_ids: Dict[str, str] = {}

    file_function_map = {}
    file_class_map = {}

    file_paths: Dict[str, str] = {}
    basename_map: Dict[str, List[str]] = {}

    for file_info in files:
        path = _normalize_path(file_info["path"])
        fid = _make_file_id(file_info["path"])
        file_paths[path] = fid
        basename = path.split("/")[-1].lower()
        basename_map.setdefault(basename, []).append(fid)

    def add_node(node_id, node_type, label, **kwargs):
        if node_id not in nodes:
            nodes[node_id] = {
                "id": node_id,
                "type": node_type,
                "label": label,
                "shortLabel": _short_label(str(label)),
                **kwargs,
            }

    def add_edge(from_id, to_id, edge_type):
        if from_id not in nodes or to_id not in nodes:
            return
        if from_id == to_id:
            return

        key = (from_id, to_id, edge_type)
        if key in edge_set:
            return

        edge_set.add(key)
        edges.append({
            "id": f"e_{len(edges)}",
            "source": from_id,
            "target": to_id,
            "type": edge_type,
        })

    # 1. Create file nodes.
    for file_info in files:
        fid = _make_file_id(file_info["path"])
        add_node(
            fid,
            "File",
            file_info["path"],
            language=file_info["language"],
            lines=file_info["lines"],
        )

    # 2. Create class nodes.
    for file_info, parse_result in zip(files, parsed):
        fid = _make_file_id(file_info["path"])
        file_class_map[fid] = {}

        for cls in parse_result.get("classes", []):
            class_name = cls.get("name")
            if not class_name:
                continue

            cid = f"cls_{class_name}_{fid}"[:120]
            add_node(
                cid,
                "Class",
                class_name,
                file=file_info["path"],
                language=file_info["language"],
                lineStart=cls.get("line_start", 1),
                lineEnd=cls.get("line_end", cls.get("line_start", 1)),
            )

            file_class_map[fid][class_name] = cid
            class_by_name.setdefault(class_name, cid)
            add_edge(cid, fid, "DEFINED_IN")

    # 3. Create inheritance relationships.
    for file_info, parse_result in zip(files, parsed):
        fid = _make_file_id(file_info["path"])

        for cls in parse_result.get("classes", []):
            cid = file_class_map.get(fid, {}).get(cls.get("name"))
            if not cid:
                continue

            for parent in cls.get("parents", []):
                parent_id = class_by_name.get(parent)
                if parent_id:
                    add_edge(cid, parent_id, "INHERITS_FROM")

    # 4. Create function nodes (COBOL paragraphs are functions here).
    MAX_FN_PER_FILE = 50

    for file_info, parse_result in zip(files, parsed):
        fid = _make_file_id(file_info["path"])
        file_function_map[fid] = {}

        is_cobol = (file_info.get("language") or "").lower() == "cobol"
        functions = parse_result.get("functions", [])
        selected_functions = functions if is_cobol else functions[:MAX_FN_PER_FILE]

        for fn in selected_functions:
            function_name = fn.get("name")
            if not function_name:
                continue

            line_start = fn.get("line_start", 1)
            # Include line in the ID to avoid collisions if a language permits
            # repeated function/paragraph names in the same file.
            fn_id = f"fn_{function_name}_{line_start}_{fid}"[:120]

            add_node(
                fn_id,
                "Function",
                function_name,
                file=file_info["path"],
                language=file_info["language"],
                lineStart=line_start,
                lineEnd=fn.get("line_end", line_start),
                sourcePreview=fn.get("preview", ""),
            )

            # Keep the first mapping for a repeated name so CALLS resolution
            # remains deterministic and does not overwrite an earlier node.
            file_function_map[fid].setdefault(function_name, fn_id)
            func_by_name.setdefault(function_name, []).append(fn_id)

            add_edge(fn_id, fid, "DEFINED_IN")

            parent_class = fn.get("parent_class")
            if parent_class:
                parent_id = file_class_map.get(fid, {}).get(parent_class)
                if parent_id:
                    add_edge(fn_id, parent_id, "BELONGS_TO")

    # 5. Create COBOL variable/data-item nodes.
    for file_info, parse_result in zip(files, parsed):
        if (file_info.get("language") or "").lower() != "cobol":
            continue

        fid = _make_file_id(file_info["path"])

        for index, variable in enumerate(parse_result.get("variables", [])):
            variable_name = variable.get("name")

            # FILLER data descriptions have no usable identifier.
            if not variable_name or str(variable_name).upper() == "FILLER":
                continue

            line = variable.get("line")
            level = variable.get("level")
            variable_type = variable.get("type", "UNKNOWN")

            # Include index to keep repeated COBOL names distinct.
            var_id = f"var_{variable_name}_{line or 0}_{index}_{fid}"[:120]

            add_node(
                var_id,
                "Variable",
                variable_name,
                file=file_info["path"],
                language="cobol",
                line=line,
                level=level,
                dataType=variable_type,
            )
            add_edge(var_id, fid, "DEFINED_IN")

    # 6. Separate local file dependencies from external modules.
    all_imports = set()
    local_dependencies = []

    for file_info, parse_result in zip(files, parsed):
        current_path = _normalize_path(file_info["path"])
        fid = _make_file_id(file_info["path"])

        for imp in parse_result.get("imports", []):
            if not imp:
                continue

            target_fid = _resolve_local_file(
                current_path,
                imp,
                file_paths,
                basename_map,
            )

            if target_fid:
                local_dependencies.append((fid, target_fid, imp))
            else:
                all_imports.add(imp)

    # Create external Module nodes only.
    for mod_name in all_imports:
        mid = f"mod_{mod_name[:60]}"
        add_node(
            mid,
            "Module",
            mod_name,
            purpose="external dependency",
        )
        module_ids[mod_name] = mid

    # 7. Create function/paragraph call relationships.
    for file_info, parse_result in zip(files, parsed):
        fid = _make_file_id(file_info["path"])
        is_cobol = (file_info.get("language") or "").lower() == "cobol"
        functions = parse_result.get("functions", [])
        selected_functions = functions if is_cobol else functions[:MAX_FN_PER_FILE]

        for fn in selected_functions:
            source_id = file_function_map.get(fid, {}).get(fn.get("name"))
            if not source_id:
                continue

            for call in fn.get("calls", []):
                candidates = func_by_name.get(call, [])
                same_file_target = file_function_map.get(fid, {}).get(call)

                if same_file_target:
                    add_edge(source_id, same_file_target, "CALLS")
                elif len(candidates) == 1:
                    add_edge(source_id, candidates[0], "CALLS")

    # 8. Connect files to external dependencies.
    for file_info, parse_result in zip(files, parsed):
        fid = _make_file_id(file_info["path"])
        for imp in parse_result.get("imports", []):
            if imp in module_ids:
                add_edge(fid, module_ids[imp], "DEPENDS_ON")

    # 9. Connect files to local included/imported files.
    for source_id, target_id, import_name in local_dependencies:
        add_edge(source_id, target_id, "DEPENDS_ON")

    # 10. Connect files to imported local classes when possible.
    for file_info, parse_result in zip(files, parsed):
        fid = _make_file_id(file_info["path"])

        for imp in parse_result.get("imports", []):
            current_path = _normalize_path(file_info["path"])
            local_target = _resolve_local_file(
                current_path,
                imp,
                file_paths,
                basename_map,
            )
            if local_target:
                continue

            imported_name = imp.replace("\\", "/").split("/")[-1]
            imported_name = os.path.splitext(imported_name)[0]
            target_id = class_by_name.get(imported_name)

            if target_id:
                add_edge(fid, target_id, "IMPORTS")

    result = {
        "nodes": list(nodes.values()),
        "edges": edges,
    }

    print(
        f"[graph] Files: {len(files)}, "
        f"Nodes: {len(nodes)}, Edges: {len(edges)}"
    )
    print(
        f"[graph] Functions: "
        f"{sum(1 for n in nodes.values() if n['type'] == 'Function')}"
    )
    print(
        f"[graph] Classes: "
        f"{sum(1 for n in nodes.values() if n['type'] == 'Class')}"
    )
    print(
        f"[graph] Variables: "
        f"{sum(1 for n in nodes.values() if n['type'] == 'Variable')}"
    )
    print(
        f"[graph] Local file dependencies: "
        f"{sum(1 for e in edges if e['type'] == 'DEPENDS_ON' and e['target'].startswith('file_'))}"
    )

    return result
