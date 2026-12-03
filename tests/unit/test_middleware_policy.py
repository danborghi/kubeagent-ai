import json
import logging
from pathlib import Path
from unittest.mock import Mock

import pytest

from kubeagent.config import ReadPolicy
from kubeagent.middleware import ToolDispatcher
from kubeagent.providers import HttpReadError, ReadError
from kubeagent.providers.mock import MockKubernetesProvider
from kubeagent.schemas import PodInput

ROOT = Path(__file__).resolve().parents[2] / "fixtures/incidents"
TARGET = PodInput(pod_name="checkout", namespace="kubeagent-lab")
ARGS = TARGET.model_dump()


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class UnstablePod:
    """Um único GET simulado. A política envolve exatamente o trecho que pode falhar."""

    def __init__(self, outcomes):
        self.transport = Mock(side_effect=outcomes)

    def read_pod(self, request, *, reader):
        return reader.fetch(self.transport)


def gate_for(source, clock, **overrides):
    return ToolDispatcher(
        source,
        TARGET,
        clock=clock,
        sleeper=clock.advance,
        deadline=5,
        policy=ReadPolicy(**overrides),
    )


@pytest.mark.parametrize("status", [429, 503])
def test_retry_cache_and_denial_produce_distinct_traces(status, caplog):
    pod = MockKubernetesProvider(ROOT / "a01").read_pod(TARGET)
    source = UnstablePod([HttpReadError(status, retry_after=2), pod])
    gate = gate_for(source, Clock())
    with caplog.at_level(logging.INFO, logger="kubeagent.tools"):
        first = gate.dispatch("consultar_pod", ARGS, call_id="c1")
        first.name = "changed-by-caller"
        assert gate.dispatch("consultar_pod", ARGS, call_id="c2").name == "checkout"
        with pytest.raises(ReadError) as denied:
            gate.dispatch("consultar_pod", ARGS | {"namespace": "producao"}, call_id="c3")
    assert denied.value.code == "target_denied"
    trace = [json.loads(r.message) for r in caplog.records if r.name == "kubeagent.tools"]
    assert [r["call_id"] for r in trace] == ["c1", "c2", "c3"]
    assert [r["source_reads"] for r in trace] == [2, 0, 0]
    assert [r["retries"] for r in trace] == [1, 0, 0]
    assert [r["cached"] for r in trace] == [False, True, False]
    assert trace[0]["duration_ms"] == 2000 and trace[2]["output_bytes"] == 0
    assert [call.args for call in source.transport.call_args_list] == [(5,), (3,)]


@pytest.mark.parametrize(
    ("failures", "code", "reads"),
    [
        ([HttpReadError(403)], "http_403", 1),
        ([HttpReadError(404)], "http_404", 1),
        ([HttpReadError(503), HttpReadError(503)], "http_503", 2),
        ([HttpReadError(429, retry_after=5)], "http_429", 1),
        ([TimeoutError()], "timeout", 1),
        ([ConnectionError()], "unavailable", 1),
    ],
)
def test_bounded_failures(failures, code, reads):
    gate = gate_for(UnstablePod(failures), Clock())
    with pytest.raises(ReadError) as error:
        gate.dispatch("consultar_pod", ARGS)
    assert error.value.code == code
    assert gate.records[0].source_reads == reads
    assert gate.records[0].output_bytes == 0


def test_retry_never_overdraws_read_budget():
    gate = gate_for(UnstablePod([HttpReadError(503)]), Clock(), max_reads=1)
    with pytest.raises(ReadError) as error:
        gate.dispatch("consultar_pod", ARGS)
    assert error.value.code == "read_limit"
    assert (gate.records[0].retries, gate.records[0].source_reads) == (0, 1)


def test_auxiliary_uid_read_counts_and_failure_is_not_cached():
    gate = gate_for(MockKubernetesProvider(ROOT / "b02"), Clock(), max_reads=2)
    gate.dispatch("consultar_pod", ARGS)
    for _ in range(2):
        with pytest.raises(ReadError) as error:
            gate.dispatch("ler_logs", ARGS)
        assert error.value.code == "read_limit"
    assert [r.source_reads for r in gate.records] == [1, 1, 0]
    assert not any(r.cached for r in gate.records)


def test_late_results_are_discarded_and_are_not_cached():
    clock = Clock()
    pod = MockKubernetesProvider(ROOT / "a01").read_pod(TARGET)
    source = UnstablePod([])

    def slow(timeout):
        assert timeout == 1
        clock.advance(2)
        return pod

    source.transport.side_effect = slow
    gate = gate_for(source, clock, read_timeout=1)
    with pytest.raises(ReadError) as error:
        gate.dispatch("consultar_pod", ARGS)
    assert error.value.code == "timeout"
    source.transport.side_effect = [pod]
    assert gate.dispatch("consultar_pod", ARGS).uid == pod.uid
    clock.advance(3)
    with pytest.raises(ReadError) as error:
        gate.dispatch("consultar_pod", ARGS)
    assert error.value.code == "deadline"
    assert [r.source_reads for r in gate.records] == [1, 1, 0]


def test_cache_key_uses_validated_defaults_and_separates_previous():
    gate = gate_for(MockKubernetesProvider(ROOT / "b02"), Clock())
    gate.dispatch("ler_logs", ARGS)
    gate.dispatch("ler_logs", ARGS | {"previous": False, "tail_lines": 40})
    gate.dispatch("ler_logs", ARGS | {"previous": True})
    assert [r.source_reads for r in gate.records] == [2, 0, 2]


def test_context_budget_charges_replayed_payloads():
    source = MockKubernetesProvider(ROOT / "b02")
    probe = gate_for(source, Clock())
    probe.dispatch("consultar_pod", ARGS)
    size = probe.records[0].output_bytes
    gate = gate_for(source, Clock(), max_context_bytes=size * 2)
    for _ in range(2):
        gate.dispatch("consultar_pod", ARGS)
    with pytest.raises(ReadError) as error:
        gate.dispatch("ler_eventos", ARGS)
    assert error.value.code == "context_limit"
    assert [r.source_reads for r in gate.records] == [1, 0, 0]
