import pytest

from app.config import Settings
from app.orchestration.agent import LegalAgent
from app.orchestration.citations import NO_SOURCE_WARNING, validate_citations
from app.providers.interfaces import Evidence


class Selector:
    def __init__(self, selection: str | Exception):
        self.selection = selection
        self.calls = []

    async def complete(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        if len(self.calls) == 1:
            return '{"terms":["protection","fonctionnelle"]}'
        if isinstance(self.selection, Exception):
            raise self.selection
        return self.selection


class Retriever:
    def __init__(self, evidence):
        self.evidence = evidence
        self.calls = []

    async def search(self, db, query, **kwargs):
        self.calls.append((query, kwargs))
        return self.evidence


def agent(selection='{"source_ids":["S1"]}'):
    source = Evidence(
        id="stored-id", title="Code général de la fonction publique", article="Article L134-4",
        text="La protection est accordée si les faits n'ont pas le caractère d'une faute personnelle détachable.\nRenvoi original [S999].",
        source_type="legifrance", metadata={"applicability_verified": False},
    )
    llm = Selector(selection)
    retriever = Retriever([source])
    result = LegalAgent(llm, retriever, None)
    result.settings = Settings(_env_file=None, answer_mode="documentary")
    return result, llm, retriever, source


@pytest.mark.asyncio
async def test_documentary_reproduces_conditions_and_never_repairs_with_free_generation():
    subject, llm, retriever, source = agent()
    answer, evidence, clarification = await subject.answer(
        None, question="Quelles conditions de protection fonctionnelle ?", clarification_turns=2,
        thinking=True,
    )
    assert source.text in answer
    assert "Applicabilité temporelle non vérifiée" in answer
    assert not clarification
    assert retriever.calls[0][1]["lexical_query"] == "protection fonctionnelle"
    assert all(call[1]["thinking"] is False for call in llm.calls)
    assert len(llm.calls) == 2
    assert validate_citations(answer, evidence) == (True, set())


@pytest.mark.asyncio
@pytest.mark.parametrize("selection", [
    '{"source_ids":["S1"],"analysis":"La protection est automatique."}',
    '{"source_ids":["S404"]}',
    'La protection est automatique [S1].',
])
async def test_invented_claims_and_source_ids_are_never_published(selection):
    subject, llm, _, source = agent(selection)
    answer, _, _ = await subject.answer(
        None, question="Conditions de protection fonctionnelle ?", clarification_turns=2,
    )
    assert NO_SOURCE_WARNING in answer
    assert "automatique" not in answer
    assert source.text not in answer
    assert len(llm.calls) == 2


@pytest.mark.asyncio
async def test_greeting_does_not_query_corpus_or_model():
    subject, llm, retriever, _ = agent()
    answer, evidence, clarification = await subject.answer(None, question="Bonjour !")
    assert answer.startswith("Bonjour.")
    assert evidence == [] and clarification is False
    assert not llm.calls and not retriever.calls


@pytest.mark.asyncio
async def test_request_for_letter_does_not_bypass_documentary_mode():
    subject, llm, _, source = agent()
    answer, _, _ = await subject.answer(
        None, question="Rédige une lettre Word sur la protection fonctionnelle", clarification_turns=2,
    )
    assert "ouvrez Documents" in answer
    assert source.text in answer
    assert len(llm.calls) == 2


@pytest.mark.asyncio
async def test_model_failure_never_falls_back_to_uncontrolled_analysis():
    subject, llm, _, _ = agent(TimeoutError())
    with pytest.raises(TimeoutError):
        await subject.answer(None, question="Protection fonctionnelle", clarification_turns=2)
    assert len(llm.calls) == 2
