"""Integração Anthropic. A síntese usa JSON Schema nativo, sem ferramentas."""

from collections.abc import Sequence

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from kubeagent.llm.prompts import TARGET_PROMPT
from kubeagent.llm.turn import Summary, TargetProposal
from kubeagent.tools import TOOL_CATALOG


def tool_descriptions() -> list[dict]:
    return [
        {
            "name": handler.__name__,
            "description": description,
            "input_schema": schema.model_json_schema(),
        }
        for handler, schema, description in TOOL_CATALOG
    ]


class AnthropicModel:
    def __init__(self, chat: ChatAnthropic):
        self._extract = chat.with_structured_output(TargetProposal, method="json_schema")
        self._decide = chat.bind_tools(tool_descriptions(), parallel_tool_calls=False)
        self._summarize = chat.with_structured_output(Summary, method="json_schema")

    def extract_target(self, question: str) -> TargetProposal:
        return self._extract.invoke(
            [SystemMessage(content=TARGET_PROMPT), HumanMessage(content=question)]
        )

    def decide(self, messages: Sequence[BaseMessage]) -> AIMessage:
        return self._decide.invoke(list(messages))

    def summarize(self, messages: Sequence[BaseMessage]) -> Summary:
        return self._summarize.invoke(list(messages))


def hosted_model() -> AnthropicModel:
    return AnthropicModel(
        ChatAnthropic(
            model="claude-haiku-5-5",
            max_tokens=1024,
            max_retries=0,
            timeout=20,
            thinking={"type": "disabled"},
        )
    )
