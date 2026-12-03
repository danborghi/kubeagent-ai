"""Ferramentas independentes do LLM e da implementação do provider."""

from kubeagent.providers import KubernetesProvider, Reader
from kubeagent.schemas import EventsInput, EventsView, LogsInput, LogsView, PodInput, PodSnapshot


def consultar_pod(
    provider: KubernetesProvider, args: PodInput, reader: Reader | None = None
) -> PodSnapshot:
    return provider.read_pod(args, reader=reader)


def ler_eventos(
    provider: KubernetesProvider, args: EventsInput, reader: Reader | None = None
) -> EventsView:
    return provider.read_events(args, reader=reader)


def ler_logs(
    provider: KubernetesProvider, args: LogsInput, reader: Reader | None = None
) -> LogsView:
    return provider.read_logs(args, reader=reader)


# O middleware usa os handlers. O modelo recebe apenas nomes, descrições e schemas.
TOOL_CATALOG = (
    (consultar_pod, PodInput, "Obter condições e estados dos containers do pod."),
    (ler_eventos, EventsInput, "Ler eventos associados ao UID atual do pod."),
    (ler_logs, LogsInput, "Ler logs do container. Use previous para a execução anterior."),
)
