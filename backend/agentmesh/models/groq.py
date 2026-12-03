import json
import os
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Protocol, runtime_checkable

from groq import APIConnectionError, APIStatusError, APITimeoutError
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_groq import ChatGroq
from pydantic import BaseModel, SecretStr

from agentmesh.orchestration.events import report_model_fallback, report_model_usage
from agentmesh.orchestration.models import TransientExecutionError
from agentmesh.policy import MAX_MODEL_MESSAGE_BYTES, PolicyFailure, require_text_size

from .token_budget import COMPLETION_TOKEN_LIMIT, DEFAULT_RUN_TOKEN_LIMIT, MAX_RUN_TOKEN_LIMIT, TokenBudget

DEFAULT_GROQ_MODEL = "openai/gpt-oss-20b"
GROQ_FREE_MODELS = frozenset({DEFAULT_GROQ_MODEL, "openai/gpt-oss-120b"})
GROQ_TEMPERATURE = 0
GROQ_REASONING_EFFORT = "low"
GROQ_REQUEST_TIMEOUT_SECONDS = 10


class WorkflowModel(Protocol):
    async def structured[Output: BaseModel](
        self, messages: Sequence[BaseMessage], schema: type[Output]
    ) -> Output: ...

    async def select_tool(
        self, messages: Sequence[BaseMessage], tools: list[dict[str, Any]]
    ) -> AIMessage: ...


@runtime_checkable
class RunScopedModel(Protocol):
    def for_run(self) -> WorkflowModel: ...


class GroqConfigurationError(ValueError):
    """Live inference has missing or unsupported configuration."""


class GroqModel:
    def __init__(
        self, chat: ChatGroq, fallback: ChatGroq | None = None, *, token_limit: int = DEFAULT_RUN_TOKEN_LIMIT,
    ) -> None:
        self._chat = chat
        self._fallback = fallback
        self._budget = TokenBudget(token_limit)

    def for_run(self) -> "GroqModel":
        return GroqModel(self._chat, self._fallback, token_limit=self._budget.limit)

    @property
    def model_id(self) -> str:
        return self._chat.model_name

    @property
    def token_limit(self) -> int:
        return self._budget.limit

    async def structured[Output: BaseModel](
        self, messages: Sequence[BaseMessage], schema: type[Output]
    ) -> Output:
        result = await self._request(
            messages, schema.model_json_schema(),
            lambda chat: chat.with_structured_output(schema, method="json_schema", include_raw=True).ainvoke(messages),
        )
        response = result["parsed"]
        if not isinstance(response, schema):
            raise ValueError("Groq did not return the requested structured output.")
        return response

    async def select_tool(
        self, messages: Sequence[BaseMessage], tools: list[dict[str, Any]]
    ) -> AIMessage:
        response = await self._request(
            messages, tools, lambda chat: chat.bind_tools(tools, tool_choice="required").ainvoke(messages),
        )
        if not isinstance(response, AIMessage):
            raise ValueError("Groq did not return an assistant tool request.")
        return response

    async def _request[Result](
        self, messages: Sequence[BaseMessage], definition: object, operation: Callable[[ChatGroq], Awaitable[Result]],
    ) -> Result:
        size = _request_size(messages, definition)
        try:
            return await self._attempt(self._chat, size, operation)
        except (TransientExecutionError, TimeoutError):
            if self._fallback is None:
                raise
        return await self._attempt(self._fallback, size, operation, is_fallback=True)

    async def _attempt[Result](
        self, chat: ChatGroq, size: int, operation: Callable[[ChatGroq], Awaitable[Result]], *, is_fallback: bool = False,
    ) -> Result:
        reservation = self._budget.reserve(size)
        if is_fallback:
            await report_model_fallback(chat.model_name)
        response = await _invoke(operation(chat))
        raw = response.get("raw") if isinstance(response, dict) else response
        counts = _token_usage(raw)
        if counts is not None:
            exceeded = self._budget.reconcile(reservation, counts[2])
            await report_model_usage(*counts, model_id=chat.model_name)
            if exceeded:
                raise PolicyFailure("token_budget_exhausted", "Provider-reported usage exhausted the run token budget.")
        return response


