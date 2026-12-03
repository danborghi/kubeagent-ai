"""O laço decide quando parar. A próxima ferramenta vem da resposta do modelo."""

import json
import re
from time import monotonic

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.func import entrypoint, task
from langsmith import tracing_context

from kubeagent.agent.state import InvestigationState
from kubeagent.config import DEFAULT_READ_POLICY, ReadPolicy
from kubeagent.llm.prompts import INVESTIGATION_PROMPT
from kubeagent.llm.turn import InvestigationModel, Summary, text_values, validate_summary
from kubeagent.middleware import ToolDispatcher
from kubeagent.providers import KubernetesProvider, ReadError
from kubeagent.sanitization import public_call, sanitize_text, sanitize_tree
from kubeagent.schemas import PodInput


def partial(reason: str) -> Summary:
    return Summary(
        categoria="evidencias_insuficientes",
        achados=[],
        lacunas=[f"Diagnóstico parcial ({reason}). Consulte as evidências registradas."],
    )


def named_targets(query: str, label: str) -> set[str]:
    matches = re.findall(rf"\b{label}\s+[`'\"]?([a-z0-9.-]+)", query.lower())
    return {name.rstrip(".") for name in matches}


def investigate(
    question: str,
    model: InvestigationModel,
    provider: KubernetesProvider,
    *,
    namespace: str = "kubeagent-lab",
    max_tools: int = 5,
    max_model: int = 8,
    seconds: float = 75,
    read_policy: ReadPolicy = DEFAULT_READ_POLICY,
) -> dict:
    if max_tools < 1 or max_model < 2 or seconds <= 0:
        raise ValueError("Orçamento inválido para a investigação.")

    extract = task(model.extract_target)
    decide = task(model.decide)
    summarize = task(model.summarize)

    @entrypoint()
    def investigation(query: str) -> dict:
        state = InvestigationState(query)
        deadline = monotonic() + seconds
        state.model_calls += 1
        try:
            candidate = extract(query).result()
        except OSError, ValueError, RuntimeError:
            state.stop_reason = "falha_extracao"
            return state.report((), partial(state.stop_reason))
        names = {word.rstrip(".") for word in re.findall(r"[\w.-]+", query.lower())}
        if (
            not candidate.pod_name
            or candidate.pod_name not in names
            or named_targets(query, "pod") - {candidate.pod_name}
            or named_targets(query, "namespace") - {namespace}
            or candidate.namespace not in (None, namespace)
        ):
            state.stop_reason = "esclarecer_alvo"
            return state.report(
                (),
                Summary(
                    categoria="evidencias_insuficientes",
                    achados=[],
                    lacunas=[f"Informe um único nome exato de pod no namespace {namespace}."],
                ),
            )

        target = PodInput(pod_name=candidate.pod_name, namespace=namespace)
        state.target = target
        gate = ToolDispatcher(
            provider,
            target,
            max_calls=max_tools,
            policy=read_policy,
            deadline=deadline,
            clock=monotonic,
        )
        state.investigation_id = gate.investigation_id
        state.messages = [
            SystemMessage(content=INVESTIGATION_PROMPT),
            HumanMessage(content=f"Alvo autorizado: {target.model_dump_json()}\nPergunta: {query}"),
        ]

        @task
        def read(name: str, arguments: dict, call_id: str) -> dict:
            try:
                return {
                    "observacao": gate.dispatch(name, arguments, call_id=call_id).model_dump(
                        mode="json"
                    )
                }
            except ReadError as error:
                return {"erro": error.code}

        seen_ids: set[str] = set()
        while True:
            if monotonic() >= deadline:
                state.stop_reason = "prazo"
                break
            if len(gate.records) >= max_tools:
                state.stop_reason = "limite_ferramentas"
                break
            if state.stagnant_rounds >= 2:
                state.stop_reason = "sem_progresso"
                break
            if state.model_calls >= max_model - 1:  # guardar a última chamada para a síntese
                state.stop_reason = "limite_modelo"
                break
            state.model_calls += 1
            try:
                proposal = decide(list(state.messages)).result()
            except OSError, ValueError, RuntimeError:
                state.stop_reason = "falha_modelo"
                break
            ids = [call.get("id") for call in proposal.tool_calls]
            if (
                proposal.invalid_tool_calls
                or len(ids) != len(set(ids))
                or any(not ident or ident in seen_ids for ident in ids)
            ):
                state.stop_reason = "proposta_invalida"
                break
            if not ids:
                state.stop_reason = "modelo_finalizou"
                break
            seen_ids.update(ids)
            safe_calls = [public_call(call) for call in proposal.tool_calls]
            state.messages.append(AIMessage(content="", tool_calls=safe_calls))
            progressed = False
            for call, safe_call in zip(proposal.tool_calls, safe_calls, strict=True):
                if monotonic() >= deadline:
                    state.stop_reason = "prazo"
                if state.stop_reason != "em_curso":
                    gate.close()
                try:
                    payload = read(call["name"], call["args"], safe_call["id"]).result()
                except OSError, ValueError, RuntimeError:
                    state.stop_reason = "falha_ferramenta"
                    payload = {"erro": state.stop_reason}
                stops = {
                    "identity_changed": "identidade_alterada",
                    "read_limit": "limite_leituras",
                    "context_limit": "limite_contexto",
                    "deadline": "prazo",
                }
                if payload.get("erro") in stops:
                    state.stop_reason = stops[payload["erro"]]
                if "observacao" in payload:
                    try:
                        ref, new = state.observe(
                            call["name"], safe_call["args"], payload["observacao"]
                        )
                        payload = {"id": ref, **payload}
                        progressed |= new
                    except ValueError:
                        state.stop_reason = "identidade_alterada"
                        payload = {"erro": state.stop_reason}
                state.messages.append(
                    ToolMessage(
                        content=json.dumps(payload, ensure_ascii=False),
                        tool_call_id=safe_call["id"],
                        status="error" if "erro" in payload else "success",
                    )
                )
            state.stagnant_rounds = 0 if progressed else state.stagnant_rounds + 1
            if state.stop_reason != "em_curso":
                break

        if monotonic() >= deadline:
            state.stop_reason = "prazo"
        diagnostic = partial(state.stop_reason)
        if state.stop_reason not in {
            "prazo",
            "falha_modelo",
            "proposta_invalida",
            "identidade_alterada",
        }:
            state.messages.append(
                HumanMessage(
                    content=f"Faça a síntese sem novas consultas. Encerramento: {state.stop_reason}. Cite os IDs e indique lacunas."
                )
            )
            state.model_calls += 1
            try:
                synthesis = summarize(list(state.messages)).result()
                validate_summary(
                    synthesis,
                    {ref: set(text_values(item["dados"])) for ref, item in state.evidence.items()},
                )
                diagnostic = Summary.model_validate(sanitize_tree(synthesis.model_dump()))
            except OSError, ValueError, RuntimeError:
                if state.stop_reason == "modelo_finalizou":
                    state.stop_reason = "falha_sintese"
                diagnostic = partial(state.stop_reason)
        if monotonic() >= deadline:
            state.stop_reason = "prazo"
            diagnostic = partial(state.stop_reason)
        return state.report(gate.records, diagnostic)

    with tracing_context(enabled=False):
        return investigation.invoke(sanitize_text(question))
