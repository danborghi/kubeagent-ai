import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from kubeagent.agent.loop import investigate
from kubeagent.agent.simulated import LabModel
from kubeagent.cli import render
from kubeagent.llm.turn import Finding, Summary
from kubeagent.providers.mock import MockKubernetesProvider

QUESTION = "Por que o pod checkout não sobe?"
ROOT = Path(__file__).resolve().parents[2] / "fixtures/incidents"
TARGET = {"namespace": "kubeagent-lab", "pod_name": "checkout"}


def source(case="a01"):
    return MockKubernetesProvider(ROOT / case)


@pytest.mark.parametrize(
    ("case", "next_tool", "quote"),
    [
        ("a01", "ler_eventos", "manifest unknown"),
        ("b02", "ler_logs", "APP_MODE missing"),
    ],
)
def test_same_question_different_evidence(case, next_tool, quote):
    class InspectMessages(LabModel):
        def decide(self, messages):
            assert all(case not in m.content and "fixtures/" not in m.content for m in messages)
            return super().decide(messages)

    report = investigate(QUESTION, InspectMessages(), source(case))
    assert report["status"] == "concluida"
    assert report["chamadas_modelo"] == 5  # extração, três decisões, síntese
    assert [r["tool"] for r in report["ferramentas"]] == ["consultar_pod", next_tool]
    finding = report["diagnostico"]["achados"][0]
    assert quote in finding["trecho"]
    assert report["evidencias"][finding["evidencia"]]["ferramenta"] == next_tool
    assert quote in render(json.loads(json.dumps(report)))


@pytest.mark.parametrize(
    "question",
    [
        "Por que não sobe?",
        "Ver pod checkout e pod billing.",
        "Ver pod checkout no namespace producao.",
    ],
)
def test_unclear_or_unauthorized_target_stops_before_read(question):
    provider = Mock()
    report = investigate(question, LabModel(), provider)
    assert report["motivo_parada"] == "esclarecer_alvo"
    assert report["chamadas_modelo"] == 1
    assert not provider.mock_calls


@pytest.mark.parametrize(
    ("budgets", "reason", "model_calls", "reads"),
    [
        ({"max_tools": 1}, "limite_ferramentas", 3, 1),
        ({"max_model": 3}, "limite_modelo", 3, 1),
        ({"max_model": 2}, "limite_modelo", 2, 0),
    ],
)
def test_independent_budgets_reserve_final_call(budgets, reason, model_calls, reads):
    report = investigate(QUESTION, LabModel(), source(), **budgets)
    assert report["motivo_parada"] == reason
    assert report["chamadas_modelo"] == model_calls
    assert len(report["ferramentas"]) == reads
    assert len(report["evidencias"]) == reads


class RepeatRead(LabModel):
    def decide(self, messages):
        return AIMessage(
            content="",
            tool_calls=[{"id": f"t-{len(messages)}", "name": "consultar_pod", "args": TARGET}],
        )


def test_model_can_skip_pod_snapshot_and_start_with_events():
    class EventsFirst(LabModel):
        def decide(self, messages):
            if any(isinstance(m, ToolMessage) for m in messages):
                return AIMessage(content="O evento já explica a falha.")
            return AIMessage(
                content="", tool_calls=[{"id": "first", "name": "ler_eventos", "args": TARGET}]
            )

    report = investigate(QUESTION, EventsFirst(), source())
    assert [r["tool"] for r in report["ferramentas"]] == ["ler_eventos"]
    assert report["diagnostico"]["achados"][0]["evidencia"] == "E1"


def test_model_failure_after_first_read_preserves_observation():
    class Offline(LabModel):
        def decide(self, messages):
            if any(isinstance(m, ToolMessage) for m in messages):
                raise ConnectionError
            return super().decide(messages)

    report = investigate(QUESTION, Offline(), source())
    assert report["motivo_parada"] == "falha_modelo"
    assert report["chamadas_modelo"] == 3
    assert report["evidencias"]["E1"]["dados"]["name"] == "checkout"


def test_repeat_read_stops_without_manufacturing_new_evidence():
    report = investigate(QUESTION, RepeatRead(), source())
    assert report["motivo_parada"] == "sem_progresso"
    assert len(report["ferramentas"]) == 3
    assert list(report["evidencias"]) == ["E1"]


def test_batch_errors_are_correlated_and_never_bypass_gate():
    class Batch(LabModel):
        def decide(self, messages):
            return AIMessage(
                content="",
                tool_calls=[
                    {"id": str(i), "name": "consultar_pod", "args": TARGET} for i in range(3)
                ],
            )

        def summarize(self, messages):
            replies = [m for m in messages if isinstance(m, ToolMessage)]
            assert [m.tool_call_id for m in replies] == ["0", "1", "2"]
            assert [m.status for m in replies] == ["success", "error", "error"]
            return super().summarize(messages)

    provider = Mock(wraps=source())
    report = investigate(QUESTION, Batch(), provider, max_tools=1)
    assert provider.read_pod.call_count == 1
    assert [r["outcome"] for r in report["ferramentas"]] == ["ok", "tool_limit", "tool_limit"]
    assert report["diagnostico"]["lacunas"] == ["Falta uma observação que explique a falha."]


@pytest.mark.parametrize("invalid", [True, False])
def test_failed_synthesis_keeps_collected_evidence(invalid):
    class Faulty(LabModel):
        def summarize(self, messages):
            if invalid:
                return Summary(
                    categoria="causa_confirmada",
                    achados=[Finding(descricao="Memória", evidencia="E9", trecho="OOMKilled")],
                    lacunas=[],
                )
            raise TimeoutError

    report = investigate(QUESTION, Faulty(), source())
    assert report["motivo_parada"] == "falha_sintese"
    assert report["diagnostico"]["achados"] == []
    assert set(report["evidencias"]) == {"E1", "E2"}


def test_deadline_disables_reads_and_synthesis(monkeypatch):
    clock = Mock(side_effect=[0.0, 76.0, 76.0, 76.0])
    monkeypatch.setattr("kubeagent.agent.loop.monotonic", clock)
    report = investigate(QUESTION, LabModel(), source())
    assert report["motivo_parada"] == "prazo"
    assert report["chamadas_modelo"] == 1
    assert not report["ferramentas"]
