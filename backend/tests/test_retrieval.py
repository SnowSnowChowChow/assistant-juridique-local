from app.rag.retrieval import expand_legal_query


def test_asa_acronym_is_expanded_for_official_sources() -> None:
    expanded = expand_legal_query("cadre des ASA pour un surveillant")

    assert "asa" in expanded
    assert "autorisation" in expanded
    assert "autorisations" in expanded
    assert "spéciale" in expanded
    assert "spéciales" in expanded
    assert "absence" in expanded
