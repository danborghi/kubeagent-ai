"""Contratos de entrada e projeções de leitura do laboratório."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

Label = Annotated[
    str, StringConstraints(min_length=1, max_length=63, pattern=r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")
]
PodName = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=253,
        pattern=r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$",
    ),
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PodInput(Contract):
    pod_name: PodName
    namespace: Label


class ContainerState(Contract):
    kind: Literal["waiting", "running", "terminated"]
    reason: str | None = None
    message: str | None = None
    exit_code: int | None = None
    started_at: AwareDatetime | None = None
    finished_at: AwareDatetime | None = None


class Container(Contract):
    name: Label
    image: str
    image_id: str | None = None
    ready: bool | None = None
    restart_count: int | None = Field(default=None, ge=0)
    current: ContainerState | None = None
    previous: ContainerState | None = None


class Condition(Contract):
    type: str
    status: Literal["True", "False", "Unknown"]
    reason: str | None = None
    message: str | None = None
    last_transition_time: AwareDatetime | None = None


class PodSnapshot(Contract):
    uid: str = Field(min_length=1)
    name: PodName
    namespace: Label
    phase: Literal["Pending", "Running", "Succeeded", "Failed", "Unknown"] | None = None
    conditions: list[Condition] = Field(default_factory=list)
    containers: list[Container]
    init_containers: list[Container] = Field(default_factory=list)
    creation_time: AwareDatetime | None = None
    start_time: AwareDatetime | None = None
    observed_at: AwareDatetime

    @model_validator(mode="after")
    def unique_container_names(self) -> Self:
        names = [c.name for c in self.containers + self.init_containers]
        if len(set(names)) != len(names):
            raise ValueError("Nomes de containers duplicados no pod.")
        return self


class EventsInput(PodInput):
    limit: int = Field(default=10, ge=1, le=20)


class LogsInput(PodInput):
    container: Label | None = None
    tail_lines: int = Field(default=40, ge=1, le=100)
    previous: bool = False


class ObjectRef(Contract):
    kind: str
    name: str
    namespace: str
    uid: str


class Event(Contract):
    resource: ObjectRef
    type: str
    reason: str
    message: str
    first_seen: AwareDatetime | None = None
    last_seen: AwareDatetime | None = None
    count: int | None = Field(default=None, ge=1)


class EventsView(Contract):
    pod_uid: str
    items: list[Event]
    partial: bool
    observed_at: AwareDatetime


class LogEntry(Contract):
    at: AwareDatetime | None = None
    text: str


class LogsView(Contract):
    pod_uid: str
    container: Label
    previous: bool
    available: bool
    entries: list[LogEntry]
    truncation: Literal["sim", "nao", "desconhecido"]
    observed_at: AwareDatetime
