import asyncio
import uuid
import traceback
import os
from pathlib import Path
from collections import Counter

from fastapi import APIRouter, BackgroundTasks, HTTPException

from models.schemas import CreateJobRequest, JobResponse, JobStatus
from services import (
    git_service,
    parser_service,
    graph_builder,
    neo4j_service,
    embedding_service,
    repo_counter,
)

router = APIRouter()

# In-memory job store. In production use Redis.
jobs_db: dict = {}


async def process_repo(job_id: str, repo_url: str):
    try:
        await asyncio.wait_for(
            _process_repo_inner(job_id, repo_url),
            timeout=300,
        )

    except asyncio.TimeoutError:
        print(f"[job {job_id[:8]}] Analysis timed out.")

        jobs_db[job_id].update({
            "status": JobStatus.ERROR,
            "error": (
                "Analysis timed out after 5 minutes. "
                "Try a smaller repo or one with fewer source files."
            ),
            "message": "Timed out",
            "progress": 0,
        })

        git_service.cleanup_repo(job_id)

    except Exception as e:
        print(f"[job {job_id[:8]}] Unexpected error: {e}")
        traceback.print_exc()

        jobs_db[job_id].update({
            "status": JobStatus.ERROR,
            "error": str(e),
            "message": f"Error: {e}",
            "progress": 0,
        })

        git_service.cleanup_repo(job_id)


