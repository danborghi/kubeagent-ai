from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from uuid import uuid4

from langchain_core.messages import BaseMessage

from kubeagent.llm.turn import Summary
from kubeagent.schemas import PodInput
from kubeagent.telemetry import CallRecord


@dataclass
class InvestigationState:
    question: str
    investigation_id: str = field(default_factory=lambda: str(uuid4()))
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    target: PodInput | None = None
    uid: str | None = None
    messages: list[BaseMessage] = field(default_factory=list)
    evidence: dict[str, dict] = field(default_factory=dict)
    model_calls: int = 0
    stagnant_rounds: int = 0
    stop_reason: str = "em_curso"

    def observe(self, tool: str, arguments: dict, observation: dict) -> tuple[str, bool]:
        """Uma releitura com novo horário de coleta mantém o mesmo ID de evidência."""
        uid = observation.get("uid") or observation["pod_uid"]
        if self.uid is not None and self.uid != uid:
            raise ValueError("identidade_alterada")
        self.uid = uid
        facts = {k: v for k, v in observation.items() if k != "observed_at"}
        for ref, existing in self.evidence.items():
            if existing["ferramenta"] == tool and existing["dados"] == facts:
                return ref, False
        ref = f"E{len(self.evidence) + 1}"
        self.evidence[ref] = {
            "ferramenta": tool,
            "argumentos": arguments,
            "dados": facts,
            "observado_em": observation["observed_at"],
        }
        return ref, True

    def report(self, records: tuple[CallRecord, ...], summary: Summary) -> dict:
        return {
            "investigation_id": self.investigation_id,
            "pergunta": self.question,
            "alvo": self.target.model_dump() if self.target else None,
            "uid": self.uid,
            "inicio": self.started_at.isoformat(),
            "fim": datetime.now(UTC).isoformat(),
            "status": "concluida" if self.stop_reason == "modelo_finalizou" else "interrompida",
            "motivo_parada": self.stop_reason,
            "chamadas_modelo": self.model_calls,
            "leituras_fonte": sum(r.source_reads for r in records),
            "bytes_observacoes": sum(r.output_bytes for r in records),
            "ferramentas": [asdict(record) for record in records],
            "evidencias": self.evidence,
            "diagnostico": summary.model_dump(),
        }
