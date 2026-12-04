"""Fase 2: uma proposta, seu resultado e uma síntese, sem laço de investigação."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import Field

from kubeagent.llm.prompts import SYSTEM_PROMPT
from kubeagent.middleware import ToolDispatcher
from kubeagent.providers import ReadError
from kubeagent.sanitization import public_call, sanitize_text, sanitize_tree
from kubeagent.schemas import Contract, Label, PodInput, PodName


class TargetProposal(Contract):
    pod_name: PodName | None
    namespace: Label | None


class Finding(Contract):
    descricao: str = Field(min_length=1)
    evidencia: str
    trecho: str = Field(min_length=1)


class Summary(Contract):
    categoria: Literal[
        "observacao",
        "causa_confirmada",
        "causa_provavel",
        "evidencias_insuficientes",
        "nenhuma_falha_identificada",
    ]
    achados: list[Finding]
    lacunas: list[str]


@dataclass(frozen=True)
class TurnResult:
    summary: Summary
    reply: ToolMessage | None


class InvestigationModel(Protocol):
    def extract_target(self, question: str) -> TargetProposal: ...
    def decide(self, messages: Sequence[BaseMessage]) -> AIMessage: ...
    def summarize(self, messages: Sequence[BaseMessage]) -> Summary: ...


def text_values(value: object):
    """Folhas textuais do payload, usadas para verificar citações literais."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from text_values(child)
    elif isinstance(value, list):
        for child in value:
            yield from text_values(child)


def run_turn(
    model: InvestigationModel, dispatcher: ToolDispatcher, target: PodInput, question: str
) -> TurnResult:
    messages: list[BaseMessage] = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(
            content=f"Alvo autorizado: {target.model_dump_json()}\nPergunta: {sanitize_text(question)}"
        ),
    ]
    proposal = model.decide(messages)
    if proposal.invalid_tool_calls or len(proposal.tool_calls) > 1:
        raise ValueError("Proposta inválida: a demonstração aceita uma chamada bem formada.")

    evidence: dict[str, set[str]] = {}
    reply = None
    if proposal.tool_calls:
        call = proposal.tool_calls[0]
        if not call.get("id"):
            raise ValueError("Chamada sem identificador de correlação.")
        visible = public_call(call)
        messages.append(AIMessage(content="", tool_calls=[visible]))
        try:
            observation = dispatcher.dispatch(
                call["name"], call["args"], call_id=visible["id"]
            ).model_dump(mode="json")
        except ReadError as error:
            payload = {"erro": error.code}
            status = "error"
        else:
            evidence["E1"] = set(text_values(observation))
            payload = {"id": "E1", "observacao": observation}
            status = "success"
        reply = ToolMessage(
            content=json.dumps(payload, ensure_ascii=False),
            tool_call_id=visible["id"],
            status=status,
        )
        messages.append(reply)
    messages.append(HumanMessage(content="Finalize esta rodada. Use apenas a evidência recebida."))
    summary = model.summarize(messages)
    validate_summary(summary, evidence)
    return TurnResult(Summary.model_validate(sanitize_tree(summary.model_dump())), reply)


def validate_summary(summary: Summary, evidence: dict[str, set[str]]) -> None:
    if summary.categoria != "evidencias_insuficientes" and not summary.achados:
        raise ValueError("Uma conclusão precisa de achados com evidência.")
    if summary.categoria == "evidencias_insuficientes" and not any(summary.lacunas):
        raise ValueError("Indique qual evidência está faltando.")
    for finding in summary.achados:
        if finding.trecho not in evidence.get(finding.evidencia, set()):
            raise ValueError("A citação não corresponde à evidência desta rodada.")
