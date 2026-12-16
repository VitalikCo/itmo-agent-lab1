import os

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI


load_dotenv()


def create_llm() -> ChatOpenAI:
    """Создаёт подключение к университетской Qwen LLM."""

    required_vars = [
        "LLM_BASE_URL",
        "LLM_MODEL",
        "LLM_API_KEY",
    ]

    missing = [
        name for name in required_vars
        if not os.getenv(name)
    ]

    if missing:
        raise RuntimeError(
            f"Отсутствуют переменные окружения: {missing}"
        )

    return ChatOpenAI(
        base_url=os.environ["LLM_BASE_URL"],
        model=os.environ["LLM_MODEL"],
        api_key=os.environ["LLM_API_KEY"],
        temperature=0,
        max_tokens=32768,
        timeout=90,
        max_retries=1,
        use_responses_api=False,
    )