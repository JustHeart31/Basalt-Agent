import io
import json
from typing import Any
from urllib import request

import pytest

from basalt_agent.models.openai_compat import ModelError, OpenAICompatModel, parse_openai_message
from basalt_agent.types import ToolSchema


def test_parse_openai_message_text_only() -> None:
    resp = parse_openai_message({"role": "assistant", "content": "hello"})

    assert resp.content == "hello"
    assert resp.tool_calls == ()


def test_parse_openai_message_handles_valid_and_malformed_tool_calls() -> None:
    resp = parse_openai_message(
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_ok",
                    "type": "function",
                    "function": {"name": "bash", "arguments": '{"command": "ls"}'},
                },
                {
                    "id": "call_bad",
                    "type": "function",
                    "function": {"name": "bash", "arguments": "{broken"},
                },
            ],
        }
    )

    assert len(resp.tool_calls) == 2
    assert resp.tool_calls[0].arguments == {"command": "ls"}
    assert resp.tool_calls[0].parse_error is None
    assert resp.tool_calls[1].parse_error is not None
    assert "invalid JSON arguments" in resp.tool_calls[1].parse_error


def test_openai_compat_model_generate_formats_request(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class FakeHTTPResponse:
        def __init__(self, payload: dict[str, Any]) -> None:
            self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

        def read(self) -> bytes:
            return self._buf.read()

        def __enter__(self) -> "FakeHTTPResponse":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def fake_urlopen(req: request.Request, timeout: float = 0.0) -> FakeHTTPResponse:
        captured["url"] = req.full_url
        captured["timeout"] = timeout
        assert isinstance(req.data, bytes)
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return FakeHTTPResponse(
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "all set",
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr(request, "urlopen", fake_urlopen)

    model = OpenAICompatModel(
        model="gpt-test",
        api_key="sk-test",
        base_url="https://example.com/v1/",
    )
    schema = ToolSchema(
        name="bash",
        description="run bash",
        parameters={"type": "object", "properties": {"command": {"type": "string"}}},
    )
    resp = model.generate([{"role": "user", "content": "hi"}], tools=[schema])

    assert captured["url"] == "https://example.com/v1/chat/completions"
    assert captured["body"]["model"] == "gpt-test"
    assert captured["body"]["tools"][0]["function"]["name"] == "bash"
    assert resp.content == "all set"
    assert resp.tool_calls == ()


def test_from_env_uses_openai_api_base_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_BASE", "https://proxy.example/v1")
    monkeypatch.setenv("BASALT_AGENT_MODEL", "deepseek-chat")

    model = OpenAICompatModel.from_env()
    assert model.api_key == "sk-env"
    assert model.base_url == "https://proxy.example/v1"
    assert model.model == "deepseek-chat"

    monkeypatch.delenv("OPENAI_API_KEY")
    with pytest.raises(ModelError, match="OPENAI_API_KEY"):
        OpenAICompatModel.from_env()
