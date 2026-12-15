
import hashlib
import json
import uuid

from pathlib import Path


ROOT = Path("workspace").resolve()
DATA = (ROOT / "data").resolve()
CATALOG = ROOT / "catalog.json"


def main():
    catalog = json.loads(
        CATALOG.read_text(encoding="utf-8")
    )

    documents = catalog["documents"]

    assert len(documents) == 12, (
        f"Expected 12 documents, got {len(documents)}"
    )

    ids = set()
    paths = set()

    for doc in documents:
        # UUID must be valid and unique.
        document_id = str(
            uuid.UUID(doc["document_id"])
        )

        assert document_id not in ids, (
            f"Duplicate ID: {document_id}"
        )
        ids.add(document_id)

        # Current paths must be relative to data.
        relative = Path(doc["current_path"])

        assert not relative.is_absolute()
        assert ".." not in relative.parts

        file_path = (
            ROOT / relative
        ).resolve(strict=True)

        assert file_path.is_relative_to(DATA)
        assert file_path.is_file()

        # Every document has a valid SHA-256.
        actual_hash = hashlib.sha256(
            file_path.read_bytes()
        ).hexdigest()

        assert doc["content_hash"] == actual_hash, (
            f"Hash mismatch: {doc['current_path']}"
        )

        assert len(actual_hash) == 64

        assert doc["current_path"] not in paths
        paths.add(doc["current_path"])

        assert doc["indexing_status"] in {
            "indexed",
            "not_indexed",
            "needs_sync",
            "needs_reindex",
        }

        print(
            "PASS:",
            doc["current_path"],
            doc["indexing_status"],
        )

    actual_files = {
        p.relative_to(ROOT).as_posix()
        for p in DATA.rglob("*")
        if p.is_file() and not p.is_symlink()
    }

    assert actual_files == paths, (
        f"Filesystem/catalog mismatch.\n"
        f"Unregistered: {actual_files - paths}\n"
        f"Missing: {paths - actual_files}"
    )

    print("\nAll checks passed.")
    print("Documents:", len(documents))


if __name__ == "__main__":
    main()
