"""Saneamento de texto externo antes do histórico, do relatório ou da saída no terminal."""

import hashlib
import json
import re

from pydantic import ValidationError

from kubeagent.providers import ReadError
from kubeagent.schemas import EventsView, LogsView, PodSnapshot
from kubeagent.tools import TOOL_CATALOG

type Observation = PodSnapshot | EventsView | LogsView

MASK = "[oculto]"
_ESCAPES = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\|$)|\x1b\[[0-?]*[ -/]*[@-~]|[\x00-\x1f\x7f-\x9f]"
)
_PEM = re.compile(
    r"-----BEGIN [^-\n]*PRIVATE KEY-----.*?(?:-----END [^-\n]*PRIVATE KEY-----|$)", re.DOTALL
)
_AUTH = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+")
_ASSIGNMENT = re.compile(
    r"""(?ix)(["']?\b(?:[\w-]+[_-])?(?:password|passwd|token|secret|api[_-]?key|credential)["']?\s*[=:]\s*)"""
    r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,;&}]+)"""
)
_URL = re.compile(r"(://)[^\s/@]+:[^\s/@]+@")
_TOKEN = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{10,}|gh[pousr]_[\w]{10,}|github_pat_[\w]{10,}|eyJ[\w-]+\.[\w-]+\.[\w-]+)\b"
)


def sanitize_text(value: str) -> str:
    value = _PEM.sub(MASK, value)
    value = _ESCAPES.sub(" ", value)
    value = _URL.sub(r"\1[oculto]@", value)
    value = _AUTH.sub(r"\1 [oculto]", value)
    value = _ASSIGNMENT.sub(lambda match: match[1] + MASK, value)
    return _TOKEN.sub(MASK, value)


def sanitize_tree(value):
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, list):
        return [sanitize_tree(item) for item in value]
    if isinstance(value, dict):
        return {key: sanitize_tree(item) for key, item in value.items()}
    return value


def correlation_id(value: str) -> str:
    if re.fullmatch(r"[\w.-]{1,128}", value, flags=re.ASCII) and sanitize_text(value) == value:
        return value
    return "call-" + hashlib.sha256(value.encode()).hexdigest()[:24]


def public_call(call: dict) -> dict:
    """Histórico para o modelo. A autorização sempre usa a proposta original."""
    for handler, schema, _ in TOOL_CATALOG:
        if handler.__name__ == call["name"]:
            args = {
                k: sanitize_tree(v)
                for k, v in call["args"].items()
                if k in schema.model_fields and isinstance(v, (str, int, bool, type(None)))
            }
            return {"id": correlation_id(call["id"]), "name": call["name"], "args": args}
    return {"id": correlation_id(call["id"]), "name": "desconhecida", "args": {}}


def encoded(data) -> bytes:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def safe_observation(value: Observation, limit: int) -> tuple[Observation, int]:
    data = value.model_dump(mode="json")
    if isinstance(value, LogsView):
        # Uma chave PEM pode ocupar várias entradas de log, cada uma com seu timestamp.
        inside_key = False
        for entry in data["entries"]:
            line = entry["text"]
            if inside_key or "PRIVATE KEY-----" in line:
                entry["text"] = MASK
                inside_key = "-----END " not in line
    data = sanitize_tree(data)
    body = encoded(data)
    if len(body) > limit and isinstance(value, (LogsView, EventsView)):
        if isinstance(value, LogsView):
            items, field = data["entries"], "text"
            data["truncation"] = "sim"
            items.reverse()  # Preservar os registros mais recentes durante o corte.
        else:
            items, field = data["items"], "message"
            data["partial"] = True
        while len(items) > 1 and len(encoded(data)) > limit:
            items.pop()
        if items and len(encoded(data)) > limit:
            text = items[0][field]
            # Buscar o maior prefixo cujo JSON (inclusive escapes) caiba no orçamento.
            low, high = 0, len(text)
            while low < high:
                middle = (low + high + 1) // 2
                items[0][field] = text[:middle]
                if len(encoded(data)) <= limit:
                    low = middle
                else:
                    high = middle - 1
            items[0][field] = text[:low]
        if isinstance(value, LogsView):
            items.reverse()
        body = encoded(data)
    if len(body) > limit:
        raise ReadError("result_limit", "A observação excede o limite de bytes.")
    try:
        clean = type(value).model_validate_json(body)
    except ValidationError:
        raise ReadError(
            "unsafe_observation", "A projeção saneada perdeu um identificador válido."
        ) from None
    return clean, len(body)
