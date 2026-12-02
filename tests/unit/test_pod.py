from pathlib import Path

import pytest
from pydantic import ValidationError

from kubeagent.schemas import PodInput, PodSnapshot

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "incidents"


def test_pod_json_preserves_phase_and_container_state():
    pod = PodSnapshot.model_validate_json((FIXTURES / "a01/pod.json").read_bytes())
    assert pod.phase == "Pending"
    assert pod.containers[0].current.reason == "ImagePullBackOff"
    assert pod.containers[0].previous is None


@pytest.mark.parametrize("name", ["", "../checkout", "CHECKOUT", "bad..name"])
def test_invalid_pod_name(name):
    with pytest.raises(ValidationError):
        PodInput(pod_name=name, namespace="kubeagent-lab")
