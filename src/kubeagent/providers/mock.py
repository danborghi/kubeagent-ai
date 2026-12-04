"""Carrega uma fotografia fictícia identificada por um diretório escolhido pelo operador."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import TypeAdapter, ValidationError

from kubeagent.providers import HttpReadError, Reader, ReadError
from kubeagent.schemas import (
    Contract,
    Event,
    EventsInput,
    EventsView,
    Label,
    LogEntry,
    LogsInput,
    LogsView,
    PodInput,
    PodSnapshot,
)


class RecordedLog(Contract):
    pod_uid: str
    container: Label
    previous: bool
    entries: list[LogEntry]


class RecordedTransport(Contract):
    pod: Literal["403", "404", "timeout"]


def load_json[T](path: Path, adapter: TypeAdapter[T]) -> T:
    try:
        return adapter.validate_json(path.read_bytes(), strict=True)
    except (OSError, ValidationError) as exc:
        raise ReadError("invalid_fixture", f"Fixture ausente ou inválida: {path.name}") from exc


class MockKubernetesProvider:
    def __init__(self, directory: Path):
        self._pod = load_json(directory / "pod.json", TypeAdapter(PodSnapshot))
        self._events = load_json(directory / "events.json", TypeAdapter(list[Event]))
        self._logs = load_json(directory / "logs.json", TypeAdapter(list[RecordedLog]))
        fault_path = directory / "transport.json"
        self._transport = (
            load_json(fault_path, TypeAdapter(RecordedTransport)) if fault_path.exists() else None
        )
        keys = {(log.pod_uid, log.container, log.previous) for log in self._logs}
        if len(keys) != len(self._logs):
            raise ReadError("invalid_fixture", "Fontes de log duplicadas na fixture.")

    def read_pod(self, request: PodInput, *, reader: Reader | None = None) -> PodSnapshot:
        def get_pod(timeout):
            if self._transport is not None:
                if self._transport.pod == "timeout":
                    raise ReadError("timeout", "Tempo da leitura simulada esgotado.")
                raise HttpReadError(int(self._transport.pod))
            return self._pod

        pod = reader.fetch(get_pod) if reader else get_pod(None)
        if (request.pod_name, request.namespace) != (pod.name, pod.namespace):
            raise ReadError("not_found", "Pod não encontrado na fotografia consultada.")
        return pod.model_copy(deep=True)

    def read_events(self, request: EventsInput, *, reader: Reader | None = None) -> EventsView:
        pod = self.read_pod(request, reader=reader)
        events = reader.fetch(lambda timeout: self._events) if reader else self._events
        items = [
            event
            for event in events
            if (
                event.resource.kind,
                event.resource.uid,
                event.resource.name,
                event.resource.namespace,
            )
            == ("Pod", pod.uid, pod.name, pod.namespace)
        ]
        earliest = datetime.min.replace(tzinfo=UTC)
        items.sort(key=lambda event: event.last_seen or event.first_seen or earliest, reverse=True)
        return EventsView(
            pod_uid=pod.uid,
            items=items[: request.limit],
            partial=len(items) > request.limit,
            observed_at=pod.observed_at,
        )

    def read_logs(self, request: LogsInput, *, reader: Reader | None = None) -> LogsView:
        pod = self.read_pod(request, reader=reader)
        names = [container.name for container in pod.containers + pod.init_containers]
        name = request.container
        if name is None:
            if len(names) != 1:
                raise ReadError("container_required", f"Informe o container: {', '.join(names)}")
            name = names[0]
        if name not in names:
            raise ReadError("unknown_container", "Container não pertence ao pod.")
        logs = reader.fetch(lambda timeout: self._logs) if reader else self._logs
        recording = next(
            (
                log
                for log in logs
                if (log.pod_uid, log.container, log.previous) == (pod.uid, name, request.previous)
            ),
            None,
        )
        entries = recording.entries if recording is not None else []
        truncated = len(entries) > request.tail_lines
        return LogsView(
            pod_uid=pod.uid,
            container=name,
            previous=request.previous,
            available=recording is not None,
            entries=entries[-request.tail_lines :],
            truncation=("desconhecido" if recording is None else "sim" if truncated else "nao"),
            observed_at=pod.observed_at,
        )
