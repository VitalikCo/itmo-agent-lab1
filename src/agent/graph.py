
from collections.abc import Sequence

from langchain.agents import create_agent
from langchain_core.tools import BaseTool
from langgraph.checkpoint.memory import InMemorySaver

from src.agent.llm import create_llm
from src.agent.prompt import SYSTEM_PROMPT
from src.tools.filesystem import FILE_TOOLS

from src.tools.skills import load_skill
from src.tools.catalog import (
    register_document,
    update_document_catalog,
)


def build_agent(
    extra_tools: Sequence[BaseTool] = (),
):
    """Create ReAct agent with local and MCP tools."""

    tools = [
        *FILE_TOOLS,
        load_skill,
        register_document,
        update_document_catalog,
        *extra_tools,
    ]

    checkpointer = InMemorySaver()

    agent = create_agent(
        model=create_llm(),
        tools=tools,
        system_prompt=SYSTEM_PROMPT,
        checkpointer=checkpointer,
        name="workspace_organizer",
    )

    return agent


def save_graph_diagram(agent) -> None:
    """Export the actual LangGraph topology to Mermaid."""
    from pathlib import Path

    output = Path("docs/agent_graph.mmd")
    output.parent.mkdir(parents=True, exist_ok=True)

    output.write_text(
        agent.get_graph().draw_mermaid(),
        encoding="utf-8",
    )
