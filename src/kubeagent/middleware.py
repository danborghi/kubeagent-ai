"""Políticas sequenciais de leitura e auditoria para uma única investigação."""

import re
from collections.abc import Callable, Mapping
from time import monotonic, sleep
from uuid import uuid4

from pydantic import ValidationError

from kubeagent.config import DEFAULT_READ_POLICY, ReadPolicy
from kubeagent.providers import KubernetesProvider, ReadError
from kubeagent.providers.transport import ReadBudget, ToolReads
from kubeagent.sanitization import Observation, correlation_id, safe_observation, sanitize_text
from kubeagent.schemas import PodInput, PodSnapshot
from kubeagent.telemetry import CallRecord
from kubeagent.tools import TOOL_CATALOG


class ToolDispatcher:
    def __init__(
        self,
        provider: KubernetesProvider,
        target: PodInput,
        max_calls: int = 5,
        *,
        policy: ReadPolicy = DEFAULT_READ_POLICY,
        deadline: float | None = None,
        clock: Callable[[], float] = monotonic,
        sleeper: Callable[[float], None] = sleep,
    ):
        if max_calls < 1:
            raise ValueError("max_calls deve ser positivo.")
        self.investigation_id = str(uuid4())
        self._target = target.model_copy()
        self._provider = provider
        self._max_calls = max_calls
        self._catalog = {fn.__name__: (schema, fn) for fn, schema, _ in TOOL_CATALOG}
        self._audit: list[CallRecord] = []
        self._budget = ReadBudget(
            policy, clock() + 75 if deadline is None else deadline, clock, sleeper
        )
        self._bytes_left = policy.max_context_bytes
        self._cache: dict[tuple[str, str], tuple[Observation, int]] = {}
        self._uid: str | None = None
        self._closed = False

    @property
    def records(self) -> tuple[CallRecord, ...]:
        return tuple(self._audit)

    def close(self):
        self._closed = True
        self._cache.clear()

    def dispatch(
        self, tool: str, arguments: Mapping[str, object], *, call_id: str | None = None
    ) -> Observation:
        budget = self._budget
        started = budget.clock()
        number = len(self._audit) + 1
        reads_before = budget.used
        reader = ToolReads(budget)
        outcome, cached, sent = "unexpected_error", False, 0
        try:
            if number > self._max_calls:
                raise ReadError("tool_limit", "Limite de ferramentas atingido.")
            budget.remaining()
            if self._closed:
                raise ReadError("closed", "A investigação encerrou as leituras.")
            if tool not in self._catalog:
                raise ReadError("unknown_tool", "Ferramenta fora do catálogo.")
            schema, handler = self._catalog[tool]
            try:
                request = schema.model_validate(arguments)
            except ValidationError:
                raise ReadError(
                    "invalid_arguments", "Argumentos inválidos para a ferramenta."
                ) from None
            if (request.namespace, request.pod_name) != (
                self._target.namespace,
                self._target.pod_name,
            ):
                raise ReadError("target_denied", "A consulta excede o alvo da investigação.")
            key = (tool, request.model_dump_json())
            if self._bytes_left == 0:
                raise ReadError("context_limit", "Orçamento de contexto esgotado.")
            if key in self._cache:
                cached = True
                clean, size = self._cache[key]
                if size > self._bytes_left:
                    raise ReadError("context_limit", "Orçamento de contexto esgotado.")
            else:
                raw = handler(self._provider, request, reader)
                uid = raw.uid if isinstance(raw, PodSnapshot) else raw.pod_uid
                if self._uid is not None and self._uid != uid:
                    self.close()
                    raise ReadError("identity_changed", "A identidade do pod mudou.")
                self._uid = uid
                limit = min(budget.policy.max_result_bytes, self._bytes_left)
                try:
                    clean, size = safe_observation(raw, limit)
                except ReadError as error:
                    if error.code == "result_limit" and limit < budget.policy.max_result_bytes:
                        raise ReadError(
                            "context_limit", "Orçamento de contexto insuficiente."
                        ) from None
                    raise
                self._cache[key] = clean, size
            budget.remaining()
            self._bytes_left -= size
            outcome, sent = "ok", size
            return clean.model_copy(deep=True)
        except ReadError as error:
            # Mensagens de exceção do transporte podem conter URLs e credenciais.
            outcome = (
                error.code
                if re.fullmatch(r"http_[1-5]\d\d", error.code)
                or error.code
                in {
                    "tool_limit",
                    "closed",
                    "deadline",
                    "unknown_tool",
                    "invalid_arguments",
                    "target_denied",
                    "context_limit",
                    "identity_changed",
                    "result_limit",
                    "read_limit",
                    "timeout",
                    "unavailable",
                    "not_found",
                    "forbidden",
                    "container_required",
                    "unknown_container",
                    "invalid_fixture",
                    "unsafe_observation",
                }
                else "read_error"
            )
            message = (
                sanitize_text(str(error))
                if outcome == "container_required"
                else "Consulta recusada ou indisponível."
            )
            raise ReadError(outcome, message) from None
        finally:
            record = CallRecord(
                self.investigation_id,
                number,
                tool if tool in self._catalog else "<desconhecida>",
                outcome,
                correlation_id(call_id or f"consulta-{number}"),
                budget.used - reads_before,
                reader.retries,
                cached,
                round(1000 * (budget.clock() - started), 3),
                sent,
            )
            self._audit.append(record)
            record.emit()
