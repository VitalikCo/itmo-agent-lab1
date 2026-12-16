
from __future__ import annotations

import asyncio
import json
import unicodedata
import uuid

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    ToolMessage,
)
from langgraph.errors import GraphRecursionError
from langchain.mcp import MCPAdapter

from src.agent.graph import build_agent, save_graph_diagram

from src.tools.filesystem import FILE_TOOLS

from src.tools.skills import load_skill
from src.tools.catalog import (
    register_document,
    update_document_catalog,
)


ROOT = Path(__file__).resolve().parents[2]

MCP_SERVER_PATH = (
    ROOT / "src" / "mcp_server" / "server.py"
)

TRACE_DIR = ROOT / "logs"
TRACE_FILE = TRACE_DIR / "agent_trace.jsonl"

MAX_TRACE_CONTENT = 8000
RECURSION_LIMIT = 25


def content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content

    return json.dumps(
        content,
        ensure_ascii=False,
        default=str,
    )


def log_event(data: dict) -> None:
    TRACE_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    record = {
        "timestamp": datetime.now(
            timezone.utc
        ).isoformat(),
        **data,
    }

    with TRACE_FILE.open(
        "a",
        encoding="utf-8",
    ) as f:
        f.write(
            json.dumps(
                record,
                ensure_ascii=False,
                default=str,
            )
            + "\n"
        )


def process_message(
    message,
    node_name,
    run_id,
    thread_id,
):
    """Display and record graph messages."""

    if isinstance(message, AIMessage):

        if message.tool_calls:
            for call in message.tool_calls:
                print(
                    f"\n[TOOL CALL] {call['name']}"
                )

                print(
                    "Arguments:",
                    json.dumps(
                        call["args"],
                        ensure_ascii=False,
                        indent=2,
                    ),
                )
        else:
            answer = content_to_text(
                message.content
            )

            if answer.strip():
                print(f"\n{answer}")

        log_event({
            "run_id": run_id,
            "thread_id": thread_id,
            "node": node_name,
            "message_type": "assistant",
            "content": content_to_text(
                message.content
            )[:MAX_TRACE_CONTENT],
            "tool_calls": message.tool_calls,
        })

    elif isinstance(message, ToolMessage):

        output = content_to_text(
            message.content
        )

        print(
            f"[TOOL RESULT] {message.name} "
            f"(tool_call_id={message.tool_call_id})"
        )

        print(output[:1200])

        log_event({
            "run_id": run_id,
            "thread_id": thread_id,
            "node": node_name,
            "message_type": "tool",
            "tool_name": message.name,
            "tool_call_id": message.tool_call_id,
            "status": getattr(
                message,
                "status",
                None,
            ),
            "content": output[:MAX_TRACE_CONTENT],
        })


async def run_agent_turn(
    agent,
    text: str,
    thread_id: str,
):
    """Execute one asynchronous agent turn."""

    run_id = str(uuid.uuid4())

    config = {
        "configurable": {
            "thread_id": thread_id,
        },
        "recursion_limit": RECURSION_LIMIT,
    }

    print("\n[AGENT] Processing...")

    log_event({
        "event": "user_message",
        "run_id": run_id,
        "thread_id": thread_id,
        "content": text,
    })

    try:

        async for part in agent.astream(
            {
                "messages": [
                    HumanMessage(content=text)
                ]
            },
            config=config,
            stream_mode="updates",
            version="v2",
        ):

            if part["type"] != "updates":
                continue

            for node_name, update in part["data"].items():

                print(
                    f"\n[GRAPH NODE] {node_name}"
                )

                for message in update.get(
                    "messages",
                    [],
                ):

                    process_message(
                        message,
                        node_name,
                        run_id,
                        thread_id,
                    )

        log_event({
            "event": "run_completed",
            "run_id": run_id,
            "thread_id": thread_id,
        })

    except GraphRecursionError:

        print(
            "\n[ERROR] Maximum execution steps reached."
        )

        log_event({
            "event": "recursion_limit",
            "run_id": run_id,
            "thread_id": thread_id,
        })

    except Exception as exc:

        print(
            f"\n[ERROR] {type(exc).__name__}: {exc}"
        )

        log_event({
            "event": "run_error",
            "run_id": run_id,
            "thread_id": thread_id,
            "error": str(exc),
        })


async def main():

    print("=" * 55)
    print("ITMO FILE ORGANIZER")
    print("=" * 55)

    if not MCP_SERVER_PATH.is_file():
        raise FileNotFoundError(
            f"MCP server not found: {MCP_SERVER_PATH}"
        )

    print("\nConnecting to Elasticsearch MCP server...")

    async with MCPAdapter(
        MCP_SERVER_PATH
    ) as adapter:

        # Discover tools exposed by the MCP server.
        mcp_tools = await adapter.list_tools()

        print("\nDiscovered MCP tools:")

        for tool in mcp_tools:
            print(f"  - {tool.name}")

        required_tools = {
            "upsert_excerpt",
            "search_excerpts",
        }

        discovered = {
            tool.name for tool in mcp_tools
        }

        missing = required_tools - discovered

        if missing:
            raise RuntimeError(
                f"Missing MCP tools: {missing}"
            )

        print("\nBuilding LangGraph agent...")

        agent = build_agent(
            extra_tools=mcp_tools
        )

        save_graph_diagram(agent)

        thread_id = str(uuid.uuid4())

        print("\nAgent initialized.")
        print(f"Thread ID: {thread_id}")

        print("\nAvailable tools:")

        all_tools = [
            *FILE_TOOLS,
            load_skill,
            register_document,
            update_document_catalog,
            *mcp_tools,
        ]

        for tool in all_tools:
            print(f"  - {tool.name}")

        print(f"\nTotal tools: {len(all_tools)}")

        print("\nCommands:")
        print("  /help   - show commands")
        print("  /multi  - enter multiline mode")
        print("  /exit   - exit application")
        print("  /quit   - exit application")

        print("\nReady!\n")

        
        while True:

            try:
                user_text = input("You: ")

                normalized = unicodedata.normalize(
                    "NFKC", user_text
                )

                command = "".join(
                    char
                    for char in normalized
                    if unicodedata.category(char) != "Cf"
                ).strip().casefold()

                if command == "/multi":
                    print(
                        "Multiline mode. "
                        "Enter /end on a separate line to submit."
                    )

                    lines = []

                    while True:
                        line = input("... ")

                        if line.strip().casefold() == "/end":
                            break

                        lines.append(line)

                    user_text = "\n".join(lines)

                    if not user_text.strip():
                        print("Empty message. Ignored.")
                        continue

                    command = ""

                else:
                    user_text = user_text.strip()

            except (KeyboardInterrupt, EOFError):
                print("\nExiting...")
                break


            if not user_text.strip():
                continue

            if command.lower() in {
                "/exit",
                "/quit",
                "exit",
                "quit",
            }:
                print("Goodbye!")
                break

            if command == "/help":
                print(
                    "\nAvailable commands:\n"
                    "/help - show this message\n"
                    "/exit - exit application\n"
                    "/quit - exit application"
                )
                continue

            # Reject unknown CLI commands instead of sending them to LLM.
            if command.startswith("/"):
                print(f"Unknown command: {user_text}")
                print("Type /help to see available commands.")
                continue

            await run_agent_turn(
                agent,
                user_text,
                thread_id,
            )


if __name__ == "__main__":
    asyncio.run(main())