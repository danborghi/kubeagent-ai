"""Um dispatcher por investigação. As chamadas da Fase 1 são sequenciais."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from uuid import uuid4

from pydantic import ValidationError

from kubeagent.providers import KubernetesProvider, ReadError
from kubeagent.schemas import EventsInput, EventsView, LogsInput, LogsView, PodInput, PodSnapshot
from kubeagent.tools import consultar_pod, ler_eventos, ler_logs

type Observation = PodSnapshot | EventsView | LogsView


@dataclass(frozen=True)
class CallRecord:
    investigation_id: str
    number: int
    tool: str
    outcome: str


class ToolDispatcher:
    def __init__(self, provider: KubernetesProvider, target: PodInput, max_calls: int = 5):
        if max_calls < 1:
            raise ValueError("max_calls deve ser positivo.")
        self.investigation_id = str(uuid4())
        self._target = target.model_copy()
        self._max_calls = max_calls
        self._used = 0
        self._audit: list[CallRecord] = []

        def bind[T: PodInput](
            schema: type[T], handler: Callable[[KubernetesProvider, T], Observation]
        ):
            def execute(arguments: Mapping[str, object]) -> Observation:
                request = schema.model_validate(arguments)
                if (request.namespace, request.pod_name) != (
                    self._target.namespace,
                    self._target.pod_name,
                ):
                    raise ReadError("target_denied", "A consulta excede o alvo da investigação.")
                return handler(provider, request)

            return execute

        self._catalog = {
            "consultar_pod": bind(PodInput, consultar_pod),
            "ler_eventos": bind(EventsInput, ler_eventos),
            "ler_logs": bind(LogsInput, ler_logs),
        }

    @property
    def records(self) -> tuple[CallRecord, ...]:
        return tuple(self._audit)

    def dispatch(self, tool: str, arguments: Mapping[str, object]) -> Observation:
        outcome = "unexpected_error"
        try:
            if self._used >= self._max_calls:
                raise ReadError("tool_limit", "Limite de ferramentas atingido.")
            self._used += 1
            if tool not in self._catalog:
                raise ReadError("unknown_tool", "Ferramenta fora do catálogo.")
            result = self._catalog[tool](arguments)
            outcome = "ok"
            return result
        except ValidationError as exc:
            outcome = "invalid_arguments"
            raise ReadError(outcome, "Argumentos inválidos para a ferramenta.") from exc
        except ReadError as exc:
            outcome = exc.code
            raise
        finally:
            safe_name = tool if tool in self._catalog else "<desconhecida>"
            self._audit.append(
                CallRecord(self.investigation_id, len(self._audit) + 1, safe_name, outcome)
            )
