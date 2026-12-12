"""Shared agent plumbing: the LLM, tools that emit `tool_call` events, token accounting."""
from __future__ import annotations

import json
import os
from typing import Any, Callable

from crewai import LLM
from crewai.tools import BaseTool
from pydantic import BaseModel, ConfigDict, Field

from events.publisher import publish


OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


def make_llm(extra_headers: dict | None = None) -> LLM:
    """The LLM for both agents.

    - OPENAI_BASE_URL set: the Nasiko router (OpenAI-compatible), with its trace headers.
    - Otherwise OpenRouter via LiteLLM: LLM_MODEL (default openrouter/openai/gpt-4o-mini)
      and OPENROUTER_API_KEY. Nasiko headers are never sent to OpenRouter.
    """
    kw: dict[str, Any] = {"temperature": 0}
    if os.getenv("OPENAI_BASE_URL"):
        kw["model"] = os.getenv("LLM_MODEL", "openai/gpt-4o-mini")
        kw["base_url"] = os.getenv("OPENAI_BASE_URL")
        if extra_headers:
            kw["extra_headers"] = extra_headers
    else:
        model = os.getenv("LLM_MODEL", "openrouter/openai/gpt-4o-mini")
        kw["model"] = model if model.startswith("openrouter/") else f"openrouter/{model}"
        kw["base_url"] = OPENROUTER_BASE_URL
        kw["api_key"] = os.getenv("OPENROUTER_API_KEY")
    return LLM(**kw)


class StepCtx(BaseModel):
    """Who is calling: carried into every event a step emits."""
    run_id: str
    step: str
    attempt: int = 1
    agent: str
    trace_id: str | None = None

    def emit(self, type_: str, **kw) -> None:
        publish(type_, self.run_id, agent=self.agent, step=self.step, attempt=self.attempt,
                trace_id=self.trace_id, **kw)


class _Args(BaseModel):
    arg: str = Field(default="", description="The single argument the tool description names.")


class EventTool(BaseTool):
    """A CrewAI tool over a plain function of one string; every call emits `tool_call`."""
    model_config = ConfigDict(arbitrary_types_allowed=True)
    args_schema: type[BaseModel] = _Args
    fn: Callable[[str], Any]
    ctx: StepCtx

    def _run(self, arg: str = "") -> str:
        self.ctx.emit("tool_call", tool=self.name, data={"arg": arg})
        try:
            return json.dumps(self.fn(arg), default=str)
        except Exception as e:  # noqa: BLE001
            return json.dumps({"error": str(e)})


def usage(output) -> tuple[int, int]:
    u = getattr(output, "token_usage", None)
    if u is None:
        return 0, 0
    return int(getattr(u, "prompt_tokens", 0) or 0), int(getattr(u, "completion_tokens", 0) or 0)
