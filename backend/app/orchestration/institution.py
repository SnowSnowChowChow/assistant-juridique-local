"""Applique le versant institutionnel aux recherches RH sans changer les faits du cas."""

import re

STAFF_PATTERN = re.compile(r"\b(agent|surveillant|personnel|fonctionnaire)\b", re.I)
HEALTH_PATTERN = re.compile(
    r"\b(arrêt|arret|maladie|accident\w*|congé|conge|cmo|citis|imputable)\b", re.I
)
OTHER_BRANCH_PATTERN = re.compile(r"\b(territoriale?|hospitali(?:er|ère)|fpt|fph)\b", re.I)


def staff_retrieval_query(question: str, public_service_branch: str) -> str:
    """Priorise le droit du personnel d'État sur les occurrences pénales sans rapport."""
    if (
        not public_service_branch.strip()
        or not STAFF_PATTERN.search(question)
        or not HEALTH_PATTERN.search(question)
        or OTHER_BRANCH_PATTERN.search(question)
    ):
        return question
    return f"{public_service_branch} {question}"
