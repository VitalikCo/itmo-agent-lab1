
from __future__ import annotations

import hashlib
import json
import os
import re

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from elasticsearch import Elasticsearch
from mcp.server import MCPServer


# --------------------------------------------------
# Configuration
# --------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[2]

load_dotenv(PROJECT_ROOT / ".env")

WORKSPACE = Path(
    os.getenv(
        "WORKSPACE_DIR",
        str(PROJECT_ROOT / "workspace"),
    )
).resolve()

CATALOG_PATH = WORKSPACE / "catalog.json"

ES_URL = os.getenv(
    "ELASTICSEARCH_URL",
    "http://127.0.0.1:9200",
)

ES_INDEX = os.getenv(
    "ELASTICSEARCH_INDEX",
    "itmo_excerpts",
)

HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")

_server = MCPServer(
    "itmo-elasticsearch",
    instructions=(
        "MCP server for indexing and searching "
        "document excerpts in Elasticsearch. "
        "All indexed excerpts must reference "
        "a valid document from workspace/catalog.json."
    ),
)

_es: Elasticsearch | None = None


# --------------------------------------------------
# Elasticsearch connection
# --------------------------------------------------

def get_es() -> Elasticsearch:
    global _es

    if _es is None:
        _es = Elasticsearch(
            ES_URL,
            request_timeout=10,
            max_retries=2,
            retry_on_timeout=True,
        )

        if not _es.ping():
            raise ConnectionError(
                "Elasticsearch is unavailable"
            )

    return _es


def ensure_index() -> None:
    es = get_es()

    if es.indices.exists(index=ES_INDEX):
        return

    es.indices.create(
        index=ES_INDEX,
        mappings={
            "dynamic": "strict",
            "properties": {
                "excerpt_id": {"type": "keyword"},
                "document_id": {"type": "keyword"},
                "current_path": {"type": "keyword"},
                "title": {
                    "type": "text",
                    "fields": {
                        "keyword": {"type": "keyword"}
                    },
                },
                "category": {"type": "keyword"},
                "text": {"type": "text"},
                "start_line": {"type": "integer"},
                "end_line": {"type": "integer"},
                "content_hash": {"type": "keyword"},
                "indexed_at": {"type": "date"},
            },
        },
    )


# --------------------------------------------------
# Workspace and catalog validation
# --------------------------------------------------

def load_catalog() -> dict[str, Any]:
    if not CATALOG_PATH.is_file():
        raise FileNotFoundError(
            "workspace/catalog.json not found"
        )

    data = json.loads(
        CATALOG_PATH.read_text(encoding="utf-8")
    )

    if not isinstance(data.get("documents"), list):
        raise ValueError("Invalid catalog structure")

    return data


def get_document(document_id: str) -> dict[str, Any]:
    catalog = load_catalog()

    for document in catalog["documents"]:
        if document.get("document_id") == document_id:
            return document

    raise ValueError(
        f"Unknown document_id: {document_id}"
    )


def validate_source(
    document_id: str,
    current_path: str,
    title: str,
    category: str,
    content_hash: str,
    start_line: int,
    end_line: int,
    excerpt_text: str,
) -> Path:

    if not HASH_PATTERN.fullmatch(content_hash):
        raise ValueError("Invalid SHA-256 format")

    if (
        isinstance(start_line, bool)
        or isinstance(end_line, bool)
        or start_line < 1
        or end_line < start_line
    ):
        raise ValueError("Invalid line range")

    relative = Path(current_path)

    if (
        relative.is_absolute()
        or ".." in relative.parts
        or not relative.parts
        or relative.parts[0] != "data"
    ):
        raise PermissionError(
            "Only files inside workspace/data are allowed"
        )

    data_root = (WORKSPACE / "data").resolve()

    file_path = (
        WORKSPACE / relative
    ).resolve(strict=True)

    if not file_path.is_relative_to(data_root):
        raise PermissionError(
            "Source file escaped workspace/data"
        )

    if not file_path.is_file():
        raise ValueError("Source must be a regular file")

    document = get_document(document_id)

    if document.get("current_path") != current_path:
        raise ValueError(
            "current_path does not match catalog"
        )

    if document.get("content_hash") != content_hash:
        raise ValueError(
            "content_hash does not match catalog"
        )

    if document.get("title") != title:
        raise ValueError("Title does not match catalog")

    if document.get("category") != category:
        raise ValueError("Category does not match catalog")

    raw_content = file_path.read_bytes()

    actual_hash = hashlib.sha256(
        raw_content
    ).hexdigest()

    if actual_hash != content_hash:
        raise ValueError(
            "File content has changed since catalog creation"
        )

    content = raw_content.decode("utf-8")
    lines = content.splitlines()

    if end_line > len(lines):
        raise ValueError(
            f"End line exceeds file length ({len(lines)})"
        )

    expected_text = "\n".join(
        lines[start_line - 1:end_line]
    )

    if excerpt_text != expected_text:
        raise ValueError(
            "Excerpt text does not match the specified source lines"
        )

    if not excerpt_text.strip():
        raise ValueError(
            "Empty excerpts must not be indexed"
        )

    return file_path


