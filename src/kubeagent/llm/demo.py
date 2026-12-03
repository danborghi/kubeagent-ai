"""Demonstração limitada à pergunta e à fixture fictícias da Fase 2."""

import argparse
import json
import os
from pathlib import Path

from langchain_core.messages import AIMessage, ToolMessage
from langsmith import tracing_context

from kubeagent.llm.prompts import PROMPT_VERSION
from kubeagent.llm.turn import Finding, InvestigationModel, Summary, TargetProposal, run_turn
from kubeagent.middleware import ToolDispatcher
from kubeagent.providers.mock import MockKubernetesProvider
from kubeagent.schemas import PodInput

QUESTION = "O que dizem os logs anteriores do pod checkout no namespace kubeagent-lab?"
TARGET = PodInput(pod_name="checkout", namespace="kubeagent-lab")


class ScriptedModel:
    """Respostas programadas para esta demonstração offline."""

    def extract_target(self, question):
        return TargetProposal(**TARGET.model_dump())

    def decide(self, messages):
        return AIMessage(
            content="",
            tool_calls=[
                {
                    "id": "consulta-demo",
                    "name": "ler_logs",
                    "args": TARGET.model_dump() | {"previous": True},
                }
            ],
        )

    def summarize(self, messages):
        result = next(m for m in messages if isinstance(m, ToolMessage))
        payload = json.loads(result.content)
        entries = payload.get("observacao", {}).get("entries", [])
        if not entries:
            return Summary(
                categoria="evidencias_insuficientes",
                achados=[],
                lacunas=["Faltou um registro da execução anterior."],
            )
        return Summary(
            categoria="observacao",
            achados=[
                Finding(
                    descricao="Última mensagem da execução anterior.",
                    evidencia=payload["id"],
                    trecho=entries[-1]["text"],
                )
            ],
            lacunas=[],
        )


def demonstrate(model: InvestigationModel, directory: Path) -> dict:
    proposal = model.extract_target(QUESTION)
    if proposal.model_dump() != TARGET.model_dump():
        raise ValueError("O alvo extraído diverge do alvo autorizado do laboratório.")
    dispatcher = ToolDispatcher(MockKubernetesProvider(directory), TARGET)
    turn = run_turn(model, dispatcher, TARGET, QUESTION)
    return {
        "prompt": PROMPT_VERSION,
        "alvo": TARGET.model_dump(),
        "chamadas": [{"ferramenta": r.tool, "resultado": r.outcome} for r in dispatcher.records],
        "resposta_da_ferramenta": {
            "tool_call_id": turn.reply.tool_call_id,
            "conteudo": json.loads(turn.reply.content),
        }
        if turn.reply
        else None,
        "sintese": turn.summary.model_dump(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modelo", choices=["simulado", "anthropic"], default="simulado")
    args = parser.parse_args()
    model = ScriptedModel()
    if args.modelo == "anthropic":
        if not os.environ.get("ANTHROPIC_API_KEY"):
            parser.error("Configure ANTHROPIC_API_KEY no ambiente para usar o provedor.")
        from kubeagent.llm.hosted import hosted_model

        model = hosted_model()
    with tracing_context(enabled=False):
        result = demonstrate(model, Path("fixtures/incidents/b02"))
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
