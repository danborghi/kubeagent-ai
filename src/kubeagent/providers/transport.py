"""Orçamento de uma investigação e retry de uma única chamada lógica de ferramenta."""

from collections.abc import Callable
from dataclasses import dataclass
from math import isfinite
from time import monotonic, sleep

from kubeagent.config import ReadPolicy
from kubeagent.providers import HttpReadError, ReadError


@dataclass
class ReadBudget:
    policy: ReadPolicy
    deadline: float
    clock: Callable[[], float] = monotonic
    sleep: Callable[[float], None] = sleep
    used: int = 0

    def remaining(self) -> float:
        remaining = self.deadline - self.clock()
        if remaining <= 0:
            raise ReadError("deadline", "Prazo da investigação atingido.")
        return remaining

    def check_slot(self):
        if self.used >= self.policy.max_reads:
            raise ReadError("read_limit", "Limite de leituras da fonte atingido.")


class ToolReads:
    def __init__(self, budget: ReadBudget):
        self.budget = budget
        self.retries = 0

    def fetch[T](self, operation: Callable[[float], T]) -> T:
        budget = self.budget
        while True:
            timeout = min(budget.remaining(), budget.policy.read_timeout)
            budget.check_slot()
            start = budget.clock()
            budget.used += 1
            try:
                result = operation(timeout)
            except HttpReadError as error:
                if self.retries or error.status not in (429, 503):
                    raise
                budget.check_slot()
                wait = error.retry_after
                if not isfinite(wait) or wait < 0 or wait >= budget.remaining():
                    raise
                if wait:
                    budget.sleep(wait)
                budget.remaining()
                self.retries += 1
                continue
            except TimeoutError:
                raise ReadError("timeout", "Tempo de leitura esgotado.") from None
            except OSError:
                raise ReadError("unavailable", "Transporte indisponível.") from None
            budget.remaining()
            if budget.clock() - start >= timeout:
                raise ReadError("timeout", "Resposta da fonte chegou após o timeout.")
            return result