async def _process_repo_inner(job_id: str, repo_url: str):

    try:

        def update(**kwargs):
            jobs_db[job_id].update(kwargs)

        # STEP 1: Download repository
        update(
            status=JobStatus.CLONING,
            message="Downloading repository...",
            progress=10,
        )

        print(f"[job {job_id[:8]}] Downloading: {repo_url}")

        repo_path = await git_service.clone_repo(
            repo_url,
            job_id,
        )

        # Resolve absolute path so parsers can access related files.
        repo_path = str(Path(repo_path).resolve())

        print(f"[DEBUG] Repository path: {repo_path}")
        print(f"[DEBUG] Repository exists: {os.path.isdir(repo_path)}")

        if not os.path.isdir(repo_path):
            raise ValueError(
                f"Repository directory does not exist: {repo_path}"
            )

        # STEP 2: Inspect extracted repository
        print("[DEBUG] Inspecting extracted repository...")

        extracted_files = []

        for root, dirs, filenames in os.walk(repo_path):
            dirs[:] = [
                d for d in dirs
                if d not in git_service.IGNORE_DIRS
                and not d.startswith(".")
            ]

            for filename in filenames:
                extracted_files.append(os.path.relpath(
                    os.path.join(root, filename), repo_path
                ))

                if len(extracted_files) >= 30:
                    break

            if len(extracted_files) >= 30:
                break

        print(
            f"[DEBUG] Extracted file sample: "
            f"{extracted_files}"
        )

        # Count extensions
        extension_counts = Counter(
            Path(name).suffix.lower()
            for name in extracted_files
        )

        print(
            f"[DEBUG] Extracted extensions: "
            f"{dict(extension_counts)}"
        )

        # STEP 3: Collect source files
        update(
            status=JobStatus.PARSING,
            message="Scanning source files...",
            progress=20,
        )

        print(
            f"[DEBUG] Starting source scan: {repo_path}"
        )

        files = await asyncio.to_thread(
            git_service.get_source_files,
            repo_path,
        )

        missing_files = [
            f["path"]
            for f in files
            if not (Path(repo_path) / f.get("path", "")).resolve().is_file()
        ]

        print(f"[DEBUG] Missing files after scan: {len(missing_files)}")
        print(f"[DEBUG] Missing file samples: {missing_files[:10]}")

        print(
            f"[DEBUG] Scanner returned: {len(files)} files"
        )

        if not files:
            raise ValueError(
                "No supported source files found. "
                f"Repository path: {repo_path}. "
                f"Extracted extensions: {dict(extension_counts)}"
            )

        # Attach the repository root and absolute file path to every
        # source file. ProLeap needs the real file location to resolve
        # COBOL COPY books located beside or beneath the source file.
        for file_info in files:
            relative_path = file_info.get("path", "")
            absolute_path = (Path(repo_path) / relative_path).resolve()

            file_info["repo_root"] = repo_path
            file_info["full_path"] = str(absolute_path)

        cobol_files = [
            f for f in files
            if f.get("language") == "cobol"
        ]

        print(
            f"[job {job_id[:8]}] "
            f"Found {len(files)} source files."
        )

        print(
            f"[job {job_id[:8]}] "
            f"Found {len(cobol_files)} COBOL files."
        )

        # STEP 4: Parse source files
        update(
            message=f"Parsing {len(files)} files...",
            progress=35,
        )

        print(
            f"[job {job_id[:8]}] "
            f"Parsing {len(files)} files..."
        )

        def parse_with_debug(file_info):
            result = parser_service.parse_file(file_info)

            print(
                f"[parse-debug] "
                f"{file_info.get('path')} | "
                f"language={file_info.get('language')} | "
                f"functions={len(result.get('functions', []))} | "
                f"classes={len(result.get('classes', []))} | "
                f"variables={len(result.get('variables', []))}"
            )

            if result.get("parse_error"):
                print(
                    f"[parse-error] "
                    f"{file_info.get('path')}: "
                    f"{result['parse_error']}"
                )

            return result

        # Parse source files concurrently
        semaphore = asyncio.Semaphore(4)

        async def parse_one(file_info):
            async with semaphore:
                return await asyncio.to_thread(
                    parse_with_debug,
                    file_info,
                )

        parsed = await asyncio.gather(
            *(parse_one(file_info) for file_info in files)
        )

        # STEP 5: Parsing summary
        total_functions = sum(
            len(item.get("functions", []))
            for item in parsed
        )

        total_classes = sum(
            len(item.get("classes", []))
            for item in parsed
        )

        total_imports = sum(
            len(item.get("imports", []))
            for item in parsed
        )

        total_variables = sum(
            len(item.get("variables", []))
            for item in parsed
        )

        parse_errors = sum(
            1 for item in parsed
            if item.get("parse_error")
        )

        print(
            f"[parse-summary] "
            f"Files={len(files)}, "
            f"Functions={total_functions}, "
            f"Classes={total_classes}, "
            f"Imports={total_imports}, "
            f"Variables={total_variables}, "
            f"ParseErrors={parse_errors}"
        )

        # STEP 6: Build knowledge graph
        update(
            message=f"Building knowledge graph from {len(files)} files...",
            progress=50,
        )

        graph = await asyncio.to_thread(
            graph_builder.build_graph,
            repo_path,
            files,
            parsed,
        )

        print(
            f"[job {job_id[:8]}] "
            f"Graph built: {len(graph['nodes'])} nodes, "
            f"{len(graph['edges'])} edges"
        )

        # STEP 7: Store graph in Neo4j
        update(
            message=f"Storing {len(graph['nodes'])} nodes...",
            progress=60,
            node_count=len(graph["nodes"]),
            edge_count=len(graph["edges"]),
        )

        await neo4j_service.clear_job_graph(job_id)

        await neo4j_service.save_nodes(
            job_id,
            graph["nodes"],
        )

        await neo4j_service.save_edges(
            job_id,
            graph["edges"],
        )

        print(
            f"[job {job_id[:8]}] Stored nodes/edges in Neo4j."
        )

        # STEP 8: Generate embeddings
        update(
            status=JobStatus.EMBEDDING,
            message="Generating vector embeddings...",
            progress=80,
        )

        await neo4j_service.create_vector_index()

        embeddings = await embedding_service.embed_nodes(
            graph["nodes"]
        )

        print(
            f"[job {job_id[:8]}] "
            f"Embeddings done: {len(embeddings)}"
        )

        for emb in embeddings:
            await neo4j_service.save_embedding(
                emb["id"],
                job_id,
                emb["embedding"],
            )

        # STEP 9: Cleanup and finish
        git_service.cleanup_repo(job_id)

        total_repos = await asyncio.to_thread(
            repo_counter.increment_counter
        )

        update(
            status=JobStatus.READY,
            message="Ready!",
            progress=100,
        )

        print(
            f"[repo-counter] "
            f"Successfully analyzed repositories: {total_repos}"
        )

    except Exception as e:

        print(
            f"[job {job_id[:8]}] Analysis failed: {e}"
        )

        traceback.print_exc()

        jobs_db[job_id].update({
            "status": JobStatus.ERROR,
            "error": str(e),
            "message": f"Error: {e}",
            "progress": 0,
        })

        git_service.cleanup_repo(job_id)


# Create analysis job
@router.post("/jobs", response_model=JobResponse)
async def create_job(
    req: CreateJobRequest,
    background_tasks: BackgroundTasks,
):

    job_id = str(uuid.uuid4())

    jobs_db[job_id] = {
        "job_id": job_id,
        "status": JobStatus.PENDING,
        "progress": 0,
        "message": "Starting...",
        "node_count": 0,
        "edge_count": 0,
        "error": None,
    }

    background_tasks.add_task(
        process_repo,
        job_id,
        req.repo_url,
    )

    return jobs_db[job_id]


# Get job status
@router.get("/jobs/{job_id}", response_model=JobResponse)
async def get_job(job_id: str):

    job = jobs_db.get(job_id)

    if not job:
        raise HTTPException(
            status_code=404,
            detail="Job not found",
        )

    return job


# Get total successfully analyzed repositories
@router.get("/stats/repos")
async def get_repo_stats():

    return await asyncio.to_thread(
        repo_counter.get_counter
    )