def _request_size(messages: Sequence[BaseMessage], definition: object) -> int:
    if (
        len(messages) != 2 or not isinstance(messages[0], SystemMessage) or not isinstance(messages[1], HumanMessage)
        or any(not isinstance(message.content, str) for message in messages)
    ):
        raise PolicyFailure("policy_denied", "Model calls require separate text messages for instructions and run data.")
    payload = json.dumps([*(message.content for message in messages), definition], ensure_ascii=False)
    return require_text_size(payload, MAX_MODEL_MESSAGE_BYTES, "model request")


def _token_usage(message: object) -> tuple[int, int, int] | None:
    if not isinstance(message, BaseMessage):
        return None
    usage = message.response_metadata.get("token_usage")
    if not isinstance(usage, dict):
        return None
    prompt, completion, total = (usage.get(key) for key in ("prompt_tokens", "completion_tokens", "total_tokens"))
    if type(prompt) is int and prompt > 0 and type(completion) is int and completion >= 0 and type(total) is int:
        if total == prompt + completion:
            return prompt, completion, total
    return None


async def _invoke[Result](operation: Awaitable[Result]) -> Result:
    try:
        return await operation
    except APITimeoutError:
        raise TimeoutError("Groq inference timed out.") from None
    except APIConnectionError:
        raise TransientExecutionError("Groq is temporarily unreachable.") from None
    except APIStatusError as exc:
        details = exc.body.get("error", exc.body) if isinstance(exc.body, dict) else None
        code = details.get("code") if isinstance(details, dict) else None
        if exc.status_code in {404, 408, 429} or exc.status_code >= 500 or (
            exc.status_code in {400, 403} and code in ("model_not_found", "model_decommissioned")
        ):
            raise TransientExecutionError("Groq is temporarily unavailable.") from None
        raise ValueError("Groq rejected the request.") from None


def create_groq_model(*, allow_fallback: bool = True) -> GroqModel:
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        raise GroqConfigurationError("Set GROQ_API_KEY in the terminal to use live inference.")

    model = os.getenv("GROQ_MODEL", DEFAULT_GROQ_MODEL).strip()
    fallback = os.getenv("GROQ_FALLBACK_MODEL", "").strip() if allow_fallback else ""
    if model not in GROQ_FREE_MODELS or (fallback and (fallback not in GROQ_FREE_MODELS or fallback == model)):
        raise GroqConfigurationError("Select distinct GPT-OSS 20B and 120B models for primary and optional fallback.")

    try:
        token_limit = int(os.getenv("AGENTMESH_RUN_TOKEN_LIMIT", str(DEFAULT_RUN_TOKEN_LIMIT)))
    except ValueError:
        raise GroqConfigurationError("AGENTMESH_RUN_TOKEN_LIMIT must be an integer.") from None
    if not COMPLETION_TOKEN_LIMIT <= token_limit <= MAX_RUN_TOKEN_LIMIT:
        raise GroqConfigurationError(
            f"AGENTMESH_RUN_TOKEN_LIMIT must be between {COMPLETION_TOKEN_LIMIT} and {MAX_RUN_TOKEN_LIMIT}."
        )

    def client(model_id: str) -> ChatGroq:
        return ChatGroq(
            model=model_id,
            api_key=SecretStr(key),
            temperature=GROQ_TEMPERATURE,
            reasoning_effort=GROQ_REASONING_EFFORT,
            model_kwargs={"max_completion_tokens": COMPLETION_TOKEN_LIMIT},
            timeout=5 if fallback else GROQ_REQUEST_TIMEOUT_SECONDS,
            max_retries=0,
        )

    return GroqModel(client(model), client(fallback) if fallback else None, token_limit=token_limit)
