from app.config import Settings
from app.orchestration.clarification import clarification_needed
from app.orchestration.institution import staff_retrieval_query
from app.orchestration.terminology import terminology_instruction
from app.rag.retrieval import expand_legal_query


def test_profile_supplies_the_branch_without_inventing_agent_status() -> None:
    settings = Settings(
        _env_file=None,
        organization_name="DISP Grand Est",
        organization_unit="DRHRS",
        organization_domain="administration pénitentiaire",
        public_service_branch="fonction publique d'État",
    )
    question = "Un surveillant est tombé dans les escaliers en service : quel statut pour son CMO ?"
    reply = clarification_needed(question, known_branch=settings.public_service_branch)
    assert reply is not None
    assert "titulaire, stagiaire ou contractuel" in reply
    assert "fonction publique d'État, territoriale ou hospitalière" not in reply
    assert "DISP Grand Est" in settings.institutional_context
    assert "DRHRS" in settings.institutional_context
    assert "ne prouve ni le statut individuel" in settings.institutional_context


def test_cmo_and_citis_expand_to_official_terminology() -> None:
    query = expand_legal_query("CMO ou CITTIS après accident en service")
    assert "maladie ordinaire" in query
    assert "invalidité temporaire imputable service" in query


def test_drhrs_glossary_separates_legal_acronyms_and_local_codes() -> None:
    glossary = terminology_instruction()
    for term in ("CMO", "CITIS", "CITTIS", "PS", "PFNA", "PFDA", "DET", "ADM"):
        assert f"{term} =" in glossary
    assert "sans travail de nuit" in glossary
    assert "avec travail de nuit" in glossary
    assert "officiers pénitentiaires" in glossary
    assert "ne prouvent pas à eux seuls" in glossary


def test_retrieval_prioritizes_known_branch_only_for_staff_health_case() -> None:
    branch = "fonction publique d'État"
    assert staff_retrieval_query("Un surveillant est en arrêt après accident", branch).startswith(
        branch
    )
    assert staff_retrieval_query("Quels sont les droits du détenu ?", branch) == (
        "Quels sont les droits du détenu ?"
    )
    assert staff_retrieval_query("Mon agent territorial est en arrêt", branch) == (
        "Mon agent territorial est en arrêt"
    )
