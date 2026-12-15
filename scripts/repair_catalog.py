
import hashlib
import json
import shutil
import uuid

from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = PROJECT_ROOT / "workspace"
CATALOG = WORKSPACE / "catalog.json"

# Fixed namespace makes generated UUIDs reproducible.
NAMESPACE = uuid.UUID("e42b3f8a-7a72-4f9c-bd19-30d2608c3157")


def main():
    if not CATALOG.is_file():
        raise FileNotFoundError(CATALOG)

    workspace = WORKSPACE.resolve()

    data = json.loads(
        CATALOG.read_text(encoding="utf-8")
    )

    documents = data.get("documents")

    if not isinstance(documents, list):
        raise ValueError("Invalid catalog format")

    backup = WORKSPACE / "catalog.json.backup"

    if not backup.exists():
        shutil.copy2(CATALOG, backup)

    for document in documents:
        old_id = document.get("document_id")
        original_path = document.get("original_path")
        current_path = document.get("current_path")

        if not original_path or not current_path:
            raise ValueError(
                f"Missing path metadata: {document}"
            )

        relative_path = Path(current_path)

        if (
            relative_path.is_absolute()
            or ".." in relative_path.parts
        ):
            raise ValueError(
                f"Unsafe path: {current_path}"
            )

        file_path = (
            WORKSPACE / relative_path
        ).resolve(strict=True)

        if not file_path.is_relative_to(workspace):
            raise PermissionError(
                f"File outside workspace: {current_path}"
            )

        if not file_path.is_file():
            raise ValueError(
                f"Not a regular file: {current_path}"
            )

        # Read raw bytes, including for empty files.
        content = file_path.read_bytes()

        document["content_hash"] = hashlib.sha256(
            content
        ).hexdigest()

        # Preserve existing valid UUIDs.
        try:
            parsed_id = uuid.UUID(str(old_id))
            document["document_id"] = str(parsed_id)

        except (ValueError, TypeError, AttributeError):
            # UUID depends on original_path, not current_path.
            document["document_id"] = str(
                uuid.uuid5(
                    NAMESPACE,
                    f"itmo-agent-lab1:{original_path}",
                )
            )

        print(
            f"Updated: {current_path}\n"
            f"  ID: {document['document_id']}\n"
            f"  SHA256: {document['content_hash']}\n"
            f"  Size: {len(content)} bytes"
        )

    data["hash_algorithm"] = "sha256"
    data.pop("note", None)

    temporary = CATALOG.with_suffix(".json.tmp")

    temporary.write_text(
        json.dumps(
            data,
            ensure_ascii=False,
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )

    temporary.replace(CATALOG)

    print(
        f"\nSuccessfully updated "
        f"{len(documents)} documents."
    )


if __name__ == "__main__":
    main()
