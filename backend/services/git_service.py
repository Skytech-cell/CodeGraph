
import asyncio
import io
import os
import re
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path

_TMP_BASE = os.path.join(tempfile.gettempdir(), "codegraph")

SUPPORTED_EXTENSIONS = {
    ".py": "python",
    ".js": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".jsx": "javascript",
    ".go": "go",
    ".rs": "rust",
    ".php": "php",
    ".cbl": "cobol",
    ".cob": "cobol",
    ".cpy": "cobol",
}

IGNORE_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv",
    "dist", "build", ".next", "vendor", "target",
    ".pytest_cache", "coverage", ".nyc_output",
    "eggs", ".eggs",
}

MAX_FILES = 300


def _github_zip_url(repo_url: str) -> str | None:
    m = re.match(
        r"https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$",
        repo_url
    )

    if m:
        return (
            f"https://github.com/{m.group(1)}/"
            f"{m.group(2)}/archive/HEAD.zip"
        )

    return None


def _download_and_extract_zip(zip_url: str, tmp_dir: str) -> None:
    print(f"[git] Downloading zip from {zip_url}")

    req = urllib.request.Request(
        zip_url,
        headers={"User-Agent": "codegraph/1.0"}
    )

    with urllib.request.urlopen(req, timeout=120) as response:
        data = response.read()

    print(f"[git] Downloaded {len(data) // 1024}KB, extracting...")

    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        prefix = names[0].split("/")[0] + "/" if names else ""

        for name in names:
            rel = name[len(prefix):]

            if not rel:
                continue

            target = os.path.join(tmp_dir, rel)

            if name.endswith("/"):
                os.makedirs(target, exist_ok=True)
            else:
                os.makedirs(os.path.dirname(target), exist_ok=True)

                with zf.open(name) as src, open(target, "wb") as dst:
                    dst.write(src.read())


async def clone_repo(repo_url: str, job_id: str) -> str:
    tmp_dir = os.path.join(_TMP_BASE, job_id)

    if os.path.exists(tmp_dir):
        shutil.rmtree(tmp_dir)

    os.makedirs(tmp_dir, exist_ok=True)

    zip_url = _github_zip_url(repo_url)

    if zip_url:
        await asyncio.to_thread(
            _download_and_extract_zip,
            zip_url,
            tmp_dir
        )
    else:
        import git

        await asyncio.to_thread(
            git.Repo.clone_from,
            repo_url,
            tmp_dir,
            **{"depth": 1, "single_branch": True}
        )

    return tmp_dir


def _file_priority(file_info: dict) -> tuple:
    """Prioritize application source over documentation and generated files."""

    path = file_info["path"].lower()
    parts = path.split("/")

    ignored_priority = {
        "doc", "docs", "documentation", "examples",
        "example", "tests", "test", "assets",
    }

    is_documentation = any(
        part in ignored_priority for part in parts
    )

    important_dirs = {
        "admin", "doctor", "patient", "api",
        "controllers", "models", "services",
    }

    in_important_dir = any(
        part in important_dirs for part in parts
    )

    important_files = {
        "login.php", "connection.php",
        "create-account.php", "index.php",
    }

    filename_priority = (
        0 if Path(path).name in important_files else 1
    )

    return (
        1 if is_documentation else 0,
        0 if in_important_dir else 1,
        filename_priority,
        path.count("/"),
        path,
    )


def get_source_files(repo_path: str) -> list:
    """Collect and prioritize supported source files."""

    files = []

    for root, dirs, filenames in os.walk(repo_path):

        dirs[:] = [
            d for d in dirs
            if d not in IGNORE_DIRS and not d.startswith(".")
        ]

        for fname in filenames:
            ext = Path(fname).suffix.lower()

            if ext not in SUPPORTED_EXTENSIONS:
                continue

            fpath = os.path.join(root, fname)
            rel_path = os.path.relpath(fpath, repo_path)

            try:
                with open(
                    fpath,
                    "r",
                    encoding="utf-8",
                    errors="ignore"
                ) as f:
                    content = f.read()

                if 5 < len(content) < 500_000:
                    files.append({
    "path": rel_path.replace("\\", "/"),
    "full_path": os.path.abspath(fpath),
    "language": SUPPORTED_EXTENSIONS[ext],
    "content": content,
    "lines": content.count("\n") + 1,
})

            except Exception as e:
                print(f"[git] Could not read {rel_path}: {e}")

    files.sort(key=_file_priority)

    selected = files[:MAX_FILES]

    print(
        f"[git] Found {len(files)} source files; "
        f"selected {len(selected)} files."
    )

    print(
        "[git] Selected PHP files:",
        sum(1 for f in selected if f["language"] == "php")
    )

    return selected


def cleanup_repo(job_id: str):
    shutil.rmtree(
        os.path.join(_TMP_BASE, job_id),
        ignore_errors=True
    )
