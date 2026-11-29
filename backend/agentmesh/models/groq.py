import os
from collections.abc import Sequence
from typing import Any, Protocol

from langchain_core.messages import AIMessage, BaseMessage
from langchain_groq import ChatGroq
from pydantic import BaseModel, SecretStr

DEFAULT_GROQ_MODEL = "openai/gpt-oss-20b"


class WorkflowModel(Protocol):
    async def structured[Output: BaseModel](
        self, messages: Sequence[BaseMessage], schema: type[Output]
    ) -> Output: ...

    async def select_tool(
        self, messages: Sequence[BaseMessage], tools: list[dict[str, Any]]
    ) -> AIMessage: ...


class GroqConfigurationError(ValueError):
    """Live inference is missing required configuration."""


class GroqModel:
    def __init__(self, chat: ChatGroq) -> None:
        self._chat = chat

    async def structured[Output: BaseModel](
        self, messages: Sequence[BaseMessage], schema: type[Output]
    ) -> Output:
        structured_model = self._chat.with_structured_output(schema, method="json_schema")
        response = await structured_model.ainvoke(messages)
        if not isinstance(response, schema):
            raise ValueError("Groq did not return the requested structured output.")
        return response

    async def select_tool(
        self, messages: Sequence[BaseMessage], tools: list[dict[str, Any]]
    ) -> AIMessage:
        response = await self._chat.bind_tools(tools, tool_choice="required").ainvoke(messages)
        if not isinstance(response, AIMessage):
            raise ValueError("Groq did not return an assistant tool request.")
        return response


def create_groq_model() -> GroqModel:
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        raise GroqConfigurationError("Set GROQ_API_KEY in the terminal to use live inference.")

    model = os.getenv("GROQ_MODEL", DEFAULT_GROQ_MODEL).strip()
    if not model:
        raise GroqConfigurationError("GROQ_MODEL must name a Groq model.")

    chat = ChatGroq(
        model=model,
        api_key=SecretStr(key),
        temperature=0,
        reasoning_effort="low" if model == DEFAULT_GROQ_MODEL else None,
        model_kwargs={"max_completion_tokens": 1024},
        timeout=12,
        max_retries=0,
    )
    return GroqModel(chat)
