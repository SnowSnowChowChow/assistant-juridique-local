import pytest

from app.orchestration.search_query import parse_query


def test_query_keeps_original_terms_without_rewriting_the_legal_case() -> None:
    question = "Pour un titulaire à temps complet, règles générales des congés annuels et report ?"
    assert parse_query('{"terms":["congés","annuels","report"]}', question) == "congés annuels report"


@pytest.mark.parametrize("raw", [
    '{"terms":["CITIS"]}',
    '{"terms":["annuels","congés"]}',
    '{"terms":["congés","congés"]}',
    '{"terms":["congés"],"answer":"règle inventée"}',
    '{"terms":[]}',
    '{"terms":[null]}',
    '{"terms":["congés* OR secret"]}',
    'explication {"terms":["congés"]}',
    '[]',
])
def test_bad_query_falls_back_to_original_question(raw: str) -> None:
    assert parse_query(raw, "Les congés annuels : organisation et report") is None


def test_original_phrase_is_accepted_and_preferred_to_generic_words():
    question = "Le fonctionnaire demande des congés annuels : durée et report"
    assert parse_query(
        '{"terms":["fonctionnaire","congés annuels","durée","report"]}', question,
    ) == "congés annuels"


def test_phrase_must_be_contiguous_and_really_present_in_question():
    assert parse_query('{"terms":["congés annuels"]}', "congés et report annuels") is None
