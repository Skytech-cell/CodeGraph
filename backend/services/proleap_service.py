import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
PARSER_DIR = BACKEND_DIR / "proleap-parser"

CLASSES_DIR = PARSER_DIR / "target" / "classes"
CLASSPATH_FILE = PARSER_DIR / "target" / "classpath.txt"

COPYBOOK_EXTS = {".cpy", ".copy", ".cbx"}

_SCREEN_OPTION = (
    r"(?:(?:FOREGROUND-COLOR|BACKGROUND-COLOR)\s+\S+"
    r"|HIGHLIGHT|LOWLIGHT|BLINK|REVERSE-VIDEO|UNDERLINE|BELL)"
)

_LITERAL = r"""(?:"(?:[^"\n]|"")*"|'(?:[^'\n]|'')*')"""
_CONT_SEP = r"(?:[ \t]*(?:\r?\n(?:.{6})?[ \t]*)?)"
_LITERAL_CONCAT = re.compile(
    r"(" + _LITERAL + r")(?:" + _CONT_SEP + r"&" + _CONT_SEP + _LITERAL + r")+",
    re.IGNORECASE,
)

_SOURCE_DIRECTIVE = re.compile(
    r"^(?:.{6})?[ \t]*>>\s*SOURCE\s+(?:FORMAT\s+(?:IS\s+)?)?(FREE|VARIABLE|FIXED)\b",
    re.IGNORECASE | re.MULTILINE,
)

_COPY_REF_RE = re.compile(
    r"""(?im)^(?![ \t]*\*>)(?:[0-9 ]{6}(?![*/])[ \t]*|[ \t]*)COPY\s+["']?([A-Z0-9_.-]+)["']?"""
)

_COMPAT_RULES = [
    (re.compile(r"^(?:.{6})?[ \t]*>>[^\n]*", re.MULTILINE), ""),
    (
        re.compile(
            r"\bREPOSITORY\s*\.(?:\s*FUNCTION\s+ALL\s+INTRINSIC\s*\.)?",
            re.IGNORECASE,
        ),
        "",
    ),
    (re.compile(r"\bFUNCTION\s+ALL\s+INTRINSIC\s*\.", re.IGNORECASE), ""),
    (
        re.compile(
            r"\bSET\s+ENVIRONMENT\s+" + _LITERAL + r"\s+TO\s+" + _LITERAL + r"\s*\.?",
            re.IGNORECASE,
        ),
        "",
    ),
    # GNU COBOL date/environment/argument ACCEPT syntax (single- or multi-line).
    (
        re.compile(
            r"(?im)^(?:.{6})?[ \t]*"
            r"ACCEPT[ \t]+[A-Z0-9-]+"
            r"[ \t]*(?:\r?\n(?:.{6})?[ \t]*)?"
            r"FROM[ \t]+"
            r"(?:DATE[ \t]+YYYYMMDD|DAY[ \t]+YYYYDDD|"
            r"ENVIRONMENT(?:-VALUE|-NAME)?|COMMAND-LINE|"
            r"ARGUMENT-(?:NUMBER|VALUE))\b[^\r\n]*"
        ),
        "           CONTINUE",
    ),
    (re.compile(r"\bEXIT\s+PERFORM\s+CYCLE\b", re.IGNORECASE), "CONTINUE"),
    (re.compile(r"\bEXIT\s+(?:PARAGRAPH|SECTION|PERFORM)\b", re.IGNORECASE), "CONTINUE"),
    (re.compile(r"\bAT\s+LINE\s+\S+\s+COLUMN\s+\S+", re.IGNORECASE), ""),
    (
        re.compile(
            r"\bWITH\s+" + _SCREEN_OPTION + r"(?:\s+" + _SCREEN_OPTION + r")*",
            re.IGNORECASE,
        ),
        "",
    ),

    # GNU COBOL binary storage extensions: preserve declaration structure.
    (
        re.compile(
            r"\bBINARY-(?:CHAR|SHORT|LONG|DOUBLE)(?:\s+(?:SIGNED|UNSIGNED))?\b",
            re.IGNORECASE,
        ),
        "COMP-5",
    ),

    # Normalize user-defined function boundaries for ProLeap's program parser.
    (re.compile(r"\bFUNCTION-ID\b", re.IGNORECASE), "PROGRAM-ID"),
    (re.compile(r"\bEND\s+FUNCTION\b", re.IGNORECASE), "END PROGRAM"),

    # Remove the optional configuration heading unsupported in this source.
    (re.compile(r"\bCONFIGURATION\s+SECTION\s*\.", re.IGNORECASE), ""),

    # ProLeap compatibility: GNU COBOL variable-length linkage declaration.
    (re.compile(r"\bPIC\s+X\s+ANY\s+LENGTH\b", re.IGNORECASE), "PIC X(256)"),

    # Expand abbreviated combined relation condition.
    (re.compile(
        r"""(\bIF\s+)([A-Za-z0-9-]+\([^)]*\))(\s*=\s*("[^"]*"|'[^']*'))(\s+OR\s+)(("[^"]*"|'[^']*'))""",
        re.IGNORECASE
    ), r"\1\2\3\5\2 = \6"),

    # ProLeap compatibility: TRIM with explicit LEADING or TRAILING argument.
    (re.compile(r"(\bTRIM\s*\([^,()]+)\s*,\s*LEADING(\s*\))", re.IGNORECASE), r"\1\2"),
    (
        re.compile(
            r"(?i)TRIM[ \t]*\([ \t]*([A-Z0-9-]+)"
            r"[ \t]*,[ \t]*TRAILING[ \t]*\)"
        ),
        r"\1",
    ),

    # Restore fixed-format code positioning after CONFIGURATION SECTION removal.
    (re.compile(r"(?m)^INPUT-OUTPUT SECTION\.", re.IGNORECASE), "       INPUT-OUTPUT SECTION."),

    # ProLeap compatibility: named constants in screen VALUE clauses.
    (re.compile(r"\bVALUE\s+LD-[A-Za-z0-9-]+\b", re.IGNORECASE), "VALUE SPACE"),
    (
        re.compile(
            r"(?im)^(.{6}[ \t]*05\b[^\r\n]*?\bVALUE[ \t]+)"
            r"WS-OS-Lib-Type-CONST\b"
        ),
        r"\1SPACE",
    ),

    # ProLeap compatibility: LENGTH expression in PERFORM VARYING FROM.
    (re.compile(
        r"(\bPERFORM\s+VARYING\s+[A-Za-z0-9-]+\s+FROM\s+)LENGTH\s*\(\s*L-Src-Fn-TXT\s*\)",
        re.IGNORECASE
    ), r"\g<1>256"),
]


