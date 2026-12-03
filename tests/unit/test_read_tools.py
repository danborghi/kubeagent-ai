import json
from pathlib import Path
from shutil import copytree
from unittest.mock import Mock

import pytest

from kubeagent.middleware import ToolDispatcher
from kubeagent.providers import ReadError
from kubeagent.providers.mock import MockKubernetesProvider
from kubeagent.schemas import PodInput

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures/incidents"
TARGET = PodInput(namespace="kubeagent-lab", pod_name="checkout")
ARGS = TARGET.model_dump()


def dispatcher(case):
    return ToolDispatcher(MockKubernetesProvider(FIXTURES / case), TARGET)


def test_events_match_uid_and_missing_logs_are_unavailable():
    investigation = dispatcher("a01")
    snapshot = investigation.dispatch("consultar_pod", ARGS)
    events = investigation.dispatch("ler_eventos", ARGS)
    assert [event.resource.uid for event in events.items] == [snapshot.uid]
    assert "manifest unknown" in events.items[0].message
    assert not investigation.dispatch("ler_logs", ARGS).available


def test_events_tail_in_reverse_chronological_order(tmp_path):
    case = copytree(FIXTURES / "a01", tmp_path / "case")
    path = case / "events.json"
    events = json.loads(path.read_text())
    earlier = dict(events[0], last_seen="2026-11-30T12:00:00Z")
    path.write_text(json.dumps([earlier, *events]))
    result = ToolDispatcher(MockKubernetesProvider(case), TARGET).dispatch(
        "ler_eventos", ARGS | {"limit": 1}
    )
    assert result.partial and len(result.items) == 1
    assert result.items[0].last_seen.minute == 4


def test_previous_log_is_distinct_from_available_empty_log():
    investigation = dispatcher("b02")
    current = investigation.dispatch("ler_logs", ARGS)
    previous = investigation.dispatch("ler_logs", ARGS | {"previous": True, "tail_lines": 1})
    assert current.available and current.entries == []
    assert previous.available and previous.truncation == "sim"
    assert [entry.text for entry in previous.entries] == [
        "Startup failed: required APP_MODE missing"
    ]


def test_init_container_requires_explicit_selection(tmp_path):
    case = copytree(FIXTURES / "b02", tmp_path / "case")
    path = case / "pod.json"
    pod = json.loads(path.read_text())
    pod["init_containers"] = [{"name": "bootstrap", "image": "lab/init:v1"}]
    path.write_text(json.dumps(pod))
    investigation = ToolDispatcher(MockKubernetesProvider(case), TARGET)
    with pytest.raises(ReadError) as exc:
        investigation.dispatch("ler_logs", ARGS)
    assert exc.value.code == "container_required"
    logs = investigation.dispatch("ler_logs", ARGS | {"container": "bootstrap"})
    assert not logs.available


@pytest.mark.parametrize(
    ("tool", "extra", "error"),
    [
        ("ler_eventos", {"limit": 0}, "invalid_arguments"),
        ("ler_logs", {"tail_lines": 101}, "invalid_arguments"),
        ("ler_logs", {"previous": "false"}, "invalid_arguments"),
        ("ler_logs", {"container": "other"}, "unknown_container"),
        ("consultar_pod", {"namespace": "outro"}, "target_denied"),
        ("consultar_pod", {"pod_name": "outro"}, "target_denied"),
        ("consultar_pod", {"extra": True}, "invalid_arguments"),
        ("outra", {}, "unknown_tool"),
    ],
)
def test_rejections_are_audited(tool, extra, error):
    investigation = dispatcher("a01")
    with pytest.raises(ReadError) as exc:
        investigation.dispatch(tool, ARGS | extra)
    assert exc.value.code == investigation.records[0].outcome == error


def test_sixth_proposal_never_reaches_provider_and_budget_is_per_investigation():
    spy = Mock(wraps=MockKubernetesProvider(FIXTURES / "a01"))
    investigation = ToolDispatcher(spy, TARGET)
    for _ in range(5):
        investigation.dispatch("consultar_pod", ARGS)
    with pytest.raises(ReadError) as exc:
        investigation.dispatch("consultar_pod", ARGS)
    assert exc.value.code == "tool_limit"
    assert spy.read_pod.call_count == 1
    assert [r.cached for r in investigation.records[:5]] == [False, True, True, True, True]
    assert [r.number for r in investigation.records] == list(range(1, 7))
    assert investigation.records[-1].outcome == "tool_limit"
    another = ToolDispatcher(spy, TARGET)
    another.dispatch("consultar_pod", ARGS)
    assert another.investigation_id != investigation.investigation_id


def test_invalid_argument_consumes_slot():
    spy = Mock(wraps=MockKubernetesProvider(FIXTURES / "a01"))
    investigation = ToolDispatcher(spy, TARGET, max_calls=1)
    for args, expected in [({}, "invalid_arguments"), (ARGS, "tool_limit")]:
        with pytest.raises(ReadError) as exc:
            investigation.dispatch("consultar_pod", args)
        assert exc.value.code == expected
    spy.read_pod.assert_not_called()


@pytest.mark.parametrize("invalid", [None, "{", "{}"])
def test_missing_or_corrupt_fixture_is_source_error(tmp_path, invalid):
    case = copytree(FIXTURES / "a01", tmp_path / "case")
    path = case / "pod.json"
    if invalid is None:
        path.unlink()
    else:
        path.write_text(invalid)
    with pytest.raises(ReadError) as exc:
        MockKubernetesProvider(case)
    assert exc.value.code == "invalid_fixture"


def test_absent_pod_distinct_from_denied_target():
    request = PodInput(namespace="kubeagent-lab", pod_name="ausente")
    investigation = ToolDispatcher(MockKubernetesProvider(FIXTURES / "a01"), request)
    with pytest.raises(ReadError) as exc:
        investigation.dispatch("consultar_pod", request.model_dump())
    assert exc.value.code == "not_found"