def excerpt_identifier(
    document_id: str,
    content_hash: str,
    start_line: int,
    end_line: int,
) -> str:
    """
    Stable ID for one excerpt of one document version.

    Repeating an upsert updates the same Elasticsearch record.
    """
    identity = (
        f"{document_id}:"
        f"{content_hash}:"
        f"{start_line}:"
        f"{end_line}"
    )

    return hashlib.sha256(
        identity.encode("utf-8")
    ).hexdigest()


# --------------------------------------------------
# Error handling
# --------------------------------------------------

def error_result(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, FileNotFoundError):
        code = "NOT_FOUND"
    elif isinstance(exc, PermissionError):
        code = "ACCESS_DENIED"
    elif isinstance(exc, ValueError):
        code = "INVALID_ARGUMENT"
    elif isinstance(exc, ConnectionError):
        code = "ELASTICSEARCH_UNAVAILABLE"
    else:
        code = "MCP_OPERATION_ERROR"

    return {
        "ok": False,
        "error": code,
        "message": str(exc),
    }


# --------------------------------------------------
# MCP TOOL 1: upsert_excerpt
# --------------------------------------------------

@_server.tool()
def upsert_excerpt(
    document_id: str,
    current_path: str,
    title: str,
    category: str,
    content_hash: str,
    start_line: int,
    end_line: int,
    text: str,
) -> dict[str, Any]:
    """
    Validate and insert/update one source excerpt
    in Elasticsearch.

    The excerpt ID is calculated deterministically.
    Repeated indexing of the same version and range
    updates the existing record rather than creating
    a duplicate.
    """

    try:
        validate_source(
            document_id=document_id,
            current_path=current_path,
            title=title,
            category=category,
            content_hash=content_hash,
            start_line=start_line,
            end_line=end_line,
            excerpt_text=text,
        )

        excerpt_id = excerpt_identifier(
            document_id,
            content_hash,
            start_line,
            end_line,
        )

        document = {
            "excerpt_id": excerpt_id,
            "document_id": document_id,
            "current_path": current_path,
            "title": title,
            "category": category,
            "text": text,
            "start_line": start_line,
            "end_line": end_line,
            "content_hash": content_hash,
            "indexed_at": datetime.now(
                timezone.utc
            ).isoformat(),
        }

        ensure_index()

        response = get_es().index(
            index=ES_INDEX,
            id=excerpt_id,
            document=document,
            refresh="wait_for",
        )

        return {
            "ok": True,
            "excerpt_id": excerpt_id,
            "document_id": document_id,
            "current_path": current_path,
            "result": response["result"],
            "index": ES_INDEX,
        }

    except Exception as exc:
        return error_result(exc)


# --------------------------------------------------
# MCP TOOL 2: search_excerpts
# --------------------------------------------------

@_server.tool()
def search_excerpts(
    query: str,
    limit: int = 10,
    document_id: str | None = None,
    category: str | None = None,
) -> dict[str, Any]:
    """
    Search excerpts in Elasticsearch using full-text
    search.

    Optional filters:
    - document_id
    - category

    Returns source text and navigation metadata.
    """

    try:
        if not query.strip():
            raise ValueError("Search query is empty")

        if isinstance(limit, bool) or not 1 <= limit <= 50:
            raise ValueError(
                "limit must be between 1 and 50"
            )

        ensure_index()

        filters = []

        if document_id:
            filters.append({
                "term": {
                    "document_id": document_id
                }
            })

        if category:
            filters.append({
                "term": {
                    "category": category
                }
            })

        search_query = {
            "bool": {
                "must": [
                    {
                        "multi_match": {
                            "query": query,
                            "fields": [
                                "text^3",
                                "title^2",
                            ],
                            "type": "best_fields",
                        }
                    }
                ],
                "filter": filters,
            }
        }

        response = get_es().search(
            index=ES_INDEX,
            query=search_query,
            size=limit,
        )

        hits = response["hits"]["hits"]

        results = []

        for hit in hits:
            source = hit["_source"]

            results.append({
                "excerpt_id": hit["_id"],
                "score": hit["_score"],
                "document_id": source["document_id"],
                "current_path": source["current_path"],
                "title": source["title"],
                "category": source["category"],
                "text": source["text"],
                "start_line": source["start_line"],
                "end_line": source["end_line"],
                "content_hash": source["content_hash"],
                "indexed_at": source["indexed_at"],
            })

        return {
            "ok": True,
            "query": query,
            "total": response["hits"]["total"]["value"],
            "results": results,
        }

    except Exception as exc:
        return error_result(exc)


# --------------------------------------------------
# Server entry point
# --------------------------------------------------

if __name__ == "__main__":
    # MCP uses stdout for protocol messages.
    # Do not add print() statements here.
    _server.run(transport="stdio")
