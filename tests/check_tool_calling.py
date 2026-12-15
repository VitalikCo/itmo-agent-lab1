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

    if not tool_calls:
        print("FAIL: модель не вызвала инструмент.")
        print("Ответ модели:", response.content)
        return

    print(f"PASS: получено вызовов: {len(tool_calls)}")

    for call in tool_calls:
        print("Название:", call["name"])
        print("Аргументы:", call["args"])


if __name__ == "__main__":
    main()