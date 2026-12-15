
import hashlib
import json
import uuid

from src.tools.catalog import register_document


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
