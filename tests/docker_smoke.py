"""Aceite da imagem local. Execute explicitamente com pytest tests/docker_smoke.py."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "kubeagent-ai:fase6"
RUN = [
    "docker",
    "run",
    "--rm",
    "--pull=never",
    "--network=none",
    "--read-only",
    "--tmpfs",
    "/tmp:rw,nosuid,nodev,size=32m",
    "--cap-drop=ALL",
    "--security-opt=no-new-privileges",
]


def output(*command):
    return subprocess.check_output(
        command, cwd=ROOT, env=os.environ | {"PYTHONIOENCODING": "utf-8"}, encoding="utf-8"
    )


def test_runtime():
    info = json.loads(output("docker", "image", "inspect", IMAGE))[0]
    print(f"Tamanho da imagem: {info['Size'] / 1024**2:.1f} MiB")
    assert info["Os"] == "linux"
    probe = """
import os, sys
from pathlib import Path
assert os.getuid() == os.getgid() == 10001
assert sys.version_info[:3] == (3, 14, 10)
assert sys.prefix == '/opt/venv'
assert {p.name for p in Path('/app').iterdir()} == {'fixtures'}
expected = {f'{case}/{file}.json' for case in ('a01', 'b02') for file in ('pod', 'events', 'logs')}
root = Path('/app/fixtures/incidents')
assert {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()} == expected
"""
    output(*RUN, "--entrypoint", "python", IMAGE, "-c", probe)


@pytest.mark.parametrize(
    ("case", "quote"), [("a01", "manifest unknown"), ("b02", "APP_MODE missing")]
)
def test_same_investigation(case, quote):
    args = ["Por que o pod checkout não sobe?", "--cenario", case, "--modelo", "simulado", "--json"]
    local = json.loads(output(sys.executable, "-m", "kubeagent.cli", *args))
    container = json.loads(output(*RUN, IMAGE, *args))
    assert container["status"] == "concluida"
    assert quote in container["diagnostico"]["achados"][0]["trecho"]
    for field in (
        "alvo",
        "uid",
        "motivo_parada",
        "chamadas_modelo",
        "leituras_fonte",
        "diagnostico",
    ):
        assert container[field] == local[field]
    for report in (local, container):
        for evidence in report["evidencias"].values():
            del evidence["observado_em"]
    assert container["evidencias"] == local["evidencias"]
    assert [call["tool"] for call in container["ferramentas"]] == [
        call["tool"] for call in local["ferramentas"]
    ]
