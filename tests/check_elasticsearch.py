
from elasticsearch import Elasticsearch


def main():
    client = Elasticsearch(
        "http://127.0.0.1:9200",
        request_timeout=10,
    )

    try:
        info = client.info()
        health = client.cluster.health()

        print("Elasticsearch connection: OK")
        print("Version:", info["version"]["number"])
        print("Cluster:", info["cluster_name"])
        print("Health:", health["status"])

    finally:
        client.close()


if __name__ == "__main__":
    main()
