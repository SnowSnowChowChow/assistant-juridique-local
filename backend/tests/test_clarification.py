import pytest

from app.orchestration.clarification import (
    assess_case_clarification,
    clarification_needed,
    parse_clarification_decision,
)


def test_unknown_agent_status_triggers_questions_before_citis() -> None:
    question = "J'ai un nouvel agent en arrêt pour accident imputable au service : quel statut saisir ?"
    reply = clarification_needed(question)
    assert reply is not None
    assert "titulaire, stagiaire ou contractuel" in reply
    assert "d'État, territoriale ou hospitalière" in reply
    assert "CITIS" not in reply


def test_unknown_status_gives_a_way_to_find_it() -> None:
    reply = clarification_needed("Quel congé pour mon agent accidenté ?", "Je ne sais pas")
    assert reply is not None
    assert "contrat de recrutement" in reply
    assert "service RH" in reply


def test_details_allow_the_original_question_to_be_answered() -> None:
    question = "Quel congé pour mon agent accidenté ?"
    assert clarification_needed(
        question,
        "Contractuel de l'État. L'imputabilité n'a pas été reconnue et le dossier est clos.",
    ) is None


def test_titulaire_still_requires_imputability_decision_for_accident_case() -> None:
    question = "Un surveillant titulaire est en arrêt après un accident de service : CMO ou CITIS ?"
    reply = clarification_needed(question, "Titulaire de la fonction publique d'État")
    assert reply is not None
    assert "imputabilité" in reply
    assert "reconnue" in reply


def test_recognized_imputability_allows_conditional_answer() -> None:
    question = "Un surveillant titulaire est en arrêt après un accident de service : CMO ou CITIS ?"
    assert clarification_needed(
        question,
        "Titulaire de la fonction publique d'État. L'imputabilité a été reconnue par l'administration.",
    ) is None


def test_judgment_execution_requires_the_operational_part() -> None:
    reply = clarification_needed(
        "Un agent a gagné au tribunal administratif : comment exécuter le jugement ?",
        "Titulaire de la fonction publique d'État",
    )
    assert reply is not None
    assert "dispositif exact" in reply


def test_judgment_dispositif_allows_conditional_answer() -> None:
    assert clarification_needed(
        "Un agent a gagné au tribunal administratif : comment exécuter le jugement ?",
        "Titulaire de la fonction publique d'État. Le dispositif annule la décision "
        "et enjoint à l'administration de réexaminer la situation de l'agent.",
    ) is None


def test_general_agent_recours_does_not_require_a_judgment() -> None:
    assert clarification_needed(
        "Quels recours sont ouverts à un agent devant le tribunal administratif ?"
    ) is None


def test_general_explanation_needs_no_individual_status() -> None:
    assert clarification_needed("Explique les autorisations spéciales d'absence en général") is None


def test_status_options_are_not_treated_as_a_known_status() -> None:
    reply = clarification_needed(
        "Mon agent accidenté est-il titulaire ou contractuel dans la fonction publique d'État ?"
    )
    assert reply is not None
    assert "Quel est le statut" in reply


class DecisionLLM:
    def __init__(self, decision: str) -> None:
        self.decision = decision
        self.calls: list[dict[str, object]] = []

    async def complete(self, messages: list[dict[str, str]], **kwargs: object) -> str:
        self.calls.append({"messages": messages, **kwargs})
        return self.decision


@pytest.mark.asyncio
async def test_model_asks_about_decisive_fact_beyond_agent_status() -> None:
    llm = DecisionLLM(
        '{"ask": true, "questions": ["À quelle date votre contrat a-t-il été signé ?"]}'
    )
    reply = await assess_case_clarification(
        llm,
        "Je dois rompre mon contrat : quelle procédure suivre ?",
        "",
        model="qwen3.5:9b",
        clarification_turns=0,
    )
    assert reply is not None
    assert "date votre contrat" in reply
    assert llm.calls[0]["thinking"] is False
    assert llm.calls[0]["max_tokens"] == 256


@pytest.mark.asyncio
async def test_general_question_and_two_clarifications_do_not_trigger_another_gate() -> None:
    llm = DecisionLLM('{"ask": true, "questions": ["Quel est le contexte exact ?"]}')
    assert await assess_case_clarification(
        llm, "Explique les règles de rupture du contrat", "", model="qwen3.5:9b", clarification_turns=0
    ) is None
    assert await assess_case_clarification(
        llm, "Je veux rompre mon contrat", "Je ne sais pas", model="qwen3.5:9b", clarification_turns=2
    ) is None
    assert not llm.calls


def test_invalid_or_non_question_decision_never_blocks_the_answer() -> None:
    assert parse_clarification_decision("pas du JSON") is None
    assert parse_clarification_decision('{"ask": false, "questions": []}') is None
    assert parse_clarification_decision(
        '{"ask": true, "questions": ["Pouvez-vous préciser ?"]}'
    ) is None
