from pathlib import Path
import re
from typing import Optional

from services.proleap_service import parse_cobol, parse_cobol_content
from tree_sitter import Language


# Lazy-load Tree-sitter languages
_LANGUAGES = {}

# Matches active COPY statements in both free format and fixed format (cols 1-6 sequence area),
# while ignoring comment lines (* or / in col 7, or leading *>).
_COBOL_COPY_RE = re.compile(
    r"""(?im)^(?![ \t]*\*>)(?:[0-9 ]{6}(?![*/])[ \t]*|[ \t]*)COPY\s+["']?([A-Z0-9_.-]+)["']?"""
)


def _get_language(lang):
    """Load the Tree-sitter grammar for a supported language."""
    if lang in _LANGUAGES:
        return _LANGUAGES[lang]

    try:
        if lang == "python":
            import tree_sitter_python as ts_lang
            language = Language(ts_lang.language())

        elif lang == "javascript":
            import tree_sitter_javascript as ts_lang
            language = Language(ts_lang.language())

        elif lang == "typescript":
            import tree_sitter_typescript as ts_lang
            language = Language(ts_lang.language_typescript())

        elif lang == "go":
            import tree_sitter_go as ts_lang
            language = Language(ts_lang.language())

        elif lang == "rust":
            import tree_sitter_rust as ts_lang
            language = Language(ts_lang.language())

        elif lang == "php":
            import tree_sitter_php as ts_lang
            language = Language(ts_lang.language_php())

        else:
            return None

        _LANGUAGES[lang] = language
        return language

    except Exception as e:
        print(f"Language loading error for {lang}: {e}")
        return None


def parse_file(file_info: dict) -> dict:
    """
    Parse a source file using ProLeap (COBOL) or Tree-sitter.

    Supports both full_path (local file/debug) and content + repo_root
    (from git_service) so ProLeap resolves sibling and nested COPY books.
    """
    lang = (file_info.get("language") or "").lower()

    # ---------------------------------------------------------
    # COBOL PARSER
    # ---------------------------------------------------------
    if lang == "cobol":
        content = file_info.get("content", "")
        filename = file_info.get("path", "source.cbl")
        full_path = file_info.get("full_path")
        source_format = file_info.get("source_format", "FIXED")
        repo_root = file_info.get("repo_root")
        copybook_dir = file_info.get("copybook_dir")

        # Fallback: if full_path wasn't explicitly set but path exists on disk, use it
        if not full_path and filename and Path(filename).is_file():
            full_path = str(Path(filename).resolve())

        if not content and full_path and Path(full_path).is_file():
            content = Path(full_path).read_text(
                encoding="utf-8", errors="replace"
            )

        copybook_dirs = [
            d for d in (repo_root, copybook_dir) if d
        ] or None

        # Extract COPY dependencies upfront so they are preserved even if parsing fails.
        imports = []
        for match in _COBOL_COPY_RE.finditer(content):
            copybook = match.group(1)
            if copybook not in imports:
                imports.append(copybook)

        try:
            if full_path:
                parsed = parse_cobol(
                    file_path=full_path,
                    source_format=source_format,
                    copybook_dirs=copybook_dirs,
                )
            else:
                parsed = parse_cobol_content(
                    content=content,
                    filename=filename,
                    source_format=source_format,
                    copybook_dir=copybook_dir,
                    copybook_dirs=copybook_dirs,
                )

            if parsed.get("status") != "success":
                raise RuntimeError(
                    parsed.get("error", "ProLeap parsing failed")
                )

            functions = []
            variables = []
            source_lines = content.splitlines()
            total_lines = len(source_lines)

            for compilation_unit in parsed.get("compilationUnits", []):
                for program in compilation_unit.get("programs", []):
                    raw_paragraphs = [
                        p for p in program.get("paragraphs", []) if p.get("name")
                    ]
                    raw_paragraphs.sort(key=lambda p: p.get("line") or 1)

                    for idx, paragraph in enumerate(raw_paragraphs):
                        name = paragraph["name"]
                        line_start = paragraph.get("line") or 1

                        if idx + 1 < len(raw_paragraphs):
                            next_line = raw_paragraphs[idx + 1].get("line") or line_start
                            line_end = max(line_start, next_line - 1)
                        else:
                            line_end = max(line_start, total_lines)

                        if source_lines and 1 <= line_start <= total_lines:
                            para_lines = source_lines[line_start - 1 : line_end]
                            body = "\n".join(para_lines)
                            preview = "\n".join(para_lines[:10])
                        else:
                            body = ""
                            preview = f"COBOL paragraph: {name}"

                        functions.append({
                            "name": name,
                            "line_start": line_start,
                            "line_end": line_end,
                            "body": body,
                            "preview": preview,
                            "parent_class": None,
                            "calls": list(dict.fromkeys(
                                call
                                for call in (paragraph.get("calls") or [])
                                if call
                            )),
                        })

                    for variable in program.get("variables", []):
                        variables.append({
                            "name": variable.get("name"),
                            "level": variable.get("level"),
                            "type": variable.get("type"),
                            "line": variable.get("line"),
                        })

            return {
                "functions": functions,
                "classes": [],
                "imports": imports,
                "variables": variables,
            }

        except Exception as e:
            print(
                f"ProLeap COBOL parsing error for "
                f"{file_info.get('path', 'unknown')}: {e}"
            )

            return {
                "functions": [],
                "classes": [],
                "imports": imports,
                "variables": [],
                "parse_error": str(e),
            }

    # ---------------------------------------------------------
    # OTHER LANGUAGE PARSERS
    # ---------------------------------------------------------
    language = _get_language(lang)

    if language is None:
        return _regex_parse(file_info)

    try:
        from tree_sitter import Parser

        parser = Parser(language)
        source = file_info.get("content", "").encode("utf-8")
        tree = parser.parse(source)

        if lang == "php":
            print("[PHP-DEBUG] Root node:", tree.root_node.type)
            print("[PHP-DEBUG] Has errors:", tree.root_node.has_error)

        result = _walk_tree(tree, source, lang)

        if lang == "php":
            regex_result = _regex_parse(file_info)

            def merge_named_items(tree_items, regex_items):
                merged = list(tree_items)
                known = {item.get("name") for item in merged}

                for item in regex_items:
                    if item.get("name") not in known:
                        merged.append(item)
                        known.add(item.get("name"))

                return merged

            result["functions"] = merge_named_items(
                result["functions"],
                regex_result["functions"]
            )

            result["classes"] = merge_named_items(
                result["classes"],
                regex_result["classes"]
            )

            result["imports"] = list(dict.fromkeys(
                result["imports"] + regex_result["imports"]
            ))

            if (
                not result["functions"]
                and not result["classes"]
                and result["imports"]
            ):
                print(
                    f"[PHP-DEBUG] PHP dependencies detected in "
                    f"{file_info.get('path', 'unknown')}: "
                    f"{len(result['imports'])} imports."
                )

        return result

    except Exception as e:
        print(f"Tree-sitter parsing error for {lang}: {e}")
        return _regex_parse(file_info)


