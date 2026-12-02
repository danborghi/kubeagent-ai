"""Contratos de leitura compartilhados pelos providers."""

from typing import Protocol

from kubeagent.schemas import EventsInput, EventsView, LogsInput, LogsView, PodInput, PodSnapshot


class ReadError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class KubernetesProvider(Protocol):
    def read_pod(self, request: PodInput) -> PodSnapshot: ...
    def read_events(self, request: EventsInput) -> EventsView: ...
    def read_logs(self, request: LogsInput) -> LogsView: ...
