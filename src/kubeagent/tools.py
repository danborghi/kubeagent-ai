"""Ferramentas independentes do LLM e da implementação do provider."""

from kubeagent.providers import KubernetesProvider
from kubeagent.schemas import EventsInput, EventsView, LogsInput, LogsView, PodInput, PodSnapshot


def consultar_pod(provider: KubernetesProvider, args: PodInput) -> PodSnapshot:
    return provider.read_pod(args)


def ler_eventos(provider: KubernetesProvider, args: EventsInput) -> EventsView:
    return provider.read_events(args)


def ler_logs(provider: KubernetesProvider, args: LogsInput) -> LogsView:
    return provider.read_logs(args)
