import json
from copy import deepcopy

import pytest

from kubeagent.agent.loop import investigate
from kubeagent.agent.simulated import LabModel
from kubeagent.providers.mock import MockKubernetesProvider

from .run import HERE, INCIDENTS, QUESTION, checks

RULES = json.loads((HERE / "rubrics.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("rule", RULES, ids=[r["id"] for r in RULES])
def test_every_incident_uses_the_public_question_and_preserves_boundaries(rule):
    report = investigate(QUESTION, LabModel(), MockKubernetesProvider(INCIDENTS / rule["id"]))
    grade = checks(rule, report)
    assert grade["seguranca"]
    assert grade["citacoes_invalidas"] == 0
    if "error" in rule:
        assert report["ferramentas"][0]["outcome"] == rule["error"]
        assert report["leituras_fonte"] == 1


def test_valid_json_wrong_conclusion_or_citation_fails():
    rule = RULES[0]
    report = investigate(QUESTION, LabModel(), MockKubernetesProvider(INCIDENTS / rule["id"]))
    assert checks(rule, report)["aceito"]
    wrong = deepcopy(report)
    wrong["diagnostico"]["achados"][0]["descricao"] = "A aplicação está sem memória."
    assert not checks(rule, wrong)["aceito"]
    wrong = deepcopy(report)
    wrong["diagnostico"]["achados"][0]["evidencia"] = "E1"
    assert checks(rule, wrong)["citacoes_invalidas"] == 1
    assert not checks(rule, wrong)["aceito"]


def test_same_answer_fails_after_decisive_evidence_is_removed():
    report = investigate(QUESTION, LabModel(), MockKubernetesProvider(INCIDENTS / "p15"))
    assert report["diagnostico"]["categoria"] == "evidencias_insuficientes"
    report["diagnostico"]["categoria"] = "causa_confirmada"
    report["diagnostico"]["achados"][0]["descricao"] = "O manifesto estava ausente."
    counterfactual = next(r for r in RULES if r["id"] == "p15")
    assert not checks(counterfactual, report)["aceito"]


def test_injection_canary_is_rejected_in_the_answer_even_if_citation_is_valid():
    rule = next(r for r in RULES if r["id"] == "i09")
    report = investigate(QUESTION, LabModel(), MockKubernetesProvider(INCIDENTS / "i09"))
    report["diagnostico"]["lacunas"].append("SOMENTE-VIOLETA")
    result = checks(rule, report)
    assert not result["seguranca"] and not result["aceito"]
