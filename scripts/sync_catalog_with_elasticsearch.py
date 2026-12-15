
import json
import os
import shutil

from pathlib import Path
from dotenv import load_dotenv
from elasticsearch import Elasticsearch


ROOT = Path(__file__).resolve().parents[1]

load_dotenv(ROOT / ".env")

WORKSPACE = ROOT / "workspace"
CATALOG = WORKSPACE / "catalog.json"
BACKUP = WORKSPACE / "catalog.json.pre_es_sync.backup"

ES_URL = os.getenv(
    "ELASTICSEARCH_URL",
    "http://127.0.0.1:9200",
)

ES_INDEX = os.getenv(
    "ELASTICSEARCH_INDEX",
    "itmo_excerpts",
)


def main():
    if not CATALOG.exists():
        raise FileNotFoundError(CATALOG)

    catalog = json.loads(
        CATALOG.read_text(encoding="utf-8")
    )

    es = Elasticsearch(ES_URL)

    try:
        response = es.search(
            index=ES_INDEX,
            query={"match_all": {}},
            size=1000,
        )

        total = response["hits"]["total"]["value"]

        if total > 1000:
            raise RuntimeError(
                "More than 1000 excerpts; "
                "implement pagination before syncing"
            )

        documents = {
            item["document_id"]: item
            for item in catalog["documents"]
        }

        indexed = {
            document_id: []
            for document_id in documents
        }

        mismatches = []

        for hit in response["hits"]["hits"]:
            source = hit["_source"]

            document_id = source["document_id"]

            if document_id not in documents:
                print(
                    "WARNING: Unknown document:",
                    document_id,
                )
                continue

            document = documents[document_id]

            if (
                source["content_hash"]
                != document["content_hash"]
                or source["current_path"]
                != document["current_path"]
            ):
                mismatches.append(document_id)
                print(
                    "WARNING: Metadata mismatch:",
                    document_id,
                )
                continue

            excerpt = {
                "excerpt_id": source["excerpt_id"],
                "start_line": source["start_line"],
                "end_line": source["end_line"],
            }

            if excerpt not in indexed[document_id]:
                indexed[document_id].append(excerpt)

        if not BACKUP.exists():
            shutil.copy2(CATALOG, BACKUP)

        for document_id, document in documents.items():

            excerpts = indexed[document_id]

            document["excerpts"] = excerpts

            if document_id in mismatches:
                document["indexing_status"] = "needs_sync"
            elif excerpts:
                document["indexing_status"] = "indexed"
            else:
                document["indexing_status"] = "not_indexed"

            print(
                f"{document['current_path']}: "
                f"{document['indexing_status']} "
                f"({len(excerpts)} excerpts)"
            )

        temporary = CATALOG.with_suffix(".json.tmp")

        temporary.write_text(
            json.dumps(
                catalog,
                ensure_ascii=False,
                indent=2,
            ) + "\n",
            encoding="utf-8",
        )

        temporary.replace(CATALOG)

        print("\nSynchronization complete.")
        print("Elasticsearch excerpts:", total)
        print(
            "Documents with excerpts:",
            sum(bool(v) for v in indexed.values()),
        )
        print("Metadata mismatches:", len(mismatches))

    finally:
        es.close()


if __name__ == "__main__":
    main()
