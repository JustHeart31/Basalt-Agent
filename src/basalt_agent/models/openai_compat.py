"""Zero-dependency OpenAI-compatible Chat Completions model adapter."""

import json
import os
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from urllib import error, request

from basalt_agent.types import Message, ModelResponse, ToolCall, ToolSchema


class ModelError(RuntimeError):
    """Raised when a model API request or response cannot be handled."""


def parse_openai_message(raw_message: dict[str, Any]) -> ModelResponse:
    """Parse an OpenAI Chat Completions assistant message dict into ModelResponse."""
    raw_content = raw_message.get("content")
    content = raw_content if isinstance(raw_content, str) else None

    raw_calls = raw_message.get("tool_calls") or []
    if not isinstance(raw_calls, list):
        raise ModelError(f"Expected 'tool_calls' list, got {type(raw_calls).__name__}")

    parsed_calls: list[ToolCall] = []
    for idx, item in enumerate(raw_calls):
        if not isinstance(item, dict):
            raise ModelError(f"Invalid tool_call entry at index {idx}")
        call_id = str(item.get("id") or f"call_{idx}")
        func = item.get("function") or {}
        if not isinstance(func, dict):
            raise ModelError(f"Invalid function payload in tool_call {call_id}")
        name = str(func.get("name") or "")
        raw_args = func.get("arguments")
        raw_args_str = raw_args if isinstance(raw_args, str) else json.dumps(raw_args or {})

        parsed_args: dict[str, Any] = {}
        parse_error: str | None = None
        if raw_args_str.strip():
            try:
                loaded = json.loads(raw_args_str)
            except json.JSONDecodeError as exc:
                parse_error = f"invalid JSON arguments: {exc.msg}"
            else:
                if isinstance(loaded, dict):
                    parsed_args = loaded
                else:
                    parse_error = (
                        f"expected JSON object for tool arguments, got {type(loaded).__name__}"
                    )

        parsed_calls.append(
            ToolCall(
                id=call_id,
                name=name,
                arguments=parsed_args,
                raw_arguments=raw_args_str,
                parse_error=parse_error,
            )
        )

    return ModelResponse(content=content, tool_calls=tuple(parsed_calls))


def _resolve_endpoint(base_url: str) -> str:
    cleaned = base_url.rstrip("/")
    if cleaned.endswith("/chat/completions"):
        return cleaned
    return f"{cleaned}/chat/completions"


@dataclass(slots=True)
class OpenAICompatModel:
    """Calls any OpenAI-compatible `/chat/completions` endpoint via Python stdlib."""

    model: str
    api_key: str
    base_url: str = "https://api.openai.com/v1"
    timeout_seconds: float = 60.0
    max_retries: int = 2
    temperature: float | None = None

    @classmethod
    def from_env(cls) -> "OpenAICompatModel":
        """Construct a client from standard environment variables."""
        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not api_key:
            raise ModelError("OPENAI_API_KEY is not set.")

        model = (
            os.environ.get("BASALT_AGENT_MODEL") or os.environ.get("OPENAI_MODEL") or ""
        ).strip()
        if not model:
            raise ModelError("BASALT_AGENT_MODEL (or OPENAI_MODEL) is not set.")

        base_url = (
            os.environ.get("OPENAI_BASE_URL")
            or os.environ.get("OPENAI_API_BASE")
            or "https://api.openai.com/v1"
        ).strip()
        return cls(model=model, api_key=api_key, base_url=base_url)

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema] = (),
    ) -> ModelResponse:
        """Send chat completion request and return parsed ModelResponse."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": list(messages),
        }
        if tools:
            payload["tools"] = [tool.to_openai_tool() for tool in tools]
        if self.temperature is not None:
            payload["temperature"] = self.temperature

        data = self._post_json(payload)
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ModelError(f"Unexpected response without choices: {data}")
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise ModelError(f"Unexpected choice message payload: {choices[0]}")
        return parse_openai_message(message)

    def _post_json(self, payload: dict[str, Any]) -> dict[str, Any]:
        endpoint = _resolve_endpoint(self.base_url)
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }

        for attempt in range(self.max_retries + 1):
            req = request.Request(endpoint, data=body, headers=headers, method="POST")
            try:
                with request.urlopen(req, timeout=self.timeout_seconds) as resp:
                    raw = resp.read().decode("utf-8")
                parsed = json.loads(raw)
                if not isinstance(parsed, dict):
                    raise ModelError(f"Expected JSON object response, got {type(parsed).__name__}")
                return parsed
            except error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")
                retryable = exc.code in {429, 500, 502, 503, 504}
                if not retryable or attempt == self.max_retries:
                    raise ModelError(f"HTTP {exc.code} from {endpoint}: {err_body}") from exc
            except error.URLError as exc:
                if attempt == self.max_retries:
                    raise ModelError(f"Request to {endpoint} failed: {exc.reason}") from exc
            time.sleep(2**attempt)

        raise ModelError(f"Request to {endpoint} failed after retries")