def _resolve_format(text: str, requested_format: str | None) -> str:
    """Honor an in-file source directive, otherwise detect VARIABLE vs FIXED."""
    match = _SOURCE_DIRECTIVE.search(text)
    if match:
        detected = match.group(1).upper()
        return "VARIABLE" if detected in {"FREE", "VARIABLE"} else "FIXED"

    fmt = (requested_format or "FIXED").upper()
    if fmt == "FIXED":
        for line in text.splitlines()[:60]:
            stripped = line.rstrip()
            if not stripped:
                continue
            prefix = stripped[:6]
            if prefix.strip() and not prefix.strip().isdigit():
                return "VARIABLE"
            if len(stripped) > 72:
                return "VARIABLE"
    return fmt


def _keep_lines(matched: str, replacement: str) -> str:
    """Preserve the number of lines spanned by a replacement."""
    newlines = matched.count("\n")
    if newlines:
        return replacement + "\n" * newlines + (" " * 11 if replacement else "")
    return replacement


def _join_literal_concat(match: re.Match) -> str:
    """Combine COBOL literals joined with & into one literal."""
    literals = re.findall(_LITERAL, match.group(0))
    parts = []
    for literal in literals:
        quote = literal[0]
        value = literal[1:-1]
        value = value.replace(quote * 2, quote)
        parts.append(value)
    combined = "".join(parts)
    replacement = "'" + combined.replace("'", "''") + "'"
    return _keep_lines(match.group(0), replacement)


def _apply_compat(text: str) -> str:
    """Apply parse-only compatibility changes to a temporary COBOL copy."""
    text = text.encode("ascii", "replace").decode("ascii")

    # Strip inline *> comments outside string literals.
    text = re.sub(
        _LITERAL + r"|\*>[^\n]*",
        lambda m: m.group(0) if m.group(0)[0] in {'"', "'"} else "",
        text,
    )

    # Join concatenated literals into a single literal while keeping line count intact.
    text = _LITERAL_CONCAT.sub(_join_literal_concat, text)

    # Neutralize repeated equals inside literals.
    text = re.sub(
        _LITERAL,
        lambda m: re.sub(r"={2,}", lambda x: "-" * len(x.group(0)), m.group(0)),
        text,
    )

    for pattern, replacement in _COMPAT_RULES:
        text = pattern.sub(
            lambda m, r=replacement: _keep_lines(m.group(0), m.expand(r)),
            text,
        )

    return text


