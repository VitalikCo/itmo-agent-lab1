
import hashlib
import json
import uuid

from src.tools.catalog import (
    register_document,
    update_document_catalog,
)

def test_register_document(tmp_path, monkeypatch):
    root = tmp_path / "workspace"

    source = root / "input" / "new_note.md"
    destination = root / "data" / "courses" / "new_note.md"

    destination.parent.mkdir(parents=True)
    source.parent.mkdir(parents=True)

    content = "# New note\n\nInformation retrieval."

    destination.write_text(
        content,
        encoding="utf-8",
    )

    monkeypatch.setenv(
        "WORKSPACE_DIR",
        str(root),
    )

    args = {
        "original_path": "input/new_note.md",
        "current_path": "data/courses/new_note.md",
        "title": "New note",
        "category": "courses",
    }

    first = json.loads(
        register_document.invoke(args)
    )

    assert first["ok"] is True
    assert first["catalog_documents"] == 1

    uuid.UUID(first["document_id"])

    expected_hash = hashlib.sha256(
        content.encode("utf-8")
    ).hexdigest()

    assert first["content_hash"] == expected_hash

    # Re-registering must not create a duplicate.
    second = json.loads(
        register_document.invoke(args)
    )

    assert second["ok"] is True
    assert second["document_id"] == first["document_id"]
    assert second["catalog_documents"] == 1

    catalog = json.loads(
        (root / "catalog.json").read_text(
            encoding="utf-8"
        )
    )

    assert len(catalog["documents"]) == 1
    assert catalog["documents"][0]["content_hash"] == expected_hash


def test_update_document_catalog_is_idempotent(
    tmp_path,
    monkeypatch,
):
    root = tmp_path / "workspace"

    destination = root / "data" / "courses" / "note.md"
    destination.parent.mkdir(parents=True)

    content = "# Search\n\nInformation retrieval."

    destination.write_text(content, encoding="utf-8")

    monkeypatch.setenv("WORKSPACE_DIR", str(root))

    registered = json.loads(
        register_document.invoke({
            "original_path": "input/note.md",
            "current_path": "data/courses/note.md",
            "title": "Search",
            "category": "courses",
        })
    )

    assert registered["ok"]

    args = {
        "document_id": registered["document_id"],
        "indexing_status": "needs_sync",
        "excerpt_id": "a" * 64,
        "start_line": 1,
        "end_line": 3,
    }

    first = json.loads(
        update_document_catalog.invoke(args)
    )

    second = json.loads(
        update_document_catalog.invoke(args)
    )

    assert first["ok"]
    assert second["ok"]

    catalog = json.loads(
        (root / "catalog.json").read_text(encoding="utf-8")
    )

    document = catalog["documents"][0]

    assert len(document["excerpts"]) == 1
    assert document["indexing_status"] == "needs_sync"

    final = json.loads(
        update_document_catalog.invoke({
            "document_id": registered["document_id"],
            "indexing_status": "indexed",
        })
    )

    assert final["ok"]

    catalog = json.loads(
        (root / "catalog.json").read_text(encoding="utf-8")
    )

    assert catalog["documents"][0]["indexing_status"] == "indexed"
    assert len(catalog["documents"][0]["excerpts"]) == 1


def test_register_moved_document_preserves_identity(
    tmp_path,
    monkeypatch,
):
    root = tmp_path / "workspace"

    old_path = root / "data" / "courses" / "note.md"
    new_path = root / "data" / "projects" / "note.md"

    old_path.parent.mkdir(parents=True)

    content = "# Search\n\nInformation retrieval."
    old_path.write_text(content, encoding="utf-8")

    monkeypatch.setenv("WORKSPACE_DIR", str(root))

    args = {
        "original_path": "input/note.md",
        "current_path": "data/courses/note.md",
        "title": "Search",
        "category": "courses",
    }

    first = json.loads(register_document.invoke(args))
    assert first["ok"]

    catalog_path = root / "catalog.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))

    document = catalog["documents"][0]
    document["indexing_status"] = "indexed"
    document["excerpts"] = [{
        "excerpt_id": "a" * 64,
        "start_line": 1,
        "end_line": 3,
    }]

    catalog_path.write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    new_path.parent.mkdir(parents=True)
    old_path.rename(new_path)

    args["current_path"] = "data/projects/note.md"

    second = json.loads(register_document.invoke(args))
    assert second["ok"]

    assert second["document_id"] == first["document_id"]
    assert second["indexing_status"] == "needs_sync"

    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    document = catalog["documents"][0]

    assert document["current_path"] == "data/projects/note.md"
    assert document["content_hash"] == first["content_hash"]
    assert document["indexing_status"] == "needs_sync"
    assert len(document["excerpts"]) == 1