"""Contratos de leitura compartilhados pelos providers."""

from collections.abc import Callable
from typing import Protocol

from kubeagent.schemas import EventsInput, EventsView, LogsInput, LogsView, PodInput, PodSnapshot


class ReadError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class HttpReadError(ReadError):
    """Erro de transporte normalizado, com Retry-After já convertido em segundos."""

    def __init__(self, status: int, retry_after: float = 0):
        super().__init__(f"http_{status}", f"Consulta respondeu com HTTP {status}.")
        self.status = status
        self.retry_after = retry_after


class Reader(Protocol):
    def fetch[T](self, operation: Callable[[float], T]) -> T: ...


class KubernetesProvider(Protocol):
    def read_pod(self, request: PodInput, *, reader: Reader | None = None) -> PodSnapshot: ...
    def read_events(self, request: EventsInput, *, reader: Reader | None = None) -> EventsView: ...
    def read_logs(self, request: LogsInput, *, reader: Reader | None = None) -> LogsView: ...