def _walk_tree(tree, source: bytes, lang: str) -> dict:
    """Walk the syntax tree and extract code relationships."""
    functions = []
    classes = []
    imports = []

    def get_text(node):
        return source[node.start_byte:node.end_byte].decode(
            "utf-8", errors="ignore"
        )

    def walk(node, parent_class=None):

        # Function and method definitions
        function_types = {
            "function_definition",
            "async_function_definition",
            "function_declaration",
            "method_definition",
            "method_declaration",
            "arrow_function",
            "function_item",
            "func_literal",
        }

        if node.type in function_types:
            name_node = node.child_by_field_name("name")

            if name_node:
                body = get_text(node)

                functions.append({
                    "name": get_text(name_node),
                    "line_start": node.start_point[0] + 1,
                    "line_end": node.end_point[0] + 1,
                    "body": body,
                    "preview": "\n".join(body.split("\n")[:10]),
                    "parent_class": parent_class,
                    "calls": extract_calls(body, lang),
                })

        # Class, interface, trait, enum and struct definitions
        class_types = {
            "class_definition",
            "class_declaration",
            "interface_declaration",
            "trait_declaration",
            "enum_declaration",
            "struct_item",
            "type_declaration",
            "impl_item",
        }

        if node.type in class_types:
            name_node = node.child_by_field_name("name")

            if name_node:
                class_name = get_text(name_node)
                class_body = get_text(node)
                parents = []

                if lang == "php":
                    extends_match = re.search(
                        r"\bextends\s+([\\\w]+)",
                        class_body
                    )

                    if extends_match:
                        parents.append(extends_match.group(1))

                    implements_match = re.search(
                        r"\bimplements\s+([\\\w,\s]+)",
                        class_body
                    )

                    if implements_match:
                        parents.extend(
                            p.strip()
                            for p in implements_match.group(1).split(",")
                            if p.strip()
                        )

                elif node.type == "class_definition":
                    bases = (
                        node.child_by_field_name("superclasses")
                        or node.child_by_field_name("bases")
                    )

                    if bases:
                        for child in bases.children:
                            if child.type not in (",", "(", ")"):
                                value = get_text(child).strip()

                                if value:
                                    parents.append(value)

                elif node.type == "class_declaration":
                    for child in node.children:
                        if child.type == "class_heritage":
                            for sub in child.children:
                                if sub.type == "identifier":
                                    parents.append(get_text(sub))

                classes.append({
                    "name": class_name,
                    "line_start": node.start_point[0] + 1,
                    "line_end": node.end_point[0] + 1,
                    "parents": list(set(parents)),
                })

                for child in node.children:
                    walk(child, parent_class=class_name)

                return

        # Import statements
        import_types = {
            "import_statement",
            "import_from_statement",
            "import_declaration",
            "export_statement",
            "use_declaration",
            "import_spec",
            "namespace_use_declaration",
        }

        if node.type in import_types:
            imp = extract_import(node, lang, get_text)

            if imp:
                imports.append(imp)

        for child in node.children:
            walk(child, parent_class)

    walk(tree.root_node)

    return {
        "functions": functions,
        "classes": classes,
        "imports": list(set(i for i in imports if i)),
    }


