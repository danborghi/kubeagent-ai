import json
from pathlib import Path
from shutil import copytree

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from kubeagent.agent.loop import investigate
from kubeagent.agent.simulated import LabModel
from kubeagent.cli import render
from kubeagent.config import ReadPolicy
from kubeagent.middleware import ToolDispatcher
from kubeagent.providers import ReadError
from kubeagent.providers.mock import MockKubernetesProvider
from kubeagent.schemas import PodInput

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures/incidents"
TARGET = PodInput(pod_name="checkout", namespace="kubeagent-lab")
QUESTION = "Por que o pod checkout não sobe?"


def test_secret_is_absent_before_model_and_all_outputs(tmp_path, caplog):
    case = copytree(FIXTURES / "b02", tmp_path / "case")
    marker = "SYNTHETIC_CREDENTIAL_456"
    logs = json.loads((case / "logs.json").read_text())
    logs[1]["entries"] += [
        {"text": f"Authorization: Bearer {marker}"},
        {"text": f"https://test:{marker}@example.invalid/connect"},
        {"text": f'{{"api_key": "{marker}"}}'},
        {"text": "-----BEGIN PRIVATE KEY-----"},
        {"text": marker},
        {"text": "-----END PRIVATE KEY-----"},
        {"text": "\x1b[31mtest\x1b[0m"},
    ]
    (case / "logs.json").write_text(json.dumps(logs))

    class Inspect(LabModel):
        def extract_target(self, question):
            assert marker not in question
            return super().extract_target(question)

        def decide(self, messages):
            assert marker not in str(messages)
            return super().decide(messages)

        def summarize(self, messages):
            assert marker not in str(messages)
            result = super().summarize(messages)
            result.lacunas.append(f"password={marker}")
            return result

    caplog.set_level("INFO", logger="kubeagent.tools")
    report = investigate(QUESTION + f" password={marker}", Inspect(), MockKubernetesProvider(case))
    assert report["status"] == "concluida"
    assert marker not in json.dumps(report) + render(report) + caplog.text
    assert "[oculto]" in json.dumps(report["evidencias"])
    assert "\x1b" not in str(report["evidencias"])
    assert report["leituras_fonte"] == 3
    assert report["bytes_observacoes"] == sum(r["output_bytes"] for r in report["ferramentas"])


@pytest.mark.parametrize(
    ("case_id", "tool", "filename", "field"),
    [("b02", "ler_logs", "logs.json", "text"), ("a01", "ler_eventos", "events.json", "message")],
)
def test_utf8_byte_limit_marks_partial_data(case_id, tool, filename, field, tmp_path):
    case = copytree(FIXTURES / case_id, tmp_path / "case")
    path = case / filename
    records = json.loads(path.read_text())
    long_text = 'ação😀"\\' * 800
    if tool == "ler_logs":
        records[1]["entries"][-1][field] = long_text
        extra = {"previous": True}
    else:
        records[0][field] = long_text
        extra = {}
    path.write_text(json.dumps(records))
    gate = ToolDispatcher(
        MockKubernetesProvider(case), TARGET, policy=ReadPolicy(max_result_bytes=600)
    )
    obs = gate.dispatch(tool, TARGET.model_dump() | extra)
    size = len(obs.model_dump_json().encode("utf-8"))
    assert size == gate.records[0].output_bytes <= 600
    assert obs.truncation == "sim" if tool == "ler_logs" else obs.partial
    clipped = obs.entries[-1].text if tool == "ler_logs" else obs.items[0].message
    assert clipped and long_text.startswith(clipped) and clipped != long_text


def test_budget_failure_in_batch_still_audits_every_proposal():
    class Batch(LabModel):
        def decide(self, messages):
            return AIMessage(
                content="",
                tool_calls=[
                    {"id": f"c{i}", "name": "ler_eventos", "args": TARGET.model_dump()}
                    for i in range(3)
                ],
            )

        def summarize(self, messages):
            assert [m.tool_call_id for m in messages if isinstance(m, ToolMessage)] == [
                "c0",
                "c1",
                "c2",
            ]
            return super().summarize(messages)

    report = investigate(
        QUESTION,
        Batch(),
        MockKubernetesProvider(FIXTURES / "a01"),
        read_policy=ReadPolicy(max_reads=1),
    )
    assert report["motivo_parada"] == "limite_leituras"
    assert [r["outcome"] for r in report["ferramentas"]] == ["read_limit", "closed", "closed"]
    assert report["leituras_fonte"] == 1


def test_replacement_invalidates_cached_data():
    class Replaced(MockKubernetesProvider):
        def read_events(self, request, *, reader):
            result = super().read_events(request, reader=reader)
            result.pod_uid = "new-uid"
            return result

    gate = ToolDispatcher(Replaced(FIXTURES / "a01"), TARGET)
    gate.dispatch("consultar_pod", TARGET.model_dump())
    for tool, expected in [("ler_eventos", "identity_changed"), ("consultar_pod", "closed")]:
        with pytest.raises(ReadError) as error:
            gate.dispatch(tool, TARGET.model_dump())
        assert error.value.code == expected
