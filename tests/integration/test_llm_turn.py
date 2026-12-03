import json
import os
from pathlib import Path

import httpx2
import pytest
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AIMessage, ToolMessage
from langsmith import tracing_context

from kubeagent.llm.demo import QUESTION, TARGET, ScriptedModel, demonstrate
from kubeagent.llm.hosted import AnthropicModel, hosted_model
from kubeagent.llm.turn import Finding, Summary, run_turn
from kubeagent.middleware import ToolDispatcher
from kubeagent.providers.mock import MockKubernetesProvider

CASE = Path(__file__).resolve().parents[2] / "fixtures/incidents/b02"


def dispatch():
    return ToolDispatcher(MockKubernetesProvider(CASE), TARGET)


def test_three_capabilities_on_anthropic_wire_without_network():
    requests = []
    evidence_text = "Startup failed: required APP_MODE missing"

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        stop = "end_turn"
        if len(requests) == 1:
            content = [{"type": "text", "text": TARGET.model_dump_json()}]
        elif len(requests) == 2:
            stop = "tool_use"
            content = [
                {
                    "type": "tool_use",
                    "id": "req-42",
                    "name": "ler_logs",
                    "input": TARGET.model_dump() | {"previous": True},
                }
            ]
        else:
            answer = Summary(
                categoria="observacao",
                achados=[
                    Finding(
                        descricao="Erro registrado no início.", evidencia="E1", trecho=evidence_text
                    )
                ],
                lacunas=[],
            )
            content = [{"type": "text", "text": answer.model_dump_json()}]
        return httpx2.Response(
            200,
            json={
                "id": "msg-1",
                "model": "claude-haiku-5-5",
                "role": "assistant",
                "type": "message",
                "content": content,
                "stop_reason": stop,
                "stop_sequence": None,
                "usage": {"input_tokens": 12, "output_tokens": 8},
            },
        )

    with (
        httpx2.Client(transport=httpx2.MockTransport(respond)) as client,
        tracing_context(enabled=False),
    ):
        chat = ChatAnthropic(
            model="claude-haiku-5-5",
            api_key="synthetic-for-test",
            http_client=client,
            max_retries=0,
        )
        result = demonstrate(AnthropicModel(chat), CASE)
    extract, decide, summary = requests
    assert extract["output_config"]["format"]["type"] == "json_schema"
    assert {t["name"] for t in decide["tools"]} == {"consultar_pod", "ler_eventos", "ler_logs"}
    assert "tools" not in summary
    assert summary["output_config"]["format"]["type"] == "json_schema"
    blocks = [
        block
        for msg in summary["messages"]
        if isinstance(msg["content"], list)
        for block in msg["content"]
        if block["type"] == "tool_result"
    ]
    assert len(blocks) == 1 and blocks[0]["tool_use_id"] == "req-42"
    assert evidence_text in str(blocks[0]["content"])
    assert result["sintese"]["achados"][0]["trecho"] == evidence_text


@pytest.mark.parametrize(
    ("name", "args", "code"),
    [
        ("ler_segundo_cluster", {}, "unknown_tool"),
        ("ler_logs", TARGET.model_dump() | {"previous": "sim"}, "invalid_arguments"),
    ],
)
def test_refusal_returns_correlated_tool_error(name, args, code):
    class BadProposal(ScriptedModel):
        def decide(self, messages):
            return AIMessage(content="", tool_calls=[{"id": "x", "name": name, "args": args}])

        def summarize(self, messages):
            reply = next(m for m in messages if isinstance(m, ToolMessage))
            assert reply.tool_call_id == "x" and reply.status == "error"
            assert json.loads(reply.content) == {"erro": code}
            return super().summarize(messages)

    gate = dispatch()
    assert (
        run_turn(BadProposal(), gate, TARGET, QUESTION).summary.categoria
        == "evidencias_insuficientes"
    )
    assert gate.records[0].outcome == code


@pytest.mark.parametrize(("ref", "quote"), [("E9", "app"), ("E1", "OOMKilled")])
def test_plausible_schema_with_unsupported_citation_fails(ref, quote):
    class Unsupported(ScriptedModel):
        def summarize(self, messages):
            return Summary(
                categoria="causa_confirmada",
                achados=[
                    Finding(
                        descricao="O container excedeu o limite de memória.",
                        evidencia=ref,
                        trecho=quote,
                    )
                ],
                lacunas=[],
            )

    with pytest.raises(ValueError, match="citação"):
        run_turn(Unsupported(), dispatch(), TARGET, QUESTION)


def test_missing_correlation_id_stops_before_dispatch():
    class MissingID(ScriptedModel):
        def decide(self, messages):
            return AIMessage(
                content="",
                tool_calls=[{"id": None, "name": "consultar_pod", "args": TARGET.model_dump()}],
            )

    gate = dispatch()
    with pytest.raises(ValueError, match="identificador"):
        run_turn(MissingID(), gate, TARGET, QUESTION)
    assert not gate.records


@pytest.mark.skipif(
    os.getenv("KUBEAGENT_LIVE") != "1" or not os.getenv("ANTHROPIC_API_KEY"),
    reason="Smoke real exige opt-in e chave Anthropic.",
)
def test_live_model_public_fixture():
    with tracing_context(enabled=False):
        result = demonstrate(hosted_model(), CASE)
    assert len(result["chamadas"]) == 1
    assert result["chamadas"][0]["resultado"] == "ok"
    assert result["sintese"]["achados"]