def _regex_parse(file_info: dict) -> dict:
    """Regex-based fallback parser."""
    content = file_info.get("content", "")
    lang = file_info.get("language", "")

    functions = []
    classes = []
    imports = []

    # Python
    if lang == "python":

        for m in re.finditer(
            r"^(?:async\s+)?def\s+(\w+)\s*\(",
            content,
            re.MULTILINE
        ):
            line = content[:m.start()].count("\n") + 1

            functions.append({
                "name": m.group(1),
                "line_start": line,
                "line_end": line + 5,
                "body": "",
                "preview": "",
                "parent_class": None,
                "calls": [],
            })

        for m in re.finditer(
            r"^class\s+(\w+)\s*(?:\(([^)]*)\))?",
            content,
            re.MULTILINE
        ):
            line = content[:m.start()].count("\n") + 1

            parents = (
                [p.strip() for p in m.group(2).split(",")]
                if m.group(2)
                else []
            )

            parents = [
                p for p in parents
                if p and p != "object"
            ]

            classes.append({
                "name": m.group(1),
                "line_start": line,
                "line_end": line + 10,
                "parents": parents,
            })

        for m in re.finditer(
            r"^(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))",
            content,
            re.MULTILINE
        ):
            mod = (m.group(1) or m.group(2)).split(".")[0]
            imports.append(mod)

    # JavaScript and TypeScript
    elif lang in ("javascript", "typescript"):

        for m in re.finditer(
            r"(?:function\s+(\w+)|(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?\()",
            content
        ):
            name = m.group(1) or m.group(2)

            if name:
                line = content[:m.start()].count("\n") + 1

                functions.append({
                    "name": name,
                    "line_start": line,
                    "line_end": line + 5,
                    "body": "",
                    "preview": "",
                    "parent_class": None,
                    "calls": [],
                })

        for m in re.finditer(
            r"class\s+(\w+)(?:\s+extends\s+(\w+))?",
            content
        ):
            line = content[:m.start()].count("\n") + 1
            parents = [m.group(2)] if m.group(2) else []

            classes.append({
                "name": m.group(1),
                "line_start": line,
                "line_end": line + 10,
                "parents": parents,
            })

        for m in re.finditer(
            r"""(?:import|require)\s*\(?['"]([^'"]+)['"]""",
            content
        ):
            pkg = m.group(1)

            if not pkg.startswith("."):
                imports.append(pkg.split("/")[0])

    # PHP
    elif lang == "php":

        for m in re.finditer(
            r"\bfunction\s*&?\s*([a-zA-Z_]\w*)\s*\(",
            content,
            re.IGNORECASE
        ):
            line = content[:m.start()].count("\n") + 1

            functions.append({
                "name": m.group(1),
                "line_start": line,
                "line_end": line + 10,
                "body": "",
                "preview": "",
                "parent_class": None,
                "calls": [],
            })

        for m in re.finditer(
            r"\b(class|interface|trait|enum)\s+([a-zA-Z_]\w*)"
            r"(?:\s+extends\s+([\\\w]+))?",
            content,
            re.IGNORECASE
        ):
            line = content[:m.start()].count("\n") + 1
            parents = [m.group(3)] if m.group(3) else []

            classes.append({
                "name": m.group(2),
                "line_start": line,
                "line_end": line + 15,
                "parents": parents,
            })

        for m in re.finditer(
            r"^\s*use\s+(?!function\b|const\b)([^;]+);",
            content,
            re.MULTILINE
        ):
            imported = m.group(1).strip()
            grouped = re.match(r"(.+)\\\{(.+)\}", imported)

            if grouped:
                prefix = grouped.group(1)
                names = grouped.group(2).split(",")

                for name in names:
                    name = name.strip().split(" as ")[0].strip()
                    if name:
                        imports.append(f"{prefix}\\{name}")
            else:
                imported = imported.split(" as ")[0].strip()
                if imported:
                    imports.append(imported)

        for m in re.finditer(
            r"""\b(?:include|include_once|require|require_once)\s*\(?\s*['"]([^'"]+)['"]""",
            content,
            re.IGNORECASE,
        ):
            dependency = m.group(1).strip()
            if dependency:
                imports.append(dependency)

    return {
        "functions": functions,
        "classes": classes,
        "imports": list(set(imports)),
    }


