"""Limites do laboratório, fixados pelo operador antes de consultar o modelo."""

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class ReadPolicy:
    max_reads: int = 12
    read_timeout: float = 10.0
    max_result_bytes: int = 8 * 1024
    max_context_bytes: int = 16 * 1024

    def __post_init__(self):
        if min(self.max_reads, self.max_result_bytes, self.max_context_bytes) < 1:
            raise ValueError("Os limites de leituras e de bytes devem ser positivos.")
        if not isfinite(self.read_timeout) or self.read_timeout <= 0:
            raise ValueError("Timeout de leitura inválido.")


DEFAULT_READ_POLICY = ReadPolicy()