def _write_text(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def _collect_copybooks(search_roots: list[Path]) -> dict[str, Path]:
    """Find copybooks recursively, preferring the closest matching file."""
    found: dict[str, Path] = {}
    seen_dirs: set[Path] = set()

    for root in search_roots:
        if not root or not root.is_dir():
            continue

        resolved_root = root.resolve()
        if resolved_root in seen_dirs:
            continue
        seen_dirs.add(resolved_root)

        for item in resolved_root.iterdir():
            if item.is_file() and item.suffix.lower() in COPYBOOK_EXTS:
                found.setdefault(item.name.lower(), item)

        for item in resolved_root.rglob("*"):
            if item.is_file() and item.suffix.lower() in COPYBOOK_EXTS:
                found.setdefault(item.name.lower(), item)

    return found


def _stage_source(
    text: str,
    suffix: str,
    source_dir: Path | None,
    extra_copybook_dirs: list[Path] | None = None,
) -> tuple[Path, Path]:
    """Stage a patched program and its copybooks in a temporary directory."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="proleap_"))

    search_roots: list[Path] = []

    if source_dir is not None:
        search_roots.append(source_dir)

        parent = source_dir.parent
        temp_root = Path(tempfile.gettempdir()).resolve()

        if (
            parent != source_dir
            and parent.resolve() != temp_root
            and len(parent.resolve().parts) > 2
        ):
            search_roots.append(parent)

    if extra_copybook_dirs:
        search_roots.extend(extra_copybook_dirs)

    copybooks = _collect_copybooks(search_roots)

    for item in copybooks.values():
        try:
            body = item.read_text(encoding="utf-8", errors="replace")
            _write_text(tmp_dir / item.name, _apply_compat(body))
        except OSError:
            pass

    # Create empty stubs for unresolved COPY references in partial repositories.
    existing_lower = {p.name.lower() for p in tmp_dir.iterdir()}

    for match in _COPY_REF_RE.finditer(text):
        ref_name = match.group(1)
        candidates = [ref_name] if "." in ref_name else [f"{ref_name}.cpy", ref_name]

        if not any(c.lower() in existing_lower for c in candidates):
            stub_name = candidates[0]
            _write_text(tmp_dir / stub_name, "")
            existing_lower.add(stub_name.lower())

    program = tmp_dir / f"program{suffix}"
    _write_text(program, _apply_compat(text))

    return tmp_dir, program


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def parse_cobol(
    file_path: str,
    source_format: str = "FIXED",
    copybook_dirs: list[str] | None = None,
) -> dict:
    """Parse a COBOL file from its filesystem path using ProLeap."""
    cobol_file = Path(file_path).resolve()

    if not cobol_file.is_file():
        raise FileNotFoundError(f"COBOL file not found: {cobol_file}")

    text = cobol_file.read_text(encoding="utf-8", errors="replace")
    effective_format = _resolve_format(text, source_format)

    extra_dirs = [
        Path(d).resolve()
        for d in (copybook_dirs or [])
        if d
    ]

    tmp_dir, program = _stage_source(
        text,
        cobol_file.suffix.lower() or ".cbl",
        cobol_file.parent,
        extra_copybook_dirs=extra_dirs,
    )

    try:
        data = _run_proleap(program, effective_format)
        data["file"] = cobol_file.name
        return data
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def parse_cobol_content(
    content: str,
    filename: str = "source.cbl",
    source_format: str = "FIXED",
    copybook_dir: str | None = None,
    copybook_dirs: list[str] | None = None,
) -> dict:
    """Parse source text. Supply copybook directories if COPY statements are used."""
    suffix = Path(filename).suffix.lower()

    if suffix not in {".cbl", ".cob", ".cpy"}:
        suffix = ".cbl"

    effective_format = _resolve_format(content, source_format)
    src_dir = Path(copybook_dir).resolve() if copybook_dir else None

    extra_dirs = [
        Path(d).resolve()
        for d in (copybook_dirs or [])
        if d
    ]

    tmp_dir, program = _stage_source(
        content,
        suffix,
        src_dir,
        extra_copybook_dirs=extra_dirs,
    )

    try:
        data = _run_proleap(program, effective_format)
        data["file"] = Path(filename).name
        return data
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def parse_cobol_safe(
    file_path: str,
    source_format: str = "FIXED",
    copybook_dirs: list[str] | None = None,
) -> dict:
    """Safe wrapper: return an error dictionary instead of raising."""
    try:
        return parse_cobol(
            file_path,
            source_format,
            copybook_dirs=copybook_dirs,
        )
    except Exception as exc:
        return {
            "status": "error",
            "error": str(exc),
            "compilationUnits": [],
        }


# ---------------------------------------------------------------------------
# ProLeap runner
# ---------------------------------------------------------------------------

def _run_proleap(cobol_file: Path, source_format: str) -> dict:
    """Run the ProLeap Java CLI and decode its JSON response."""
    if not CLASSPATH_FILE.is_file():
        raise FileNotFoundError(
            f"ProLeap classpath not found: {CLASSPATH_FILE}"
        )

    if not CLASSES_DIR.is_dir():
        raise FileNotFoundError(
            f"ProLeap compiled classes not found: {CLASSES_DIR}"
        )

    classpath = CLASSPATH_FILE.read_text(encoding="utf-8").strip()
    full_classpath = f"{CLASSES_DIR}{os.pathsep}{classpath}"

    command = [
        "java",
        "-cp",
        full_classpath,
        "com.codelens.proleap.ProLeapCli",
        str(cobol_file.resolve()),
        source_format.upper(),
    ]

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )

    if result.returncode != 0:
        raise RuntimeError(
            f"ProLeap parsing failed:\n{result.stderr}"
        )

    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            "Invalid JSON returned by ProLeap.\n"
            f"stdout: {result.stdout}\n"
            f"stderr: {result.stderr}"
        ) from exc

    if data.get("status") != "success":
        raise RuntimeError(f"Unexpected ProLeap response: {data}")

    return data