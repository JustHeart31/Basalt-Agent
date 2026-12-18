"""基于全局对话历史（messages）、工具调度器与 Hook 机制的 Agent 主循环。"""

from collections.abc import Sequence

from basalt_agent.hooks import HookRegistry, StopContext
from basalt_agent.protocols import Model, Tool
from basalt_agent.skills import SkillLoader
from basalt_agent.tools.handler import ToolHandler
from basalt_agent.types import AgentResult, Message

DEFAULT_SYSTEM_PROMPT = (
    "You are Basalt, a concise and reliable assistant. "
    "Use the available tools (such as read_file, write_file, edit_file, bash, and todo_write) "
    "when you need to inspect or modify files, run commands, or track multi-step tasks, "
    "and answer directly once no more tool calls are needed."
)


class BasaltAgent:
    """以共享全局 `messages` 列表驱动的 Agent Loop。

    终止条件：当模型返回结果不再包含任何工具调用时触发 StopHook，允许停止则自然结束；
    同时提供 `max_steps` 上限作为不可绕过的防死循环安全护栏。
    """

    def __init__(
        self,
        model: Model,
        tools: Sequence[Tool] = (),
        *,
        tool_handler: ToolHandler | None = None,
        hooks: HookRegistry | None = None,
        skill_loader: SkillLoader | None = None,
        system_prompt: str | None = DEFAULT_SYSTEM_PROMPT,
        messages: list[Message] | None = None,
        max_steps: int | None = 20,
    ) -> None:
        if max_steps is not None and max_steps <= 0:
            raise ValueError("max_steps must be positive or None")
        if tool_handler is not None and tools:
            raise ValueError("Cannot specify both 'tools' and 'tool_handler'")
        if (
            tool_handler is not None
            and hooks is not None
            and tool_handler.hooks is not None
            and tool_handler.hooks is not hooks
        ):
            raise ValueError("Cannot specify hooks on both 'tool_handler' and 'BasaltAgent'")

        self.model = model
        self.max_steps = max_steps
        self.tool_handler = (
            tool_handler if tool_handler is not None else ToolHandler(tools, hooks=hooks)
        )
        self.hooks = hooks if hooks is not None else self.tool_handler.hooks
        self.skill_loader = skill_loader

        # 支持直接复用外部传入的全局 messages，或在初始化时拼装 system_prompt 与技能索引
        if messages is not None:
            self.messages = messages
        else:
            prompt_parts: list[str] = []
            if system_prompt:
                prompt_parts.append(system_prompt)
            if skill_loader is not None:
                skills_section = skill_loader.render_prompt_section()
                if skills_section:
                    prompt_parts.append(skills_section)
            if prompt_parts:
                self.messages = [{"role": "system", "content": "\n\n".join(prompt_parts)}]
            else:
                self.messages = []

    def run(self, prompt: str) -> AgentResult:
        """将用户输入追加到全局 `self.messages`，循环执行直至满足hook停止条件。"""
        self.messages.append({"role": "user", "content": prompt})

        steps = 0
        last_content = ""
        while True:
            if self.max_steps is not None and steps >= self.max_steps:
                if self.hooks is not None:
                    self.hooks.run_stop(
                        StopContext(
                            content=last_content,
                            steps=steps,
                            stop_reason="max_steps",
                            messages=tuple(self.messages),
                        )
                    )
                return AgentResult(
                    content=last_content,
                    steps=steps,
                    stop_reason="max_steps",
                    messages=self.messages,
                )

            steps += 1
            response = self.model.generate(self.messages, tools=self.tool_handler.schemas)
            self.messages.append(response.to_assistant_message())
            last_content = response.content or ""

            # 终止条件：LLM 不再发起工具调用，并经由 StopHook 确认允许停止
            if not response.tool_calls:
                if self.hooks is not None:
                    stop_decision = self.hooks.run_stop(
                        StopContext(
                            content=last_content,
                            steps=steps,
                            stop_reason="completed",
                            messages=tuple(self.messages),
                        )
                    )
                    if not stop_decision.allow_stop:
                        feedback = stop_decision.feedback or ""
                        self.messages.append({"role": "user", "content": feedback})
                        continue
                return AgentResult(
                    content=last_content,
                    steps=steps,
                    stop_reason="completed",
                    messages=self.messages,
                )

            for call in response.tool_calls:
                output = self.tool_handler.handle(call, hooks=self.hooks)
                self.messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": output,
                    }
                )
