
import asyncio
import json

from pathlib import Path

from langchain.mcp import MCPAdapter
import json


ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT / "workspace"

SERVER_PATH = (
    ROOT / "src" / "mcp_server" / "server.py"
)


def decode_tool_result(raw):
    """Convert MCP content blocks into a Python dictionary."""

    if isinstance(raw, dict):
        return raw

    if isinstance(raw, str):
        result = json.loads(raw)

    elif isinstance(raw, list):
        text_blocks = [
            block["text"]
            for block in raw
            if isinstance(block, dict)
            and block.get("type") == "text"
        ]

        if not text_blocks:
            raise ValueError(
                f"MCP returned no text blocks: {raw}"
            )

        result = json.loads("\n".join(text_blocks))

    else:
        raise TypeError(
            f"Unexpected MCP result type: {type(raw)}"
        )

    if not isinstance(result, dict):
        raise ValueError(
            "MCP result must contain a JSON object"
        )

    return result

async def main():
    async with MCPAdapter(SERVER_PATH) as adapter:

        tools = await adapter.list_tools()

        print("Discovered MCP tools:")

        for tool in tools:
            print(" -", tool.name)

        upsert = next(
            tool for tool in tools
            if tool.name == "upsert_excerpt"
        )

        search = next(
            tool for tool in tools
            if tool.name == "search_excerpts"
        )

        # Load a real document from the catalog.
        catalog = json.loads(
            (WORKSPACE / "catalog.json").read_text(
                encoding="utf-8"
            )
        )

        document = next(
            item for item in catalog["documents"]
            if item["current_path"]
            == "data/courses/search_basics.md"
        )

        file_path = (
            WORKSPACE / document["current_path"]
        )

        lines = file_path.read_text(
            encoding="utf-8"
        ).splitlines()

        excerpt_text = "\n".join(lines)

        args = {
            "document_id": document["document_id"],
            "current_path": document["current_path"],
            "title": document["title"],
            "category": document["category"],
            "content_hash": document["content_hash"],
            "start_line": 1,
            "end_line": len(lines),
            "text": excerpt_text,
        }

        print("\nWriting excerpt through MCP...")

        upsert_result = decode_tool_result(
            await upsert.ainvoke(args)
        )

        print(upsert_result)

        if not upsert_result.get("ok"):
            raise RuntimeError(
                "MCP upsert failed"
            )

        print("\nSearching Elasticsearch through MCP...")

        search_result = await search.ainvoke({
            "query": "информационный поиск",
            "limit": 5,
        })

        search_result = decode_tool_result(
            await search.ainvoke({
                "query": "информационный поиск",
                "limit": 5,
            })
        )

        print(search_result)

        if not search_result.get("ok"):
            raise RuntimeError(
                "MCP search failed"
            )

        if search_result["total"] < 1:
            raise RuntimeError(
                "Expected excerpt was not found"
            )

        print("\nMCP integration: SUCCESS")


if __name__ == "__main__":
    asyncio.run(main())
