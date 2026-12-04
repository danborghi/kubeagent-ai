"""CLI do laboratório local da Fase 3."""

import argparse
import json
import logging
import os
from pathlib import Path

from kubeagent.agent.loop import investigate
from kubeagent.agent.simulated import LabModel
from kubeagent.providers import ReadError
from kubeagent.providers.mock import MockKubernetesProvider


def render(report: dict) -> str:
    target = report["alvo"]
    heading = f"{target['namespace']}/{target['pod_name']}" if target else "Alvo pendente"
    rows = [
        heading,
        f"{report['status']} · {report['motivo_parada']}",
        f"Diagnóstico: {report['diagnostico']['categoria']}",
    ]
    for finding in report["diagnostico"]["achados"]:
        rows.append(f"[{finding['evidencia']}] {finding['descricao']} — {finding['trecho']}")
    for gap in report["diagnostico"]["lacunas"]:
        rows.append(f"Lacuna: {gap}")
    for call in report["ferramentas"]:
        rows.append(f"  {call['number']}. {call['tool']} ({call['outcome']})")
    if report["status"] == "interrompida" and report["evidencias"]:
        rows.append(
            "Evidências preservadas: " + ", ".join(report["evidencias"]) + " (detalhes em --json)"
        )
    return "\n".join(rows)


def main():
    parser = argparse.ArgumentParser(description="Investigar um pod em uma fixture de laboratório.")
    parser.add_argument("pergunta")
    fixtures = Path("fixtures/incidents")
    cases = sorted(p.parent.name for p in fixtures.glob("*/pod.json"))
    parser.add_argument("--cenario", choices=cases, required=True)
    parser.add_argument("--modelo", choices=["simulado", "anthropic"], default="simulado")
    parser.add_argument(
        "--trace",
        action="store_true",
        help="Emitir metadados de cada chamada em JSON Lines no stderr.",
    )
    parser.add_argument(
        "--json", action="store_true", help="Imprimir o relatório com as evidências."
    )
    args = parser.parse_args()
    if args.trace:
        logger = logging.getLogger("kubeagent.tools")
        logger.setLevel(logging.INFO)
        logger.addHandler(logging.StreamHandler())
        logger.propagate = False
    try:
        source = MockKubernetesProvider(fixtures / args.cenario)
    except ReadError as error:
        parser.exit(2, f"{error}. Execute na raiz do projeto.\n")
    if args.modelo == "anthropic":
        if not os.getenv("ANTHROPIC_API_KEY"):
            parser.error("Configure ANTHROPIC_API_KEY para usar o provedor hospedado.")
        from kubeagent.llm.hosted import hosted_model

        model = hosted_model()
    else:
        model = LabModel()
    report = investigate(args.pergunta, model, source)
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render(report))


if __name__ == "__main__":
    main()
