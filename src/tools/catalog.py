
from __future__ import annotations

import hashlib
import json
import os
import uuid

from pathlib import Path

from langchain_core.tools import tool
from typing import Literal

from functools import wraps
from threading import RLock


PROJECT_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_WORKSPACE = PROJECT_ROOT / "workspace"

_CATALOG_LOCK = RLock()


def serialize_catalog_updates(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        with _CATALOG_LOCK:
            return func(*args, **kwargs)

    return wrapper


def workspace_root() -> Path:
    root = Path(
        os.getenv(
            "WORKSPACE_DIR",
            str(DEFAULT_WORKSPACE),
        )
    ).expanduser().resolve()

    root.mkdir(parents=True, exist_ok=True)
    return root


def validate_relative_path(
    raw_path: str,
    expected_root: str,
) -> Path:

    path = Path(raw_path)

    if (
        path.is_absolute()
        or ".." in path.parts
        or not path.parts
        or path.parts[0] != expected_root
    ):
        raise ValueError(
            f"Expected a relative path inside {expected_root}/"
        )

    return path

@tool("register_document")
@serialize_catalog_updates
def register_document(
    original_path: str,
    current_path: str,
    title: str,
    category: str,
) -> str:
    """
    Register a newly organized document in catalog.json.

    Calculates SHA-256, assigns a stable UUID,
    and updates the catalog without duplicating records.

    The destination file must already exist inside workspace/data.
    """

    try:
        root = workspace_root()

        original = validate_relative_path(
            original_path,
            "input",
        )

        current = validate_relative_path(
            current_path,
            "data",
        )

        if not title.strip():
            raise ValueError("Title must not be empty")

        if not category.strip():
            raise ValueError("Category must not be empty")

        data_root = (root / "data").resolve()

        file_path = (
            root / current
        ).resolve(strict=True)

        if not file_path.is_relative_to(data_root):
            raise PermissionError(
                "File is outside workspace/data"
            )

        if not file_path.is_file():
            raise ValueError(
                "Destination must be a regular file"
            )

        # Compute hash from actual file bytes.
        content_hash = hashlib.sha256(
            file_path.read_bytes()
        ).hexdigest()

        catalog_path = root / "catalog.json"

        if catalog_path.exists():
            catalog = json.loads(
                catalog_path.read_text(
                    encoding="utf-8"
                )
            )
        else:
            catalog = {
                "documents": [],
                "hash_algorithm": "sha256",
            }

        documents = catalog.get("documents")

        if not isinstance(documents, list):
            raise ValueError(
                "Invalid catalog: documents must be a list"
            )

        original_value = original.as_posix()
        current_value = current.as_posix()

        # Find an existing record to preserve identity.
        matches = [
            doc for doc in documents
            if (
                doc.get("original_path") == original_value
                or doc.get("current_path") == current_value
            )
        ]

        if len(matches) > 1:
            raise ValueError(
                "Multiple catalog records match this document"
            )

        existing = matches[0] if matches else None

        # Prevent collision with another document.
        for doc in documents:
            if doc is existing:
                continue

            if doc.get("current_path") == current_value:
                raise FileExistsError(
                    "Another document already uses this path"
                )

        if existing is not None:
            document = existing

            # Preserve a valid UUID.
            try:
                uuid.UUID(document["document_id"])
            except (ValueError, KeyError, TypeError):
                document["document_id"] = str(uuid.uuid4())

            previous_path = document.get("current_path")
            previous_hash = document.get("content_hash")

            if (
                previous_hash
                and previous_hash != content_hash
            ):
                document["indexing_status"] = "needs_reindex"

            elif (
                previous_path
                and previous_path != current_value
                and (
                    document.get("indexing_status") == "indexed"
                    or document.get("excerpts")
                )
            ):
                document["indexing_status"] = "needs_sync"

            document["original_path"] = original_value
            document["current_path"] = current_value
            document["title"] = title
            document["category"] = category
            document["content_hash"] = content_hash

            document.setdefault(
                "indexing_status",
                "not_indexed",
            )

        else:
            document = {
                "document_id": str(uuid.uuid4()),
                "original_path": original_value,
                "current_path": current_value,
                "title": title,
                "category": category,
                "content_hash": content_hash,
                "indexing_status": "not_indexed",
            }

            documents.append(document)

        catalog["hash_algorithm"] = "sha256"

        # Atomic replacement protects the existing catalog.
        temporary = catalog_path.with_suffix(
            ".json.tmp"
        )

        temporary.write_text(
            json.dumps(
                catalog,
                ensure_ascii=False,
                indent=2,
            ) + "\n",
            encoding="utf-8",
        )

        temporary.replace(catalog_path)

        return json.dumps(
            {
                "ok": True,
                "document_id": document["document_id"],
                "original_path": original_value,
                "current_path": current_value,
                "content_hash": content_hash,
                "indexing_status": document["indexing_status"],
                "catalog_documents": len(documents),
            },
            ensure_ascii=False,
        )

    except Exception as exc:
        return json.dumps(
            {
                "ok": False,
                "error": type(exc).__name__,
                "message": str(exc),
            },
            ensure_ascii=False,
        )

@tool("update_document_catalog")
@serialize_catalog_updates
def update_document_catalog(
    document_id: str,
    indexing_status: Literal[
        "not_indexed",
        "indexed",
        "needs_sync",
        "needs_reindex",
    ],
    excerpt_id: str | None = None,
    start_line: int | None = None,
    end_line: int | None = None,
) -> str:
    """
    Update indexing status and excerpt metadata
    of an existing document in catalog.json.

    Called after successful MCP operations.
    Does not replace other document records.
    """

    try:
        root = workspace_root()
        catalog_path = root / "catalog.json"

        if not catalog_path.is_file():
            raise FileNotFoundError("catalog.json not found")

        catalog = json.loads(
            catalog_path.read_text(encoding="utf-8")
        )

        documents = catalog.get("documents")

        if not isinstance(documents, list):
            raise ValueError("Invalid catalog structure")

        matches = [
            doc for doc in documents
            if doc.get("document_id") == document_id
        ]

        if len(matches) != 1:
            raise ValueError(
                f"Expected one document, found {len(matches)}"
            )

        document = matches[0]

        supplied = (
            excerpt_id is not None,
            start_line is not None,
            end_line is not None,
        )

        if any(supplied) and not all(supplied):
            raise ValueError(
                "excerpt_id, start_line and end_line "
                "must be provided together"
            )

        if all(supplied):
            if (
                not isinstance(excerpt_id, str)
                or len(excerpt_id) != 64
                or any(
                    c not in "0123456789abcdef"
                    for c in excerpt_id
                )
            ):
                raise ValueError("Invalid excerpt_id")

            if (
                isinstance(start_line, bool)
                or isinstance(end_line, bool)
                or start_line < 1
                or end_line < start_line
            ):
                raise ValueError("Invalid excerpt line range")

            relative = Path(document["current_path"])

            if (
                relative.is_absolute()
                or ".." in relative.parts
                or not relative.parts
                or relative.parts[0] != "data"
            ):
                raise PermissionError(
                    "Document must be inside workspace/data"
                )

            data_root = (root / "data").resolve()

            source = (
                root / relative
            ).resolve(strict=True)

            if not source.is_relative_to(data_root):
                raise PermissionError(
                    "Source escaped workspace/data"
                )

            if not source.is_file():
                raise ValueError("Source must be a regular file")

            content = source.read_bytes()

            actual_hash = hashlib.sha256(content).hexdigest()

            if actual_hash != document.get("content_hash"):
                raise ValueError(
                    "Document hash does not match catalog"
                )

            lines = content.decode("utf-8").splitlines()

            if end_line > len(lines):
                raise ValueError(
                    "Excerpt range exceeds document length"
                )

            excerpts = document.setdefault("excerpts", [])

            if not isinstance(excerpts, list):
                raise ValueError("Invalid excerpts structure")

            new_excerpt = {
                "excerpt_id": excerpt_id,
                "start_line": start_line,
                "end_line": end_line,
            }

            existing = next(
                (
                    item for item in excerpts
                    if item.get("excerpt_id") == excerpt_id
                ),
                None,
            )

            if existing is None:
                excerpts.append(new_excerpt)
            else:
                existing.update(new_excerpt)

        document["indexing_status"] = indexing_status

        temporary = catalog_path.with_suffix(".json.tmp")

        temporary.write_text(
            json.dumps(
                catalog,
                ensure_ascii=False,
                indent=2,
            ) + "\n",
            encoding="utf-8",
        )

        temporary.replace(catalog_path)

        return json.dumps(
            {
                "ok": True,
                "document_id": document_id,
                "indexing_status": indexing_status,
                "excerpt_count": len(document.get("excerpts", [])),
            },
            ensure_ascii=False,
        )

    except Exception as exc:
        return json.dumps(
            {
                "ok": False,
                "error": type(exc).__name__,
                "message": str(exc),
            },
            ensure_ascii=False,
        )