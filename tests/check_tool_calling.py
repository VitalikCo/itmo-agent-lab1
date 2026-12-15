from langchain_core.tools import tool

from src.agent.llm import create_llm


@tool
def confirm_tool_call(value: str) -> str:
    """Проверяет способность модели вызывать инструменты."""
    return f"TOOL_EXECUTED: {value}"


def main() -> None:
    llm = create_llm()

    model_with_tools = llm.bind_tools([
        confirm_tool_call,
    ])

    response = model_with_tools.invoke(
        "Обязательно вызови инструмент confirm_tool_call "
        "ровно один раз с аргументом value='tool_call_ok'. "
        "Не отвечай обычным текстом вместо вызова инструмента."
    )

    tool_calls = response.tool_calls

    if len(tool_calls) != 1:
        raise RuntimeError(
            f"Expected exactly one tool call, got {len(tool_calls)}"
        )

    call = tool_calls[0]

    if call["name"] != "confirm_tool_call":
        raise RuntimeError(
            f"Unexpected tool: {call['name']}"
        )

    if call["args"] != {"value": "tool_call_ok"}:
        raise RuntimeError(
            f"Unexpected arguments: {call['args']}"
        )

    print("PASS: tool calling works correctly")


if __name__ == "__main__":
    main()