PYTHON_BUILTINS = {
    "print", "len", "range", "str", "int", "float", "list", "dict",
    "set", "tuple", "type", "isinstance", "hasattr", "getattr",
    "setattr", "super", "enumerate", "zip", "map", "filter",
    "sorted", "reversed", "open", "bool", "bytes", "repr",
    "format", "input", "abs", "max", "min", "sum", "any",
    "all", "iter", "next", "vars", "dir", "id", "hash",
}


def extract_calls(body: str, lang: str) -> list:
    """Extract called function names from a function body."""

    if lang == "python":
        calls = re.findall(
            r"\b([a-z_][a-zA-Z0-9_]*)\s*\(",
            body
        )

        return [
            c for c in set(calls)
            if c not in PYTHON_BUILTINS and len(c) > 2
        ]

    elif lang in ("javascript", "typescript"):
        calls = re.findall(
            r"\b([a-z_$][a-zA-Z0-9_$]*)\s*\(",
            body
        )

        js_builtins = {
            "if", "for", "while", "switch", "catch",
            "require", "console",
        }

        return [
            c for c in set(calls)
            if c not in js_builtins and len(c) > 2
        ]

    elif lang == "php":
        calls = re.findall(
            r"(?<!function\s)\b([a-zA-Z_]\w*)\s*\(",
            body
        )

        php_builtins = {
            "if", "for", "foreach", "while", "switch",
            "catch", "isset", "empty", "array", "echo",
            "print", "include", "require", "return",
            "function", "new", "match",
        }

        return [
            c for c in set(calls)
            if c.lower() not in php_builtins and len(c) > 2
        ]

    return []


def extract_import(
    node,
    lang: str,
    get_text
) -> Optional[str]:

    text = get_text(node)

    if lang == "python":
        m = re.match(
            r"from\s+([\w.]+)\s+import|import\s+([\w.]+)",
            text
        )

        if m:
            return (m.group(1) or m.group(2)).split(".")[0]

    elif lang in ("javascript", "typescript"):
        m = re.search(
            r"from\s+['\"]([^'\"]+)['\"]|require\(['\"]([^'\"]+)['\"]\)",
            text
        )

        if m:
            pkg = m.group(1) or m.group(2)

            if not pkg.startswith("."):
                return pkg.split("/")[0].lstrip("@")

            return pkg

    elif lang == "rust":
        m = re.match(r"use\s+([\w:]+)", text)

        if m:
            return m.group(1).split("::")[0]

    elif lang == "go":
        m = re.search(r'"([^"]+)"', text)

        if m:
            parts = m.group(1).split("/")

            if len(parts) > 1:
                return parts[-1]

            return parts[0]

    elif lang == "php":
        m = re.search(
            r"\buse\s+(?!function\b|const\b)([^;]+);",
            text
        )

        if m:
            imported = m.group(1).strip()
            imported = imported.split(" as ")[0].strip()

            if imported:
                return imported

    return None