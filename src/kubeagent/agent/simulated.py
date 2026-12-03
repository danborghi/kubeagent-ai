"""Modelo determinístico de laboratório. Só recebe o histórico público de mensagens."""

import json
import re

from langchain_core.messages import AIMessage, ToolMessage

from kubeagent.llm.turn import Finding, Summary, TargetProposal


class LabModel:
    def extract_target(self, question):
        pods = re.findall(r"\bpod\s+([a-z0-9.-]+)", question.lower())
        namespaces = re.findall(r"\bnamespace\s+([a-z0-9-]+)", question.lower())
        return TargetProposal(
            pod_name=pods[0].rstrip(".") if len(pods) == 1 else None,
            namespace=namespaces[0] if namespaces else None,
        )

    def decide(self, messages):
        opening = messages[1].content.splitlines()[0]
        target = json.loads(opening.removeprefix("Alvo autorizado: "))
        replies = [m for m in messages if isinstance(m, ToolMessage)]
        args = target.copy()
        if not replies:
            tool = "consultar_pod"
        elif len(replies) == 1 and replies[0].status == "success":
            snapshot = json.loads(replies[0].content)["observacao"]
            previous = next((c for c in snapshot["containers"] if c.get("previous")), None)
            if previous:
                tool = "ler_logs"
                args.update(container=previous["name"], previous=True)
            else:
                tool = "ler_eventos"
        else:
            return AIMessage(content="Encerrar a investigação.")
        return AIMessage(
            content="",
            tool_calls=[{"id": f"leitura-{len(replies) + 1}", "name": tool, "args": args}],
        )

    def summarize(self, messages):
        findings = []
        for message in messages:
            if not isinstance(message, ToolMessage) or message.status != "success":
                continue
            payload = json.loads(message.content)
            data = payload["observacao"]
            if data.get("items"):
                quote = data["items"][0]["message"]
                description = "Mensagem do evento associado ao UID do pod."
            elif data.get("entries"):
                quote = data["entries"][-1]["text"]
                description = "Última mensagem da execução anterior do container."
            else:
                continue
            findings.append(Finding(descricao=description, evidencia=payload["id"], trecho=quote))
        # Reconhece apenas as duas mensagens explícitas do laboratório.
        for finding in findings:
            if "manifest unknown" in finding.trecho:
                finding.descricao = "O registro não encontrou o manifesto da imagem solicitada."
                return Summary(categoria="causa_confirmada", achados=[finding], lacunas=[])
            if finding.trecho == "Startup failed: required APP_MODE missing":
                finding.descricao = "O aplicativo encerrou na inicialização por falta de APP_MODE."
                return Summary(categoria="causa_confirmada", achados=[finding], lacunas=[])
        return Summary(
            categoria="evidencias_insuficientes",
            achados=findings,
            lacunas=["Falta uma observação que explique a falha."],
        )
