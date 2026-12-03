"""Trace de metadados. Usar o logger kubeagent.tools para exportar em JSON Lines."""

import json
import logging
from dataclasses import asdict, dataclass

_LOG = logging.getLogger("kubeagent.tools")


@dataclass(frozen=True)
class CallRecord:
    investigation_id: str
    number: int
    tool: str
    outcome: str
    call_id: str
    source_reads: int
    retries: int
    cached: bool
    duration_ms: float
    output_bytes: int

    def emit(self):
        if _LOG.isEnabledFor(logging.INFO):
            _LOG.info(json.dumps(asdict(self), ensure_ascii=False))
