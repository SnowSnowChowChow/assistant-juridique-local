from __future__ import annotations

import pytest

from app.auth.security import hash_password, normalize_username, verify_password
from app.legal_sources.piste import sanitize_legal_query
from app.orchestration.citations import fail_closed, validate_citations
from app.providers import Evidence


def test_password_is_argon2_and_verifies() -> None:
    encoded = hash_password("Une-Phrase-Secrete-42!")
    assert encoded.startswith("$argon2id$")
    assert verify_password("Une-Phrase-Secrete-42!", encoded)
    assert not verify_password("mauvais", encoded)


def test_username_normalization_and_validation() -> None:
    assert normalize_username("  Agent.DRH  ") == "agent.drh"
    with pytest.raises(ValueError):
        normalize_username("nom avec espaces")


def test_external_query_is_depersonalized() -> None:
    sanitized = sanitize_legal_query(
        "Mme JEANNE DUPONT 0612345678 jeanne.dupont@example.org discipline arrêt maladie"
    )
    assert "DUPONT" not in sanitized
    assert "0612345678" not in sanitized
    assert "@" not in sanitized
    assert "discipline" in sanitized


def test_citation_validator_rejects_unknown_reference() -> None:
    sources = [Evidence(id="S1", title="Code", text="Texte")]
    valid, invalid = validate_citations("Règle [S404]", sources)
    assert not valid
    assert invalid == {"S404"}
    assert "[S404]" not in fail_closed("Règle [S404]", sources)


def test_citation_validator_rejects_uncited_legal_paragraph() -> None:
    sources = [Evidence(id="S1", title="Code", text="Texte")]
    answer = "## Règle de droit\n\nCette règle juridique substantielle doit être démontrée par le texte applicable."
    valid, invalid = validate_citations(answer, sources)
    assert not valid
    assert not invalid
    assert "règle juridique substantielle" not in fail_closed(answer, sources)
    assert "source suffisamment fiable" in fail_closed(answer, sources)


def test_citation_validator_handles_bold_section_headings() -> None:
    sources = [Evidence(id="S1", title="Code", text="Texte")]
    answer = "**Analyse de la situation**\n\nCette règle juridique substantielle est établie par le texte."
    valid, invalid = validate_citations(answer, sources)
    assert not valid
    assert not invalid
    assert "source suffisamment fiable" in fail_closed(answer, sources)
